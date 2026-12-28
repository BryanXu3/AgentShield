"""Read a stopped, trusted T-104 pair. Never open a live or uncheckpointed snapshot.

Only dedicated single-operation files are supported. Two independent SQLite
snapshots cannot establish a common point in time or prove an absent history.
"""

from __future__ import annotations

import math
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .commit_guard import GuardedReceiver, Permit, _message
from .contracts import Grant
from .delivery_schema import QUEUE, RECIPIENT, installed
from .durable_outbox import DurableOutbox
from .outbox import OutboxError
from .receipt_closure import ReceiptClosure, _digest, _operation
from .ticket_delivery import KEY, DeliveryApproval, _scope


@dataclass(frozen=True)
class Inspection:
    """Fixed codes only. The queue stage and recipient evidence can disagree in time."""

    stage: str
    permission: str
    evidence: str
    advice: str


_REVIEW = Inspection("review", "unknown", "unknown", "manual_review")


def _check(condition):
    if not condition:
        raise ValueError("Snapshot needs review")


@contextmanager
def _open(path: Path, schema):
    # Immutable mode skips journal recovery. Reject any sign of unfinished work.
    _check(path.is_file() and not path.is_symlink())
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = path.with_name(path.name + suffix)
        _check(not sidecar.exists() and not sidecar.is_symlink())
    uri = path.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        _check(db.execute("PRAGMA quick_check(1)").fetchone() == ("ok",))
        _check(db.execute("PRAGMA foreign_key_check").fetchone() is None)
        tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        _check({name for (name,) in tables} == schema.keys())
        _check(installed(db, schema))
        db.row_factory = sqlite3.Row
        rows = {}
        for name, fields in schema.items():
            # Fixed internal names. Missing columns count as an unsupported schema.
            items = db.execute(f"SELECT {fields} FROM {name} LIMIT 2").fetchall()
            _check(len(items) <= 1)
            rows[name] = items[0] if items else None
        yield db, rows


def _token(value):
    return type(value) is str and len(value) == 32 and all(c in "0123456789abcdef" for c in value)


def _queue_item(row, bound):
    item = DurableOutbox._item(row)
    state = item.state
    unclaimed = state in ("awaiting_permit", "guarded_queued")
    _check(
        state
        in {
            "awaiting_permit",
            "guarded_queued",
            "claimed",
            "delivery_unknown",
            "canceled",
            "delivered",
            "not_delivered",
        }
    )
    _check(item.idempotency_key == KEY and _token(item.item_id))
    _check(item.ticket_id == "T-104" and item.recipient == "internal-case")
    _check(type(item.attempts) is int and item.attempts == int(not unclaimed))
    _check(bound == (row["guard_operation"] is not None) == (state != "awaiting_permit"))
    _check(_token(row["owner"]) if state == "claimed" else row["owner"] is None)
    _check(_token(item.receipt) if state == "delivered" else item.receipt is None)
    lease = row["lease"]
    if lease is not None:
        _check(type(lease) in (float, int) and math.isfinite(lease) and lease > 0)
    if state != "delivered":
        _check((lease is None) == (unclaimed or state == "not_delivered"))
    if state == "canceled":
        _check(item.last_error in {"authorization_changed", "authorization_unavailable"})
    elif state == "delivery_unknown":
        _check(isinstance(item.last_error, str) and item.last_error)
    else:
        _check(item.last_error is None)
    return item


def _result(stage, permission, evidence):
    if permission.startswith("successor_"):
        advice = "preserve_successor"
    elif stage in {"delivered", "not_delivered"} or (
        stage == "canceled" and evidence in {"revoked", "superseded"}
    ):
        advice = "retain_record"
    elif evidence in {"receipt", "revoked", "superseded"}:
        advice = "review_lease" if stage == "claimed" else "review_recovery"
    elif permission == "active":
        advice = "review_live_permit"
    elif permission == "retired":
        advice = "check_retirement"
    else:
        advice = "check_source"
    return Inspection(stage, permission, evidence, advice)


