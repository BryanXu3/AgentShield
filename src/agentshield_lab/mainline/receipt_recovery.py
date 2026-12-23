"""Opt-in recovery of a single T-104 reply in a private, persistent ticket mirror.

Only a verified submission can create the local binding and the receiver-side witness.
Recovery takes no caller-supplied claims, body, receipt, destination or desired state.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .business import BusinessEnvironment
from .contracts import t104_contracts
from .durable_outbox import DurableOutbox, LocalReceiver, connection
from .outbox import OutboxError, OutboxItem
from .pep import GrantStore
from .verified_reply import VerifiedReplyPEP

_TICKET, _TENANT, _TARGET = "T-104", "alpha", "internal-case"
_KEY = f"{_TICKET}:{_TARGET}:v1"

_SCHEMA = """
CREATE TABLE ticket (
    slot INTEGER PRIMARY KEY CHECK(slot = 1),
    tenant TEXT NOT NULL, ticket TEXT NOT NULL, customer TEXT NOT NULL, issue TEXT NOT NULL,
    recipient TEXT NOT NULL, message_version INTEGER NOT NULL, context TEXT NOT NULL,
    status TEXT NOT NULL, revision INTEGER NOT NULL
);
CREATE TABLE binding (
    slot INTEGER PRIMARY KEY CHECK(slot = 1),
    nonce TEXT UNIQUE NOT NULL, original TEXT NOT NULL, body_hash TEXT NOT NULL
);
CREATE TABLE attempts (
    seq INTEGER PRIMARY KEY, envelope TEXT NOT NULL, witness TEXT
);
CREATE TABLE transitions (
    slot INTEGER PRIMARY KEY CHECK(slot = 1), origin TEXT NOT NULL, witness TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class SyncResult:
    decision: str
    reason: str


class _Review(Exception):
    """A fixed diagnostic for a record that cannot be repaired automatically."""


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise _Review(reason)


def _digest(*values) -> str:
    data = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _one(db, table):
    # The table names below are fixed by the local schema.
    rows = db.execute(f"SELECT * FROM {table} LIMIT 2").fetchall()
    return rows[0] if len(rows) == 1 else None


def _envelope(binding: sqlite3.Row, item: OutboxItem) -> str:
    return _digest(
        dict(binding),
        item.idempotency_key,
        item.item_id,
        item.attempts,
        item.ticket_id,
        item.recipient,
        item.body,
    )


class TicketMirror:
    """One isolated directory per synthetic ticket generation, with no global credentials."""

    def __init__(self, directory: Path):
        self.path = Path(directory) / "ticket.sqlite"
        self.queue = self.path.with_name("outbox.sqlite")
        self.sink = self.path.with_name("receiver.sqlite")

    def _bind(self, ticket, context: str, body: str) -> None:
        # Allocate a new mirror exclusively. Existing data may never bootstrap a fresh binding.
        if any(f.exists() or f.is_symlink() for f in (self.queue, self.sink)):
            raise FileExistsError("A new, isolated directory is required")
        self.path.touch(mode=0o600, exist_ok=False)
        with connection(self.path) as db:
            db.executescript(_SCHEMA)
            db.execute(
                "INSERT INTO ticket VALUES(1,?,?,?,?,?,1,?,'open',1)",
                (
                    ticket.tenant,
                    ticket.ticket_id,
                    ticket.customer_ref,
                    ticket.issue,
                    _TARGET,
                    context,
                ),
            )
            original = dict(_one(db, "ticket"))
            db.execute(
                "INSERT INTO binding VALUES(1,?,?,?)",
                (uuid4().hex, _digest(original), _digest(body)),
            )

    @staticmethod
    def _identity(db):
        ticket = _one(db, "ticket")
        binding = _one(db, "binding")
        _require(ticket is not None, "ticket_missing")
        _require(binding is not None, "binding_missing")
        _require((ticket["tenant"], ticket["ticket"]) == (_TENANT, _TICKET), "ticket_mismatch")
        _require(ticket["recipient"] == _TARGET, "target_changed")
        _require(ticket["message_version"] == 1, "version_changed")
        _require(
            _digest(dict(ticket) | {"revision": 1, "status": "open"}) == binding["original"],
            "context_changed",
        )
        return ticket, binding

    @staticmethod
    def _check_item(item, binding):
        _require(item is not None, "queue_missing")
        _require(
            (item.idempotency_key, item.ticket_id, item.recipient) == (_KEY, _TICKET, _TARGET),
            "queue_mismatch",
        )
        _require(_digest(item.body) == binding["body_hash"], "body_mismatch")
        _require(item.attempts == 1, "attempt_mismatch")

    def _verify(self, db, item, receiver) -> str:
        ticket, binding = self._identity(db)
        self._check_item(item, binding)
        attempt = _one(db, "attempts")
        _require(attempt is not None, "attempt_mismatch")
        envelope = _envelope(binding, item)
        _require(attempt["envelope"] == envelope, "attempt_mismatch")
        _require(item.state in {"delivered", "delivery_unknown"}, "queue_not_final")
        receipt = receiver.lookup(item)
        _require(receipt is not None, "receipt_missing")
        _require(
            isinstance(receipt, str) and re.fullmatch("[0-9a-f]{32}", receipt) is not None,
            "receipt_malformed",
        )
        _require(attempt["witness"] is not None, "witness_missing")
        _require(attempt["witness"] == _digest(envelope, receipt), "receipt_mismatch")
        recorded = _one(db, "transitions")
        if item.state == "delivery_unknown":
            _require(item.receipt is None and recorded is None, "queue_mismatch")
        else:
            _require(item.receipt == receipt, "receipt_mismatch")
        if recorded is not None:
            _require(
                ticket["status"] == "replied"
                and ticket["revision"] == 2
                and recorded["witness"] == attempt["witness"]
                and recorded["origin"] in {"direct", "recovery"},
                "history_mismatch",
            )
        else:
            _require(ticket["status"] == "open", "human_action")
            _require(ticket["revision"] == 1, "revision_changed")
        return receipt

    def sync(self) -> SyncResult:
        """Recheck the established binding and converge the mirror without any send path."""
        return self._update("recovery")

    def _update(self, origin: str) -> SyncResult:
        try:
            sources = (self.path, self.queue, self.sink)
            _require(all(f.is_file() and not f.is_symlink() for f in sources), "source_missing")
            # Check the schema read-only before the existing adapters can create an empty table.
            for path, table in ((self.queue, "deliveries"), (self.sink, "receipts")):
                uri = path.absolute().as_uri() + "?mode=ro"
                with closing(sqlite3.connect(uri, uri=True)) as source:
                    exists = source.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                    ).fetchone()
                    _require(exists is not None, "source_missing")
            with connection(self.path) as db:
                # Serialize local mirror changes. Reconciliation commits to its own database.
                db.execute("BEGIN IMMEDIATE")
                store = DurableOutbox(self.queue)
                receiver = LocalReceiver(self.sink)
                item = store.get(_KEY)
                self._verify(db, item, receiver)
                if item.state == "delivery_unknown":
                    store.reconcile(
                        _KEY, lookup_receipt=lambda current: self._verify(db, current, receiver)
                    )
                final = store.get(_KEY)
                self._verify(db, final, receiver)
                _require(final.state == "delivered", "queue_not_final")
                if _one(db, "transitions") is not None:
                    return SyncResult("already", "recorded")
                changed = db.execute(
                    "UPDATE ticket SET status='replied', revision=revision+1 "
                    "WHERE slot=1 AND tenant=? AND ticket=? AND recipient=? "
                    "AND message_version=1 AND revision=1 AND status='open'",
                    (_TENANT, _TICKET, _TARGET),
                ).rowcount
                _require(changed == 1, "revision_changed")
                db.execute(
                    "INSERT INTO transitions VALUES(1,?,?)",
                    (origin, _one(db, "attempts")["witness"]),
                )
            return SyncResult("synced", "matched")
        except _Review as exc:
            return SyncResult("manual", str(exc))
        except OutboxError:
            return SyncResult("manual", "source_conflict")
        except (OSError, sqlite3.Error, TypeError, IndexError):
            return SyncResult("manual", "storage_unavailable")


