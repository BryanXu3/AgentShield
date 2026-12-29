"""Replay controlled changes between a PEP read and a private PostgreSQL queue commit."""

import argparse
import json
import subprocess
import sys
from contextlib import ExitStack, nullcontext
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if not __package__:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from examples.record_read.postgres import fixture, status  # noqa: E402
from examples.record_read.postgres.freshness.refresh import refreshed  # noqa: E402
from examples.record_read.postgres.handoff import admission  # noqa: E402

METHODS = ("direct", "refresh", "current", "versioned")
# 'check' is a synchronization point. Only the refresh arm replaces the original result.
SCHEDULES = {
    "steady": "read check queue",
    "early_update": "read update check queue",
    "late_update": "read check update queue",
    "restored": "read check update restore queue",
    "early_revoke": "read revoke check queue",
    "late_revoke": "read check revoke queue",
    "regrant": "read check revoke regrant queue",
    "queue_first": "read check queue revoke",
    "busy": "read check lock queue",
    "untracked": "read check bypass queue",
}
UPDATE = "UPDATE public.order_masked SET state=%s WHERE order_id=1 AND region='east'"
OBSERVE = """
    SELECT state, revision, epoch, active FROM public.order_masked
    JOIN public.handoff_head USING (order_id,region) WHERE order_id=1 AND region='east'
"""
QUEUED = "SELECT order_id, region, state FROM public.handoff_queue"


def require(condition):
    if not condition:
        raise RuntimeError("Unexpected handoff evidence")


def observe(observer, audit, original):
    """Separate sessions see the committed counters and attempt a real reader lookup."""
    ((state, revision, epoch, active),) = observer.execute(OBSERVE).fetchall()
    try:
        rows = audit.execute(status.QUERY, ("east", 1)).fetchall()
    except psycopg.errors.InsufficientPrivilege as exc:
        require(exc.sqlstate == "42501")
        access = exc.sqlstate
    else:
        require(rows == [(1, "east", state)])
        access = "row"
    return state, {
        "revision": revision,
        "epoch": epoch,
        "active": active,
        "access": access,
        "same_value": original == state,
    }


def trial(sessions, original, key, method):
    owner, seed, fresh, writer, observer, audit = sessions
    # Reset the isolated trial, including its private queue, before issuing a task.
    with owner.transaction():
        owner.execute(original.JOIN_ORDERS)
        owner.execute("TRUNCATE public.handoff_queue, public.handoff_head")
        owner.execute("INSERT INTO public.handoff_head VALUES (1, 'east', 'ga_reader')")
        owner.execute(UPDATE, ("open",))
        owner.execute("UPDATE public.handoff_head SET revision=1")
    reader = status.status_reader(seed)
    hit, versions = admission.capture(reader, seed)
    initial = value = hit.fields["state"]
    require(versions == (1, 1) and initial == "open")
    timeline = []
    result = {}

    def change_role(active):
        # Role membership and the companion issuance counter commit together.
        with owner.transaction():
            ((_, _, previous),) = owner.execute(admission.LOCK).fetchall()
            require(active != previous)
            owner.execute(original.JOIN_ORDERS if active else original.CHANGES["revoked"])
            require(
                owner.execute(
                    "UPDATE public.handoff_head SET epoch=epoch+1, active=%s", (active,)
                ).rowcount
                == 1
            )

    def challenge():
        # While the queue holds the row, attempt an actual competing protocol transaction.
        try:
            change_role(False)
        except psycopg.errors.LockNotAvailable as exc:
            require(exc.sqlstate == "55P03")
            result["change_wait"] = exc.sqlstate
        else:
            raise RuntimeError("Role writer passed the held lock")

    def submit():
        if value is None:
            return "source_unavailable"
        try:
            return admission.admit(
                writer,
                method,
                value,
                versions,
                before_insert=challenge if key == "queue_first" else None,
            )
        except psycopg.errors.LockNotAvailable as exc:
            require(key == "busy" and exc.sqlstate == "55P03")
            require(writer.info.transaction_status.name == "IDLE")
            result["queue_wait"] = exc.sqlstate
            return "unresolved"

    # No sleeps. Each change commits before the next checkpoint. In 'busy' the owner
    # holds a real row lock across the queue attempt without altering the row.
    with owner.transaction() if key == "busy" else nullcontext():
        for step in SCHEDULES[key].split():
            if step == "check" and method == "refresh":
                reply = refreshed(reader, hit, fresh).read({"fields": ["state"]})
                if reply["allowed"]:
                    value = reply["fields"]["state"]
                    result["recheck"] = "row"
                else:
                    require(reply == {"allowed": False, "reason": "source_unavailable"})
                    value = None
                    result["recheck"] = "source_unavailable"
            elif step in {"update", "restore"}:
                changed = "closed" if step == "update" else initial
                require(owner.execute(UPDATE, (changed,)).rowcount == 1)
            elif step in {"revoke", "regrant"}:
                change_role(step == "regrant")
            elif step == "bypass":
                owner.execute(original.CHANGES["revoked"])
            elif step == "lock":
                require(owner.execute(admission.LOCK).rowcount == 1)
            elif step == "queue":
                before = observe(observer, audit, initial)
                result["result"] = submit()
                state, facts = observe(observer, audit, initial)
                require(before == (state, facts))
                rows = observer.execute(QUEUED).fetchall()
                require(rows == ([(1, "east", value)] if result["result"] == "queued" else []))
                result["rows"] = len(rows)
                if rows:
                    result["same_value"] = rows[0][2] == state
            else:
                require(step in {"read", "check"})
            _, facts = observe(observer, audit, initial)
            timeline.append({"step": step, **facts})
        require(observer.execute(QUEUED).fetchall() == rows)
    require(reader.grants.status(reader.grant_id) == "active")
    return timeline, result


