"""A single private T-104 approval, retained separately from both delivery stores.

The trusted host creates one fresh directory per submission. A later process
can read the original and ask for targeted recovery, never authorize a send.
The checksums detect accidental mix-ups under trusted storage.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from contextlib import contextmanager
from dataclasses import asdict, fields
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .commit_guard import GuardedReceiver, Permit, _message
from .contracts import Grant
from .durable_outbox import connection
from .outbox import OutboxError, OutboxItem
from .receipt_closure import _digest
from .sender_resolution import SenderResolution
from .ticket_delivery import KEY, DeliveryApproval, _scope
from .ticket_inspection import _token
from .ticket_recovery import ClaimRecovery, recover_ticket_claim


class ApprovalStoreError(OutboxError):
    """Fixed reason codes only. Keep storage paths and approval values private."""


def _check(ok, code="invalid_store"):
    if not ok:
        raise ApprovalStoreError(code)


def handoff_paths(parent: Path) -> tuple[Path, Path]:
    """Resolve the existing trusted parent once, never the private or delivery leaf.

    A process entering a symlinked parent as its working directory sees the
    physical path. Supply these same paths to the store and TicketDelivery.
    """
    try:
        root = parent.resolve(strict=True)
        valid = root.is_dir()
    except (OSError, RuntimeError):
        raise ApprovalStoreError("storage_unavailable") from None
    _check(valid, "invalid_location")
    return root / "private", root / "delivery"


def _identity(path, delivery, instance, scope):
    return _digest("ticket-approval-v1", str(path), str(delivery), instance, scope)


def _permissions(path):
    folder, file = path.parent.lstat(), path.lstat()
    _check(
        stat.S_ISDIR(folder.st_mode)
        and stat.S_IMODE(folder.st_mode) == 0o700
        and stat.S_ISREG(file.st_mode)
        and stat.S_IMODE(file.st_mode) == 0o600
        and folder.st_uid == file.st_uid == os.geteuid()
        and file.st_nlink == 1,
        "unsafe_permissions",
    )


@contextmanager
def _access(path, *, write=False):
    try:
        _permissions(path)
        if not write:
            for suffix in ("-journal", "-wal", "-shm"):
                extra = path.with_name(path.name + suffix)
                _check(not extra.exists() and not extra.is_symlink(), "unfinished_store")
            # Even mode=ro can create WAL sidecars. Check both SQLite format
            # versions before opening, then keep ordinary reader locks.
            with path.open("rb") as stream:
                header = stream.read(20)
            _check(header.startswith(b"SQLite format 3\x00"))
            _check(header[18:20] == b"\x01\x01", "unsupported_journal")
        with connection(path, mode="rw" if write else "ro") as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if write:
                db.execute("PRAGMA synchronous=FULL")
                db.execute("BEGIN IMMEDIATE")
            else:
                db.execute("PRAGMA query_only=ON")
                db.execute("BEGIN")
            yield db
    except (OSError, sqlite3.Error):
        raise ApprovalStoreError("storage_unavailable") from None


def _encode(approval, scope):
    _check(type(approval) is DeliveryApproval, "invalid_approval")
    permit, item = approval.permit, approval.item
    _check(
        type(permit) is Permit
        and type(item) is OutboxItem
        and permit.identity()[:3] == ("alpha", scope, 1)
        and _token(permit.issuance)
        and _token(item.item_id)
        and (item.idempotency_key, item.ticket_id, item.recipient)
        == (KEY, "T-104", "internal-case")
        and type(item.body) is str
        and item.body
        and item.state == "awaiting_permit"
        and type(item.attempts) is int
        and item.attempts == 0
        and item.receipt is None
        and item.last_error is None
        and type(item.updated_at) is datetime
        and item.updated_at.tzinfo is UTC,
        "invalid_approval",
    )
    data = asdict(approval)
    data["item"]["updated_at"] = item.updated_at.isoformat()
    return json.dumps(data, separators=(",", ":"), sort_keys=True, allow_nan=False)


def _decode(text, scope):
    try:
        data = json.loads(text)
        item = data["item"]
        _check(item.keys() == {f.name for f in fields(OutboxItem)}, "invalid_approval")
        item["updated_at"] = datetime.fromisoformat(item["updated_at"])
        approval = DeliveryApproval(Permit(**data["permit"]), OutboxItem(**item))
        _check(text == _encode(approval, scope), "invalid_approval")
        return approval
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ApprovalStoreError("invalid_approval") from None


class ApprovalStore:
    """Use create for the initial writer and reopen for all later read-only access."""

    @classmethod
    def create(cls, directory: Path, *, delivery: Path, source_grant: Grant) -> ApprovalStore:
        """Allocate an exclusive private store before constructing TicketDelivery."""
        delivery = delivery.absolute()
        directory = directory.absolute()
        _check(
            type(source_grant) is Grant
            and source_grant.tenant_id == "alpha"
            and type(source_grant.version) is int
            and source_grant.version > 0,
            "invalid_source",
        )
        _check(
            directory != delivery
            and directory not in delivery.parents
            and delivery not in directory.parents
            and not delivery.exists()
            and not delivery.is_symlink(),
            "delivery_already_exists",
        )
        path = directory / "approval.sqlite"
        try:
            directory.mkdir(mode=0o700)
            os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            raise ApprovalStoreError("store_exists") from None
        except OSError:
            raise ApprovalStoreError("storage_unavailable") from None
        instance, scope = uuid4().hex, _scope(source_grant)
        binding = _identity(path, delivery, instance, scope)
        with _access(path, write=True) as db:
            db.execute("""
                CREATE TABLE handoff (
                    slot INTEGER PRIMARY KEY CHECK(slot=1),
                    instance TEXT NOT NULL, scope TEXT NOT NULL, binding TEXT NOT NULL,
                    document TEXT, witness TEXT, CHECK((document IS NULL)=(witness IS NULL))
                )
            """)
            db.execute("INSERT INTO handoff VALUES (1,?,?,?,NULL,NULL)", (instance, scope, binding))
        store = cls.reopen(directory, delivery=delivery)
        _check(store._binding == binding)
        store._writer = True
        return store

    @classmethod
    def reopen(cls, directory: Path, *, delivery: Path) -> ApprovalStore:
        """Open existing metadata without creating or migrating anything."""
        return cls(directory, delivery=delivery)

    def __init__(self, directory: Path, *, delivery: Path):
        self._path = directory.absolute() / "approval.sqlite"
        self._delivery = delivery.absolute()
        _check(not self._delivery.is_symlink(), "wrong_store")
        self._writer = False
        with _access(self._path) as db:
            row = self._record(db)
            self._scope, self._binding = row["scope"], row["binding"]

    def _record(self, db):
        rows = db.execute(
            "SELECT slot,instance,scope,binding,document,witness FROM handoff LIMIT 2"
        ).fetchall()
        _check(len(rows) == 1 and rows[0]["slot"] == 1)
        row = rows[0]
        _check(_token(row["instance"]) and type(row["scope"]) is str)
        binding = _identity(self._path, self._delivery, row["instance"], row["scope"])
        _check(binding == row["binding"], "wrong_store")
        text = row["document"]
        _check(text is None or type(text) is str, "invalid_approval")
        token = _digest(binding, text) if text is not None else None
        _check(row["witness"] == token, "invalid_approval")
        return row

    def retain(self, approval: DeliveryApproval) -> None:
        """TicketDelivery callback. Repeated identical saves succeed without overwriting."""
        _check(self._writer, "read_only")
        text = _encode(approval, self._scope)
        approval = _decode(text, self._scope)
        with _access(self._path, write=True) as db:
            row = self._record(db)
            _check(row["binding"] == self._binding, "wrong_store")
            if row["document"] is not None:
                _check(row["document"] == text, "approval_conflict")
                return
            # Catch a host wiring this callback into a different submission.
            # These reads check the original copy. They never supply missing fields.
            sender = SenderResolution.reopen(
                self._delivery / "queue.sqlite", self._delivery / "recipient.sqlite"
            )
            staged = sender.queue.get(KEY)
            _check(
                staged is not None
                and staged.state == "awaiting_permit"
                and _message(staged) == _message(approval.item)
                and GuardedReceiver(sender.ledger.path, approval.permit).authorize(approval.item),
                "wrong_delivery",
            )
            changed = db.execute(
                "UPDATE handoff SET document=?, witness=? WHERE slot=1 AND document IS NULL",
                (text, _digest(self._binding, text)),
            ).rowcount
            saved = self._record(db)
            _check(changed == 1 and saved["binding"] == self._binding and saved["document"] == text)

    def load(self) -> DeliveryApproval:
        """Return a fresh private copy. No field comes from the queue or recipient."""
        with _access(self._path) as db:
            row = self._record(db)
            _check(row["binding"] == self._binding, "wrong_store")
            _check(row["document"] is not None, "missing_approval")
            return _decode(row["document"], self._scope)

    def recover(self) -> ClaimRecovery:
        """Use only the retained approval and the existing targeted recovery protocol."""
        _check(not self._delivery.is_symlink(), "wrong_store")
        expected = self.load()
        try:
            return recover_ticket_claim(self._delivery, expected=expected)
        except (OSError, sqlite3.Error):
            raise ApprovalStoreError("delivery_unavailable") from None
