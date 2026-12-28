"""Optional recipient-side finality for one enrolled CommitGuard operation.

Only the original receiver can verify the evidence. No method changes the
grant, writes an inbox entry, sends a request or finalizes the sender's queue.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NamedTuple
from uuid import uuid4

from .commit_guard import GuardedReceiver, Permit, ReceiptConflict, _message
from .delivery_schema import RECIPIENT, installed
from .outbox import OutboxItem


class ClosureConflict(ReceiptConflict):
    """Missing or inconsistent evidence requires review."""


@dataclass(frozen=True)
class NonDeliveryProof:
    proof_id: str
    operation: str
    reason: Literal["revoked", "superseded"]
    observed_version: int


@dataclass(frozen=True)
class Resolution:
    status: Literal["delivered", "pending", "closed"]
    receipt: str | None = None
    proof: NonDeliveryProof | None = None


class _Authority(NamedTuple):
    version: int
    issuance: str
    active: int

    def follows(self, seen: _Authority) -> bool:
        """Within one issuance the only state transition is active to revoked."""
        if self.version != seen.version:
            return self.version > seen.version
        return self.issuance == seen.issuance and (seen.active == 1 or self.active == 0)


def _digest(*values) -> str:
    data = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def _operation(permit: Permit, message: tuple[str, ...]) -> str:
    return _digest("receipt-closure-v1", permit.identity(), message)


def _require(condition: bool, detail: str) -> None:
    if not condition:
        raise ClosureConflict(detail)


class ReceiptClosure:
    """Install an enrollment and non-delivery ledger alongside a trusted CommitGuard."""

    def __init__(self, path: str | Path, *, install: bool = True):
        self.path = str(Path(path).absolute())
        if not install:
            with self._db(write=False) as db:
                _require(installed(db, RECIPIENT), "Missing recipient ledger")
            return
        with self._db(write=True) as db:
            for name in ("guard_authority", "guard_inbox", "guard_receipts"):
                _require(
                    db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
                    ).fetchone()
                    is not None,
                    "Missing CommitGuard state",
                )
            db.execute("""
                CREATE TABLE IF NOT EXISTS closure_enrollment (
                    tenant TEXT NOT NULL, grant_id TEXT NOT NULL, version INTEGER NOT NULL,
                    operation TEXT NOT NULL UNIQUE,
                    PRIMARY KEY (tenant, grant_id, version)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS closure_acceptance (
                    operation TEXT PRIMARY KEY NOT NULL REFERENCES closure_enrollment(operation),
                    receipt TEXT NOT NULL UNIQUE
                )
            """)
            # Keep one witness in the same transaction as each enrolled receipt.
            # Losing an inbox/receipt pair later must not create negative evidence.
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS closure_record_receipt
                AFTER INSERT ON guard_receipts BEGIN
                    INSERT INTO closure_acceptance (operation, receipt)
                    SELECT e.operation, NEW.receipt FROM guard_inbox i
                    JOIN closure_enrollment e USING (tenant, grant_id, version)
                    WHERE i.tenant=NEW.tenant AND i.message_key=NEW.message_key;
                END
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS closure_proofs (
                    operation TEXT PRIMARY KEY NOT NULL REFERENCES closure_enrollment(operation),
                    proof_id TEXT NOT NULL UNIQUE, seen_version INTEGER NOT NULL,
                    seen_issuance TEXT NOT NULL,
                    seen_active INTEGER NOT NULL CHECK(seen_active IN (0,1)),
                    checksum TEXT NOT NULL
                )
            """)

    @contextmanager
    def _db(self, *, write: bool):
        # Missing files must never silently become empty replacement databases.
        uri = Path(self.path).as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def enroll(self, permit: Permit, item: OutboxItem) -> None:
        """Bind a trusted, currently valid operation before releasing it to a worker."""
        message = _message(item)
        operation = _operation(permit, message)
        with self._db(write=True) as db:
            receiver = GuardedReceiver(self.path, permit)
            _require(receiver._current(db, message), "Original permission is not current")
            _require(receiver._receipt(db, message) is None, "Operation already delivered")
            db.execute(
                "INSERT INTO closure_enrollment VALUES (?,?,?,?) "
                "ON CONFLICT(tenant,grant_id,version) DO NOTHING",
                (*permit.identity()[:3], operation),
            )
            row = self._registration(db, permit)
            _require(row is not None and row["operation"] == operation, "Enrollment conflict")
            _require(row["receipt"] is None, "Historical acceptance exists")

    @staticmethod
    def _registration(db, permit: Permit):
        return db.execute(
            "SELECT operation, receipt FROM closure_enrollment "
            "LEFT JOIN closure_acceptance USING (operation) "
            "WHERE tenant=? AND grant_id=? AND version=?",
            permit.identity()[:3],
        ).fetchone()

    def _receipt(self, db, permit: Permit, message: tuple[str, ...]) -> tuple[str | None, bool]:
        """A newer grant may legitimately occupy the same key after retirement."""
        row = db.execute(
            "SELECT grant_id, version, issuance, item_id, ticket, recipient, body "
            "FROM guard_inbox WHERE tenant=? AND message_key=?",
            (permit.tenant, message[0]),
        ).fetchone()
        if row is None or row[:2] == (permit.grant_id, permit.version):
            # CommitGuard checks the matching peer row, payload and receipt checksum.
            return GuardedReceiver(self.path, permit)._receipt(db, message), False
        other = Permit(permit.tenant, *row[:3])
        other_message = (message[0], *row[3:])
        _require(
            GuardedReceiver(self.path, other)._receipt(db, other_message) is not None,
            "Missing receipt for another operation",
        )
        return None, True

    @staticmethod
    def _authority(db, permit: Permit, message: tuple[str, ...]) -> _Authority:
        row = db.execute(
            "SELECT version, issuance, active, message_key, item_id, ticket, recipient, body "
            "FROM guard_authority WHERE tenant=? AND grant_id=?",
            (permit.tenant, permit.grant_id),
        ).fetchone()
        _require(row is not None, "Missing authority")
        version, issuance, active = row[:3]
        _require(type(version) is int and version >= permit.version, "Authority moved backwards")
        _require(type(issuance) is str and bool(issuance) and active in (0, 1), "Invalid authority")
        if version == permit.version:
            _require(issuance == permit.issuance and row[3:] == message, "Authority mismatch")
        else:
            _require(issuance != permit.issuance, "Reused issuance")
        return _Authority(version, issuance, active)

    @staticmethod
    def _proof(db, operation: str, permit: Permit, current: _Authority, row) -> NonDeliveryProof:
        if row is None:
            proof_id = uuid4().hex
            seen = current
            checksum = _digest("retirement-v1", operation, proof_id, seen)
            db.execute(
                "INSERT INTO closure_proofs VALUES (?,?,?,?,?,?)",
                (operation, proof_id, *seen, checksum),
            )
        else:
            proof_id = row["proof_id"]
            seen = _Authority(row["seen_version"], row["seen_issuance"], row["seen_active"])
            _require(
                row["checksum"] == _digest("retirement-v1", operation, proof_id, seen),
                "Damaged proof",
            )
        _require(current.follows(seen), "Retirement witness no longer consistent")
        if seen.version == permit.version:
            _require(seen.issuance == permit.issuance and not seen.active, "Missing revocation")
            return NonDeliveryProof(proof_id, operation, "revoked", seen.version)
        _require(
            seen.version > permit.version and seen.issuance != permit.issuance,
            "Invalid successor",
        )
        return NonDeliveryProof(proof_id, operation, "superseded", seen.version)

    def _inspect(self, db, permit: Permit, message: tuple[str, ...], *, record: bool) -> Resolution:
        operation = _operation(permit, message)
        receipt, occupied = self._receipt(db, permit, message)
        prior = db.execute(
            "SELECT * FROM closure_proofs WHERE operation=?", (operation,)
        ).fetchone()
        enrollment = self._registration(db, permit)
        if enrollment is not None:
            _require(enrollment["operation"] == operation, "Enrollment mismatch")
            _require(enrollment["receipt"] == receipt, "Acceptance witness mismatch")
        if receipt is not None:
            _require(prior is None, "Contradictory terminal evidence")
            return Resolution("delivered", receipt=receipt)

        _require(enrollment is not None, "Missing exact enrollment")
        current = self._authority(db, permit, message)
        if current.version == permit.version and current.active:
            _require(prior is None and not occupied, "Active operation has conflicting evidence")
            return Resolution("pending")
        _require(record or prior is not None, "Missing durable proof")
        proof = self._proof(db, operation, permit, current, prior)
        return Resolution("closed", proof=proof)

    def resolve(self, permit: Permit, item: OutboxItem) -> Resolution:
        """Read an exact acknowledgement or, if retired, durably record non-delivery."""
        message = _message(item)
        with self._db(write=True) as db:
            result = self._inspect(db, permit, message, record=True)
            if result.status == "closed":
                # A trigger can suppress an INSERT without raising an error.
                _require(
                    self._inspect(db, permit, message, record=False) == result,
                    "Retirement evidence did not persist",
                )
        return result

    def verify(self, permit: Permit, item: OutboxItem, proof: NonDeliveryProof) -> bool:
        """Recheck stored negative evidence in a read-only snapshot. Never create a proof."""
        if type(proof) is not NonDeliveryProof:
            return False
        return self.verify_enrolled(permit, item, Resolution("closed", proof=proof))

    def verify_enrolled(self, permit: Permit, item: OutboxItem, result: Resolution) -> bool:
        """Recheck a result against an exact enrollment in one read-only snapshot."""
        if type(result) is not Resolution:
            return False
        proof = result.proof
        if proof is not None and (
            type(proof) is not NonDeliveryProof or type(proof.observed_version) is not int
        ):
            return False
        try:
            with self._db(write=False) as db:
                if self._registration(db, permit) is None:
                    return False
                return self._inspect(db, permit, _message(item), record=False) == result
        except (ReceiptConflict, ValueError):
            return False