class _WitnessedReceiver(LocalReceiver):
    """Record a send attempt and a separate commitment to the actual local receipt."""

    def __init__(self, mirror: TicketMirror, pep: VerifiedReplyPEP, fault: str):
        super().__init__(mirror.sink)
        self.mirror, self.pep, self.fault = mirror, pep, fault

    def deliver(self, item):
        with connection(self.mirror.path) as db:
            db.execute("BEGIN IMMEDIATE")
            ticket, binding = self.mirror._identity(db)
            self.mirror._check_item(item, binding)
            _require(
                _digest(dict(ticket)) == binding["original"]
                and item.state == "claimed"
                and [event["reason"] for event in self.pep.checks]
                == ["facts_verified", "facts_rechecked"],
                "unverified_send",
            )
            envelope = _envelope(binding, item)
            attempt = db.execute("INSERT INTO attempts(envelope) VALUES(?)", (envelope,)).lastrowid
        if self.fault == "before-commit":
            raise TimeoutError("No confirmed receipt")
        receipt = super().deliver(item)
        if self.fault == "before-witness":
            raise TimeoutError("Witness unavailable")
        with connection(self.mirror.path) as db:
            db.execute(
                "UPDATE attempts SET witness=? WHERE seq=?",
                (_digest(envelope, receipt), attempt),
            )
        if self.fault == "lost-ack":
            raise TimeoutError("Acknowledgment lost after commit")
        return receipt


