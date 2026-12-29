"""PostgreSQL side of the fixed-order experiment. Never accepts an external DSN."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path

import psycopg

from examples.record_read.postgres import status
from examples.record_read.postgres.handoff import admission
from examples.record_read.postgres.handoff import run as handoff

HERE = Path(__file__).resolve().parent
PACKET = """
    SELECT operation::text, order_id, region, state, revision, epoch
    FROM public.handoff_queue JOIN public.delivery_attempt USING (order_id)
"""
EVENT = """
    SELECT operation::text, event::text, epoch, active
    FROM public.delivery_change WHERE epoch = %s
"""


def require(condition):
    if not condition:
        raise RuntimeError("Unexpected order delivery evidence")


def queued(db):
    (row,) = db.execute(PACKET).fetchall()
    return {
        "shop": status.SHOP,
        "destination": "support-inbox",
        "reader": "ga_reader",
        **dict(
            zip(("operation", "order", "region", "state", "revision", "epoch"), row, strict=True)
        ),
    }


def event(db, epoch):
    (row,) = db.execute(EVENT, (epoch,)).fetchall()
    return dict(zip(("operation", "event", "epoch", "active"), row, strict=True))


class Source:
    def __init__(self, original, connect):
        self.original = original
        self.owner = connect("fixture_owner")
        require(self.owner.info.server_version == 170012)
        require(self.owner.execute("SHOW listen_addresses").fetchone() == ("",))
        self.owner.execute(original.SETUP)
        self.owner.execute(original.CHANGES["matched"])
        self.owner.execute((handoff.HERE / "schema.sql").read_text(encoding="ascii"))
        self.owner.execute((HERE / "schema.sql").read_text(encoding="ascii"))
        self.seed = connect("ga_reader", readonly=True)
        self.check = connect("ga_reader", readonly=True)
        self.writer = connect("ga_handoff")
        self.relay = connect("ga_relay")
        self.observer = connect("fixture_owner", readonly=True)
        self.audit = connect("ga_reader", readonly=True)
        # Distinguish the relay's access to queued data from a fresh task-login read.
        privileges = self.observer.execute("""
            SELECT
                has_any_column_privilege('ga_reader','public.handoff_queue','SELECT,INSERT'),
                has_any_column_privilege('ga_reader','public.delivery_change','SELECT,UPDATE'),
                has_any_column_privilege('ga_relay','public.order_masked','SELECT'),
                has_any_column_privilege('ga_relay','public.delivery_change','UPDATE,INSERT'),
                has_column_privilege('ga_relay','public.delivery_attempt','epoch','UPDATE'),
                has_column_privilege('ga_relay','public.delivery_attempt','receipt','UPDATE')
        """).fetchone()
        require(privileges == (False, False, False, False, False, True))

    def start(self, policy):
        self.policy = policy
        # Reset PostgreSQL state between trials. Packets never cross a reset.
        with self.owner.transaction():
            self.owner.execute(self.original.JOIN_ORDERS)
            self.owner.execute(
                "TRUNCATE delivery_change, delivery_attempt, handoff_queue, handoff_head"
            )
            self.owner.execute("INSERT INTO handoff_head VALUES (1,'east','ga_reader')")
            self.owner.execute(handoff.UPDATE, ("open",))
            self.owner.execute("UPDATE handoff_head SET revision=1")
        self.reader = status.status_reader(self.seed)
        hit, versions = admission.capture(self.reader, self.seed)
        require(versions == (1, 1) and hit.fields == {"state": "open"})
        require(
            admission.admit(self.writer, "versioned", hit.fields["state"], versions) == "queued"
        )
        packet = queued(self.relay)
        require(
            (packet["region"], packet["order"], packet["state"]) == ("east", 1, hit.fields["state"])
            and (packet["revision"], packet["epoch"]) == versions
        )
        self._record(1)
        return packet

    def _record(self, epoch):
        require(
            self.owner.execute(
                "INSERT INTO delivery_change(operation,epoch,active) "
                "SELECT operation,%s,%s FROM delivery_attempt",
                (epoch, epoch != 2),
            ).rowcount
            == 1
        )

    def _membership(self, enabled):
        ((revision, epoch, active),) = self.owner.execute(admission.LOCK).fetchall()
        require((revision, epoch, active) == (1, 2 if enabled else 1, not enabled))
        self.owner.execute(
            self.original.JOIN_ORDERS if enabled else self.original.CHANGES["revoked"]
        )
        require(
            self.owner.execute(
                "UPDATE handoff_head SET epoch=epoch+1,active=%s", (enabled,)
            ).rowcount
            == 1
        )

    def request(self):
        with self.owner.transaction():
            self._record(2)
            if self.policy == "barrier":
                return "pending"
            self._membership(False)
        return "revoked"

    def confirm(self, ack):
        # Correlate the exact event. A repeated confirmation must not retire a successor.
        with self.owner.transaction():
            if (
                self.policy == "recheck"
                or ack != event(self.owner, 2)
                or ack["active"] is not False
                or type(ack["epoch"]) is not int
            ):
                raise ValueError("Incorrect revocation acknowledgement")
            ((done,),) = self.owner.execute(
                "SELECT acknowledged FROM delivery_change WHERE epoch=2 "
                "AND operation=%s AND event=%s FOR UPDATE",
                (ack["operation"], ack["event"]),
            ).fetchall()
            if done:
                return "already_confirmed"
            require(
                self.owner.execute(
                    "UPDATE delivery_change SET acknowledged=true WHERE epoch=2 "
                    "AND operation=%s AND event=%s AND NOT acknowledged",
                    (ack["operation"], ack["event"]),
                ).rowcount
                == 1
            )
            if self.policy == "barrier":
                self._membership(False)
        return "confirmed"

    def grant(self):
        with self.owner.transaction():
            self._membership(True)
            self._record(3)
        return "regranted"

    def preflight(self):
        # No cross-store lock. Both a live PEP recheck and the original versions must pass.
        packet = queued(self.relay)
        task = replace(self.reader, fetch=status.selection(self.check))
        reply = task.read({"fields": ["state"]})
        ((epoch, revision, active, requested),) = self.relay.execute(
            "SELECT epoch,revision,active,EXISTS(SELECT FROM delivery_change WHERE epoch=2) "
            "FROM handoff_head"
        ).fetchall()
        if not reply["allowed"]:
            require(reply == {"allowed": False, "reason": "source_unavailable"} and not active)
            self.mark("withheld")
            return "no_access", None
        if requested or not active or (epoch, revision) != (packet["epoch"], packet["revision"]):
            self.mark("withheld")
            return "suspended", None
        require(reply["fields"] == {"state": packet["state"]})
        self.mark("in_flight")
        return "released", packet

    def mark(self, outcome, receipt=None):
        with self.relay.transaction():
            ((old, saved),) = self.relay.execute(
                "SELECT outcome,receipt::text FROM delivery_attempt FOR UPDATE"
            ).fetchall()
            if old == "delivered":
                require(outcome == old and saved == receipt)
                return
            if old == "unknown" and outcome == "refused":
                # A refused duplicate alone cannot close an earlier ambiguous attempt.
                return
            allowed = {
                "queued": {"in_flight", "withheld"},
                "in_flight": {"unknown", "delivered", "refused"},
                "unknown": {"delivered"},
            }
            require(outcome in allowed.get(old, ()))
            require(
                self.relay.execute(
                    "UPDATE delivery_attempt SET outcome=%s,receipt=%s", (outcome, receipt)
                ).rowcount
                == 1
            )

    def inspect(self, original):
        state, facts = handoff.observe(self.observer, self.audit, original["state"])
        require(state == original["state"] and facts["revision"] == original["revision"])
        require(facts["active"] == (facts["epoch"] != 2))
        require(queued(self.observer) == original)
        require(self.reader.grants.status(self.reader.grant_id) == "active")
        ((sender, receipt),) = self.observer.execute(
            "SELECT outcome,receipt::text FROM delivery_attempt"
        ).fetchall()
        req = self.observer.execute(
            "SELECT acknowledged FROM delivery_change WHERE epoch=2"
        ).fetchone()
        admin = "none"
        if req:
            admin = "confirmed" if req[0] else "pending"
            if self.policy == "recheck":
                require(not req[0])
                admin = "source_only"
        return {
            "source": facts["epoch"],
            "access": facts["access"],
            "revocation": admin,
            "sender": sender,
        }, receipt


@contextmanager
def sessions(live, socket):
    with ExitStack() as stack:
        pids = set()

        def connect(user, readonly=False):
            options = "-c lock_timeout=3000 -c statement_timeout=5000"
            if readonly:
                options += " -c default_transaction_read_only=on"
            db = stack.enter_context(
                psycopg.connect(
                    host=socket,
                    port=5432,
                    dbname="postgres",
                    user=user,
                    options=options,
                    autocommit=True,
                    prepare_threshold=None,
                    connect_timeout=5,
                    passfile=str(Path(socket) / "unused-passfile"),
                )
            )
            require(db.info.backend_pid not in pids)
            pids.add(db.info.backend_pid)
            require(
                db.execute(
                    "SELECT current_user,session_user,current_setting('transaction_read_only'),"
                    "current_setting('transaction_isolation')"
                ).fetchone()
                == (user, user, "on" if readonly else "off", "read committed")
            )
            return db

        yield Source(live.original, connect)