def _inspect(queue, db, rows, grant, expected, origin):
    queued, binding = queue["deliveries"], queue["sender_bindings"]
    if queued is None:
        _check(binding is None and expected is None and not any(rows.values()))
        return _result("empty", "not_seen", "none")

    item = _queue_item(queued, binding is not None)
    message = _message(item)
    authority = rows["guard_authority"]
    if authority is None:
        _check(binding is None and expected is None and not any(rows.values()))
        return _result("staged", "not_seen", "none")

    # A new TicketDelivery directory starts at recipient version one. Before
    # binding, only an independent approval can identify a replaced issuance.
    current = Permit(*authority[:4])
    _check(_token(current.issuance) and authority[5:] == message)
    if binding is not None:
        _check(binding["key"] == KEY)
        permit = Permit(*binding[1:5])
    else:
        permit = expected.permit if expected else current
    _check(permit.identity()[:3] == (grant.tenant_id, _scope(grant), 1))
    _check(_token(permit.issuance))
    if expected is not None:
        _check(permit == expected.permit and message == _message(expected.item))
    seen = ReceiptClosure._authority(db, permit, message)
    permission = "active" if seen.active else "retired"
    if seen.version != permit.version:
        permission = "successor_" + permission

    enrollment = rows["closure_enrollment"]
    inbox, receipt = rows["guard_inbox"], rows["guard_receipts"]
    acceptance, prior = rows["closure_acceptance"], rows["closure_proofs"]
    if enrollment is None:
        _check(binding is None and not any((inbox, receipt, acceptance, prior)))
        return _result("issued", permission, "none")

    operation = _operation(permit, message)
    _check(tuple(enrollment) == (*permit.identity()[:3], operation))
    if binding is not None:
        # SenderResolution pins the original path in addition to the message.
        _check(queued["guard_operation"] == _digest("sender-v1", origin, operation))
    stage = item.state if binding else "enrolled"
    if stage == "guarded_queued":
        stage = "bound"
    evidence = "pending" if permission == "active" else "none"
    proof = None
    if inbox or receipt or acceptance:
        _check(inbox and receipt and acceptance and prior is None)
        _check(stage in {"claimed", "delivery_unknown", "delivered"})
        token = GuardedReceiver(origin, permit)._receipt(db, message)
        _check(_token(token) and tuple(acceptance) == (operation, token))
        _check(stage != "delivered" or item.receipt == token)
        evidence = "receipt"
    elif prior is not None:
        _check(prior["operation"] == operation and _token(prior["proof_id"]))
        _check(_token(prior["seen_issuance"]) and type(prior["seen_version"]) is int)
        # The existing-row branch checks the retirement witness and checksum.
        # Never call this helper for an absent row, which would request issuance.
        proof = ReceiptClosure._proof(db, operation, permit, seen, prior)
        evidence = proof.reason

    _check(stage != "delivered" or evidence == "receipt")
    if stage == "not_delivered":
        _check(proof is not None)
        _check(binding[5:] == (proof.proof_id, proof.reason, proof.observed_version))
    elif binding is not None:
        _check(binding[5:] == (None, None, None))
    return _result(stage, permission, evidence)


def inspect_ticket(
    directory: Path,
    *,
    source_grant: Grant,
    original_directory: Path | None = None,
    expected: DeliveryApproval | None = None,
) -> Inspection:
    """Inspect stopped local files using the trusted source grant and optional original approval.

    For a relocated copy, supply the original directory for the sender's path
    binding. That path is never opened. Missing or inconsistent evidence
    yields a fixed review result. No authority is granted or withdrawn.
    """
    try:
        folder = directory.absolute()
        queue, recipient = folder / "queue.sqlite", folder / "recipient.sqlite"
        _check(type(source_grant) is Grant and source_grant.tenant_id == "alpha")
        _check(type(source_grant.version) is int and source_grant.version > 0)
        _check(expected is None or type(expected) is DeliveryApproval)
        _check(not folder.is_symlink() and not queue.samefile(recipient))
        origin = str((original_directory or folder).absolute() / "recipient.sqlite")
        with _open(queue, QUEUE) as (_, sender), _open(recipient, RECIPIENT) as (db, rows):
            return _inspect(sender, db, rows, source_grant, expected, origin)
    except (OSError, sqlite3.Error, OutboxError, TypeError, ValueError, IndexError, AttributeError):
        return _REVIEW
