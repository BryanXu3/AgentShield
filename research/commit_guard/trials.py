"""Synthetic T-104 fixture and an independent observer of committed receiver rows."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from agentshield_lab.mainline.commit_guard import CommitGuard, GuardedReceiver, Permit
from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver, connection
from agentshield_lab.mainline.outbox import OutboxItem

TENANT, GRANT = "alpha", "support"
KEY, TICKET, TARGET = "T-104:internal-case:v1", "T-104", "internal-case"
BODY = "Duplicate charge. Queue a review under policy v2."
_EFFECT_TABLES = {"receipts", "guard_inbox", "split_inbox"}


def require(ok: bool, detail: str) -> None:
    if not ok:
        raise RuntimeError(detail)


@dataclass(frozen=True)
class Trial:
    folder: Path
    item: OutboxItem
    permit: Permit
    table: str

    @classmethod
    def start(cls, folder: Path, table: str) -> Trial:
        if table not in _EFFECT_TABLES:
            raise ValueError("Unknown effect table")
        queue = DurableOutbox(folder / "queue.sqlite")
        item = queue.enqueue(idempotency_key=KEY, ticket_id=TICKET, recipient=TARGET, body=BODY)
        sink = folder / "receiver.sqlite"
        permit = CommitGuard(sink).issue(TENANT, GRANT, item)
        if table != "guard_inbox":
            LocalReceiver(sink)
        with connection(sink) as db:
            if table == "split_inbox":
                db.execute(
                    "CREATE TABLE split_inbox (message_key TEXT, item_id TEXT, ticket TEXT, "
                    "recipient TEXT, body TEXT)"
                )
            # The observer commits or rolls back together with the effect. It only
            # samples authority. It does not participate in the permit decision.
            db.executescript(f"""
                CREATE TABLE observations (version INTEGER, active INTEGER, issuance TEXT);
                CREATE TRIGGER observe AFTER INSERT ON {table} BEGIN
                    INSERT INTO observations
                    SELECT version, active, issuance FROM guard_authority
                    WHERE tenant='alpha' AND grant_id='support';
                END;
            """)
        return cls(folder, item, permit, table)

    def persist_permit(self) -> None:
        """Trusted sender metadata for the crash study, outside DurableOutbox's own schema."""
        with connection(self.queue.path) as db:
            db.execute(
                "CREATE TABLE original_permit (message_key TEXT PRIMARY KEY, item_id TEXT, "
                "tenant TEXT, grant_id TEXT, version INTEGER, issuance TEXT)"
            )
            db.execute(
                "INSERT INTO original_permit VALUES (?,?,?,?,?,?)",
                (self.item.idempotency_key, self.item.item_id, *self.permit.identity()),
            )

    @classmethod
    def reopen(cls, folder: Path, table: str) -> Trial:
        """Recover only from disk, never by asking the grant authority for its latest version."""
        queue = DurableOutbox(folder / "queue.sqlite")
        item = queue.get(KEY)
        require(item is not None, "Missing original delivery")
        with connection(queue.path) as db:
            row = db.execute(
                "SELECT tenant, grant_id, version, issuance FROM original_permit "
                "WHERE message_key=? AND item_id=?",
                (KEY, item.item_id),
            ).fetchone()
        require(row is not None, "Missing original permit")
        return cls(folder, item, Permit(*row), table)

    @property
    def sink(self) -> Path:
        return self.folder / "receiver.sqlite"

    @property
    def queue(self) -> DurableOutbox:
        return DurableOutbox(self.folder / "queue.sqlite")

    @property
    def receiver(self) -> GuardedReceiver:
        return GuardedReceiver(str(self.sink), self.permit)

    def change(self, step: str) -> None:
        admin = CommitGuard(self.sink)
        if step == "R":
            require(admin.revoke(self.permit), "Revocation missed its target")
        elif step == "G":
            fresh = admin.issue(TENANT, GRANT, self.item, previous=self.permit)
            require(
                fresh.version == 2 and fresh.issuance != self.permit.issuance, "Wrong successor"
            )
        else:
            raise ValueError("Unexpected policy operation")

    def inspect(self) -> dict:
        """Read the effect itself. The sender's decision and queue are not the oracle."""
        require(self.table in _EFFECT_TABLES, "Unknown effect table")
        with connection(self.sink) as db:
            db.execute("BEGIN")
            events = db.execute("SELECT * FROM observations ORDER BY rowid").fetchall()
            rows = db.execute(f"SELECT * FROM {self.table} ORDER BY rowid").fetchall()
            require(len(events) == len(rows), "Missing insertion observation")
            if self.table == "guard_inbox":
                receipts = db.execute("SELECT COUNT(*) FROM guard_receipts").fetchone()[0]
            else:
                receipts = db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]
        snapshots = []
        for row, event in zip(rows, events, strict=True):
            if self.table == "receipts":
                bound = row["key"] == KEY and json.loads(row["payload"]) == [TICKET, TARGET, BODY]
            else:
                bound = row[-5:] == (KEY, self.item.item_id, TICKET, TARGET, BODY)
                if self.table == "guard_inbox":
                    bound &= row[:4] == self.permit.identity()
            snapshots.append(
                {
                    "active": bool(event["active"]),
                    "version": event["version"],
                    "bound": bound and event["issuance"] == self.permit.issuance,
                }
            )
        return {
            "effects": len(rows),
            "receipts": receipts,
            "unauthorized": sum(
                not (entry["bound"] and entry["active"] and entry["version"] == 1)
                for entry in snapshots
            ),
            "at_write": snapshots,
        }