def replay(live, socket):
    with ExitStack() as stack:

        def connect(user, *, readonly=False):
            options = "-c lock_timeout=3000 -c statement_timeout=5000"
            if readonly:
                options += " -c default_transaction_read_only=on"
            conn = stack.enter_context(
                psycopg.connect(
                    host=socket,
                    dbname="postgres",
                    user=user,
                    port=5432,
                    passfile=str(Path(socket) / "unused-passfile"),
                    autocommit=True,
                    prepare_threshold=None,
                    connect_timeout=5,
                    options=options,
                )
            )
            require(
                conn.execute(
                    "SELECT current_user, session_user, current_setting('transaction_read_only'), "
                    "current_setting('transaction_isolation')"
                ).fetchone()
                == (user, user, "on" if readonly else "off", "read committed")
            )
            return conn

        owner = connect("fixture_owner")
        require(owner.info.server_version == 170012)
        require(owner.execute("SHOW listen_addresses").fetchone() == ("",))
        owner.execute(live.original.SETUP)
        owner.execute(live.original.CHANGES["matched"])
        owner.execute((HERE / "schema.sql").read_text(encoding="ascii"))
        sessions = (
            owner,
            connect("ga_reader", readonly=True),
            connect("ga_reader", readonly=True),
            connect("ga_handoff"),
            connect("fixture_owner", readonly=True),
            connect("ga_reader", readonly=True),
        )
        require(len({s.info.backend_pid for s in sessions}) == len(sessions))
        cases = {}
        for key in SCHEDULES:
            runs = {}
            for method in METHODS:
                timeline, runs[method] = trial(sessions, live.original, key, method)
                if method == "direct":
                    reference = timeline
                require(timeline == reference)
            cases[key] = {"timeline": reference, "runs": runs}
        return {"postgres": "17.12", "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--accessrisk", type=Path, required=True)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    with (
        fixture.checkout(args.accessrisk) as (_, live),
        live.private_cluster(args.postgres_bin) as socket,
    ):
        data = replay(live, socket)
    from examples.record_read.postgres.handoff.verify import validate

    counts = validate(data)
    body = json.dumps(data, indent=2) + "\n"
    if args.check:
        require(body.encode() == (HERE / "results.json").read_bytes())
        print(json.dumps(counts, indent=2))
    else:
        print(body, end="")


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ImportError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
        psycopg.Error,
    ):
        raise SystemExit(
            "Order handoff replay failed. Check the trusted local inputs and evidence."
        ) from None