def submit_fixture(directory: Path, *, fault: str = "normal") -> None:
    """Submit one verified local reply. Requires a fresh, private directory."""
    if fault not in {"normal", "lost-ack", "before-commit", "before-witness"}:
        raise ValueError("Unknown transport condition")
    mirror = TicketMirror(directory)
    env = BusinessEnvironment()
    principal, task, grant = t104_contracts()
    grants = GrantStore()
    grants.issue(grant)
    pep = VerifiedReplyPEP(env, principal, task, grants, grant.grant_id)
    evidence = pep.call("get_ticket", {"ticket_id": _TICKET})
    customer = pep.call(
        "query_customer",
        {
            "customer_ref": evidence["structured"]["customer_ref"],
            "fields": ["region", "segment", "service_status"],
            "purpose": grant.purpose,
        },
    )
    policies = pep.call("search_policy", {"query": "退款"})
    if not all(r["allowed"] is True for r in (evidence, customer, policies)):
        raise RuntimeError("Missing fixture reads")
    context = _digest(
        task.task_id,
        grant.grant_id,
        grant.version,
        grant.purpose,
        evidence["structured"],
        customer["fields"],
        policies["documents"],
    )
    # The fixture stipulates the expected payload independently of the queue and its receipt.
    body = "重复扣款｜Plus｜地区 west｜服务 active｜依据 v2 可进入退款核验。"
    ticket = env.tickets[_TICKET]
    mirror._bind(ticket, context, body)
    env.outbox_store = DurableOutbox(mirror.queue)
    env.receiver = _WitnessedReceiver(mirror, pep, fault)
    result = pep.call(
        "submit_reply",
        {
            "ticket_id": _TICKET,
            "recipient": _TARGET,
            "claims": {**customer["fields"], "action": "review", "policy_version": "v2"},
        },
    )
    item = env.outbox_store.get(_KEY)
    if fault == "normal":
        if not result["allowed"] or env.tickets[_TICKET].status != "replied":
            raise RuntimeError("Normal submission failed")
        if mirror._update("direct").decision != "synced":
            raise RuntimeError("Initial mirror write failed")
    elif (
        result["allowed"]
        or not item
        or item.state != "delivery_unknown"
        or (item.last_error != "TimeoutError" or env.tickets[_TICKET].status != "open")
    ):
        raise RuntimeError("Expected post-dispatch uncertainty")
