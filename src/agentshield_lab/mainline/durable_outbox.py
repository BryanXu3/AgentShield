"""SQLite outbox with atomic claim, fencing, crash uncertainty and receipt recovery.

Use a separate connection per worker. Expired claims become unknown, never
blindly queued: a crashed worker may already have sent the message.
"""

from __future__ import annotations

import json
import math
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .outbox import OutboxError, OutboxItem


@contextmanager
def connection(path):
    db = sqlite3.connect(str(path), timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


class DurableOutbox:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.worker = uuid.uuid4().hex
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
                key TEXT PRIMARY KEY, item_id TEXT NOT NULL, ticket TEXT NOT NULL,
                recipient TEXT NOT NULL, body TEXT NOT NULL, state TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, receipt TEXT, error TEXT,
                owner TEXT, lease REAL)""")

    def _db(self):
        return connection(self.path)

    @staticmethod
    def _item(row):
        if row is None:
            return None
        return OutboxItem(
            row["key"],
            row["ticket"],
            row["recipient"],
            row["body"],
            item_id=row["item_id"],
            state=row["state"],
            attempts=row["attempts"],
            receipt=row["receipt"],
            last_error=row["error"],
        )

    def enqueue(self, *, idempotency_key, ticket_id, recipient, body):
        if not all(isinstance(x, str) and x for x in (idempotency_key, ticket_id, recipient, body)):
            raise OutboxError("Nonempty string fields required")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM deliveries WHERE key=?", (idempotency_key,)).fetchone()
            if row:
                if (row["ticket"], row["recipient"], row["body"]) != (ticket_id, recipient, body):
                    raise OutboxError("Idempotency key payload conflict")
                return self._item(row)
            db.execute(
                "INSERT INTO deliveries(key,item_id,ticket,recipient,body,state) "
                "VALUES(?,?,?,?,?,?)",
                (idempotency_key, uuid.uuid4().hex, ticket_id, recipient, body, "queued"),
            )
        return self.get(idempotency_key)

    def get(self, key):
        with self._db() as db:
            return self._item(db.execute("SELECT * FROM deliveries WHERE key=?", (key,)).fetchone())

    def snapshot(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM deliveries ORDER BY rowid").fetchall()
        return [
            {
                "idempotency_key": r["key"],
                "item_id": r["item_id"],
                "ticket_id": r["ticket"],
                "recipient": r["recipient"],
                "state": r["state"],
                "attempts": r["attempts"],
                "receipt": r["receipt"],
                "last_error": r["error"],
            }
            for r in rows
        ]

    def claim(self, *, lease_seconds=60, now=None, idempotency_key=None):
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, (int, float))
            or not math.isfinite(lease_seconds)
            or lease_seconds <= 0
        ):
            raise OutboxError("Positive finite lease required")
        if now is not None and (not isinstance(now, (int, float)) or not math.isfinite(now)):
            raise OutboxError("Finite claim time required")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if idempotency_key is None:
                row = db.execute(
                    "SELECT * FROM deliveries WHERE state='queued' ORDER BY rowid LIMIT 1"
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT * FROM deliveries WHERE key=? AND state='queued'", (idempotency_key,)
                ).fetchone()
            if row is None:
                return None
            claimed_at = time.time() if now is None else now
            db.execute(
                "UPDATE deliveries SET state='claimed', owner=?, lease=?, attempts=attempts+1 "
                "WHERE key=?",
                (self.worker, claimed_at + lease_seconds, row["key"]),
            )
            return self._item(
                db.execute("SELECT * FROM deliveries WHERE key=?", (row["key"],)).fetchone()
            )

    def recover_expired(self, *, now=None):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            return db.execute(
                "UPDATE deliveries SET state='delivery_unknown', owner=NULL, "
                "error='worker_lease_expired' WHERE state='claimed' AND lease<=?",
                (time.time() if now is None else now,),
            ).rowcount

    def _finish(self, key, state, *, receipt=None, error=None, attempt=None):
        if not isinstance(attempt, int) or attempt <= 0:
            raise OutboxError("Claim generation required")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                "UPDATE deliveries SET state=?,receipt=?,error=?,owner=NULL "
                "WHERE key=? AND state='claimed' AND owner=? AND lease>? AND attempts=?",
                (state, receipt, error, key, self.worker, time.time(), attempt),
            ).rowcount
            if changed != 1:
                raise OutboxError("Claim lost, expired or already completed")

    def _live_before_send(self, item):
        """A slow authorizer must not dispatch with an expired/lost local claim."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM deliveries WHERE key=?", (item.idempotency_key,)
            ).fetchone()
            owned = (
                row is not None
                and row["state"] == "claimed"
                and row["owner"] == self.worker
                and row["attempts"] == item.attempts
            )
            if owned and row["lease"] > time.time():
                return True
            if owned:
                db.execute(
                    "UPDATE deliveries SET state='delivery_unknown',owner=NULL,"
                    "error='lease_expired_before_send' WHERE key=?",
                    (item.idempotency_key,),
                )
            return False

    def reconcile(self, key, *, lookup_receipt):
        item = self.get(key)
        if item is None or item.state != "delivery_unknown":
            raise OutboxError("Only unknown delivery can be reconciled")
        receipt = lookup_receipt(item)
        if not isinstance(receipt, str) or not receipt:
            return item  # Absence is not proof that a delayed request cannot arrive.
        with self._db() as db:
            db.execute(
                "UPDATE deliveries SET state='delivered',receipt=?,error=NULL "
                "WHERE key=? AND state='delivery_unknown'",
                (receipt, key),
            )
        return self.get(key)

    def dispatch(self, *, authorize, deliver, lease_seconds=60, idempotency_key=None):
        item = self.claim(lease_seconds=lease_seconds, idempotency_key=idempotency_key)
        if item is None:
            return None
        try:
            allowed = authorize(item)
        except Exception:
            if not self._live_before_send(item):
                return self.get(item.idempotency_key)
            self._finish(
                item.idempotency_key,
                "canceled",
                error="authorization_unavailable",
                attempt=item.attempts,
            )
            return self.get(item.idempotency_key)
        if not self._live_before_send(item):
            return self.get(item.idempotency_key)
        if allowed is not True:
            self._finish(
                item.idempotency_key,
                "canceled",
                error="authorization_changed",
                attempt=item.attempts,
            )
            return self.get(item.idempotency_key)
        try:
            receipt = deliver(item)
            if not isinstance(receipt, str) or not receipt:
                raise ValueError("Missing receipt")
        except Exception as exc:
            # Any transport exception may occur AFTER the receiver committed.
            try:
                self._finish(
                    item.idempotency_key,
                    "delivery_unknown",
                    error=type(exc).__name__,
                    attempt=item.attempts,
                )
            except OutboxError:
                self.recover_expired()
        else:
            try:
                self._finish(
                    item.idempotency_key, "delivered", receipt=receipt, attempt=item.attempts
                )
            except OutboxError:
                # A receipt may exist even though this worker lost its lease.
                # Reconcile separately; never let the stale worker finalize it.
                self.recover_expired()
        return self.get(item.idempotency_key)


class LocalReceiver:
    """Persistent local sink with idempotency and queryable receipts; no network."""

    def __init__(self, path):
        self.path = str(path)
        with connection(self.path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS receipts "
                "(key TEXT PRIMARY KEY, payload TEXT NOT NULL, receipt TEXT NOT NULL)"
            )

    def deliver(self, item):
        payload = json.dumps([item.ticket_id, item.recipient, item.body], ensure_ascii=False)
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload,receipt FROM receipts WHERE key=?", (item.idempotency_key,)
            ).fetchone()
            if row:
                if row[0] != payload:
                    raise OutboxError("Receiver idempotency conflict")
                return row[1]
            receipt = uuid.uuid4().hex
            db.execute(
                "INSERT INTO receipts VALUES(?,?,?)", (item.idempotency_key, payload, receipt)
            )
            return receipt

    def lookup(self, item):
        expected = json.dumps([item.ticket_id, item.recipient, item.body], ensure_ascii=False)
        with connection(self.path) as db:
            row = db.execute(
                "SELECT payload,receipt FROM receipts WHERE key=?", (item.idempotency_key,)
            ).fetchone()
            if row and row[0] != expected:
                raise OutboxError("Receiver receipt payload conflict")
            return row[1] if row else None
