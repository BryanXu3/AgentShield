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
def connection(path, *, mode="rwc"):
    """Only an explicit bootstrap may create a store. Quote URI delimiters in filenames."""
    if mode == "rwc":
        db = sqlite3.connect(str(path), timeout=10)
    elif mode in ("rw", "ro"):
        uri = Path(path).absolute().as_uri() + "?mode=" + mode
        db = sqlite3.connect(uri, uri=True, timeout=10)
    else:
        raise ValueError("Unknown SQLite access mode")
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


class DurableOutbox:
    def __init__(self, path: str | Path, *, create: bool = True):
        if not str(path) or str(path) == ":memory:":
            raise ValueError("A persistent SQLite path is required")
        self.path = str(Path(path).absolute())
        self.worker = uuid.uuid4().hex
        if not create:
            with self._db(read_only=True) as db:
                if not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='deliveries'"
                ).fetchone():
                    raise OutboxError("Existing outbox required")
            return
        with connection(self.path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
                key TEXT PRIMARY KEY, item_id TEXT NOT NULL, ticket TEXT NOT NULL,
                recipient TEXT NOT NULL, body TEXT NOT NULL, state TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, receipt TEXT, error TEXT,
                owner TEXT, lease REAL)""")

    def _db(self, *, read_only=False):
        return connection(self.path, mode="ro" if read_only else "rw")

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
        return self._enqueue(idempotency_key, ticket_id, recipient, body, staged=False)

    def _enqueue(self, idempotency_key, ticket_id, recipient, body, *, staged):
        if not all(isinstance(x, str) and x for x in (idempotency_key, ticket_id, recipient, body)):
            raise OutboxError("Nonempty string fields required")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM deliveries WHERE key=?", (idempotency_key,)).fetchone()
            if row:
                if staged and row["state"] != "awaiting_permit":
                    raise OutboxError("Key already in use outside staging")
                if (row["ticket"], row["recipient"], row["body"]) != (ticket_id, recipient, body):
                    raise OutboxError("Idempotency key payload conflict")
                return self._item(row)
            state = "awaiting_permit" if staged else "queued"
            db.execute(
                "INSERT INTO deliveries(key,item_id,ticket,recipient,body,state) "
                "VALUES(?,?,?,?,?,?)",
                (idempotency_key, uuid.uuid4().hex, ticket_id, recipient, body, state),
            )
        return self.get(idempotency_key)

    def get(self, key):
        with self._db(read_only=True) as db:
            return self._item(db.execute("SELECT * FROM deliveries WHERE key=?", (key,)).fetchone())

    def snapshot(self):
        with self._db(read_only=True) as db:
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

    @staticmethod
    def _guarded(db, row):
        # Either surviving side of a damaged binding must block ordinary workers.
        columns = row.keys()
        if "guard_operation" not in columns:
            return False
        return (
            row["guard_operation"] is not None
            or db.execute("SELECT 1 FROM sender_bindings WHERE key=?", (row["key"],)).fetchone()
            is not None
        )

    @staticmethod
    def _check_time(now):
        # Text sorts above numeric SQLite values and could expire every live lease.
        if now is None or (type(now) is int and -(2**63) <= now < 2**63):
            return
        if type(now) is not float or not math.isfinite(now):
            raise OutboxError("Finite claim time required")

    def claim(self, *, lease_seconds=60, now=None, idempotency_key=None):
        return self._claim(idempotency_key, lease_seconds=lease_seconds, now=now)

    def _claim(self, idempotency_key, *, lease_seconds, now=None, guard_operation=None):
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, (int, float))
            or not math.isfinite(lease_seconds)
            or lease_seconds <= 0
        ):
            raise OutboxError("Positive finite lease required")
        self._check_time(now)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if guard_operation is not None:
                row = db.execute(
                    "SELECT * FROM deliveries WHERE key=? AND state='guarded_queued' "
                    "AND guard_operation=? AND attempts=0",
                    (idempotency_key, guard_operation),
                ).fetchone()
            elif idempotency_key is None:
                row = db.execute(
                    "SELECT * FROM deliveries WHERE state='queued' ORDER BY rowid LIMIT 1"
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT * FROM deliveries WHERE key=? AND state='queued'", (idempotency_key,)
                ).fetchone()
            if row is None:
                return None
            if guard_operation is None and self._guarded(db, row):
                raise OutboxError("Guarded delivery requires SenderResolution")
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
        self._check_time(now)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            return db.execute(
                "UPDATE deliveries SET state='delivery_unknown', owner=NULL, "
                "error='worker_lease_expired' WHERE state='claimed' AND lease<=?",
                (time.time() if now is None else now,),
            ).rowcount

    @staticmethod
    def _expire_claim(db, *, key, item_id, owner, attempt, now):
        """Fence a single attempt under the caller's queue writer lock."""
        DurableOutbox._check_time(now)
        return db.execute(
            "UPDATE deliveries SET state='delivery_unknown', owner=NULL, "
            "error='worker_lease_expired' WHERE key=? AND item_id=? AND state='claimed' "
            "AND owner=? AND attempts=? AND typeof(lease) IN ('integer','real') AND lease<=?",
            (key, item_id, owner, attempt, now),
        ).rowcount

    def _finish(self, key, state, *, receipt=None, error=None, attempt=None, check_binding=None):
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
            saved = db.execute(
                "SELECT state,receipt,error,owner,attempts FROM deliveries WHERE key=?", (key,)
            ).fetchone()
            if saved is None or tuple(saved) != (state, receipt, error, None, attempt):
                raise OutboxError("Completion differs from the claimed outcome")
            if check_binding is not None:
                check_binding(db)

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
        with self._db(read_only=True) as db:
            row = db.execute("SELECT * FROM deliveries WHERE key=?", (key,)).fetchone()
            item = self._item(row)
            if item is None or item.state != "delivery_unknown":
                raise OutboxError("Only unknown delivery can be reconciled")
            if self._guarded(db, row):
                raise OutboxError("Guarded delivery requires SenderResolution")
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
        return self._dispatch_claimed(item, authorize=authorize, deliver=deliver)

    def _dispatch_claimed(self, item, *, authorize, deliver, check_binding=None):
        if item is None:
            return None

        key, item_id, owner, attempt = (
            item.idempotency_key,
            item.item_id,
            self.worker,
            item.attempts,
        )

        def finish(state, **details):
            self._finish(key, state, attempt=attempt, check_binding=check_binding, **details)

        def expire_original():
            # A late completion is only evidence about this worker's own claim.
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                self._expire_claim(
                    db, key=key, item_id=item_id, owner=owner, attempt=attempt, now=time.time()
                )

        try:
            allowed = authorize(item)
        except Exception:
            if not self._live_before_send(item):
                return self.get(key)
            finish("canceled", error="authorization_unavailable")
            return self.get(key)
        if not self._live_before_send(item):
            return self.get(key)
        if allowed is not True:
            finish("canceled", error="authorization_changed")
            return self.get(key)
        try:
            receipt = deliver(item)
            if not isinstance(receipt, str) or not receipt:
                raise ValueError("Missing receipt")
        except Exception as exc:
            # Any transport exception may occur AFTER the receiver committed.
            try:
                finish("delivery_unknown", error=type(exc).__name__)
            except OutboxError:
                expire_original()
        else:
            try:
                finish("delivered", receipt=receipt)
            except OutboxError:
                # A receipt may exist even though this worker lost its lease.
                # Reconcile separately; never let the stale worker finalize it.
                expire_original()
        return self.get(key)


class LocalReceiver:
    """Persistent local sink with idempotency and queryable receipts; no network."""

    def __init__(self, path):
        if not str(path) or str(path) == ":memory:":
            raise ValueError("A persistent SQLite path is required")
        self.path = str(Path(path).absolute())
        with connection(self.path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS receipts "
                "(key TEXT PRIMARY KEY, payload TEXT NOT NULL, receipt TEXT NOT NULL)"
            )

    def deliver(self, item):
        payload = json.dumps([item.ticket_id, item.recipient, item.body], ensure_ascii=False)
        with connection(self.path, mode="rw") as db:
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
        with connection(self.path, mode="ro") as db:
            row = db.execute(
                "SELECT payload,receipt FROM receipts WHERE key=?", (item.idempotency_key,)
            ).fetchone()
            if row and row[0] != expected:
                raise OutboxError("Receiver receipt payload conflict")
            return row[1] if row else None
