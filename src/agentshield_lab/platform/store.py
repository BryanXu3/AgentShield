"""Tenant-scoped durable records with explicit transactions and encrypted raw evidence."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from opentelemetry.trace import get_current_span


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def private_file(path: Path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path.with_name(path.name + ".lock")):
        if path.exists():
            return path.read_bytes()
        pending = path.with_name("." + path.name + ".pending")
        try:
            descriptor = os.open(
                pending, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)
        return content


@contextmanager
def file_lock(path, *, blocking=True):
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "r+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


class Store:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        self.path = self.directory / "control.sqlite"
        self.cipher = AESGCM(
            private_file(self.directory / "evidence.key", AESGCM.generate_key(256))
        )
        with file_lock(self.directory / ".schema-init.lock"), self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS records (
                    tenant TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL,
                    payload TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                    created REAL NOT NULL,
                    PRIMARY KEY(tenant,kind,id));
                CREATE TABLE IF NOT EXISTS events (
                    tenant TEXT NOT NULL, source TEXT NOT NULL, id TEXT NOT NULL,
                    time REAL NOT NULL, actor TEXT NOT NULL, session TEXT NOT NULL,
                    category TEXT NOT NULL, payload TEXT NOT NULL, hash TEXT NOT NULL,
                    raw BLOB NOT NULL, received REAL NOT NULL,
                    PRIMARY KEY(tenant,source,id));
                CREATE INDEX IF NOT EXISTS events_actor ON events(tenant,actor,time);
                CREATE TABLE IF NOT EXISTS audit (
                    seq INTEGER PRIMARY KEY, tenant TEXT NOT NULL, time REAL NOT NULL,
                    actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL,
                    detail TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS audit_trace ON audit (
                    tenant, CASE WHEN json_valid(detail) THEN json_extract(detail,'$.trace_id') END,
                    seq DESC);
                CREATE INDEX IF NOT EXISTS audit_recent ON audit (tenant,seq DESC);
                CREATE TABLE IF NOT EXISTS read_invocations (
                    tenant TEXT NOT NULL, challenge TEXT NOT NULL, request TEXT NOT NULL,
                    grant_id TEXT NOT NULL, object_id TEXT, consumed INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(tenant,challenge), UNIQUE(tenant,object_id));
            """)

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def seal(self, tenant, source, event_id, value):
        nonce = os.urandom(12)
        aad = canonical([tenant, source, event_id]).encode()
        return nonce + self.cipher.encrypt(nonce, canonical(value).encode(), aad)

    def unseal(self, tenant, source, event_id, value):
        aad = canonical([tenant, source, event_id]).encode()
        return json.loads(self.cipher.decrypt(value[:12], value[12:], aad))

    @staticmethod
    def get(db, tenant, kind, identity):
        row = db.execute(
            "SELECT payload,revision FROM records WHERE tenant=? AND kind=? AND id=?",
            (tenant, kind, identity),
        ).fetchone()
        return {**json.loads(row["payload"]), "revision": row["revision"]} if row else None

    @staticmethod
    def put(db, tenant, kind, identity, value):
        clean = {key: val for key, val in value.items() if key != "revision"}
        db.execute(
            "INSERT INTO records VALUES(?,?,?,?,1,?) ON CONFLICT(tenant,kind,id) "
            "DO UPDATE SET payload=excluded.payload,revision=records.revision+1",
            (tenant, kind, identity, canonical(clean), time.time()),
        )

    @staticmethod
    def list(db, tenant, kind, limit=100):
        rows = db.execute(
            "SELECT payload,revision FROM records WHERE tenant=? AND kind=? "
            "ORDER BY created DESC,id LIMIT ?",
            (tenant, kind, min(max(limit, 1), 1000)),
        )
        return [{**json.loads(r["payload"]), "revision": r["revision"]} for r in rows]

    @staticmethod
    def all(db, tenant, kind):
        rows = db.execute(
            "SELECT payload,revision FROM records WHERE tenant=? AND kind=?", (tenant, kind)
        ).fetchall()
        return [{**json.loads(row["payload"]), "revision": row["revision"]} for row in rows]

    @staticmethod
    def audit(db, tenant, actor, action, target, detail=None):
        detail = dict(detail or {})
        context = get_current_span().get_span_context()
        if context.is_valid:
            detail["trace_id"] = f"{context.trace_id:032x}"
        db.execute(
            "INSERT INTO audit(tenant,time,actor,action,target,detail) VALUES(?,?,?,?,?,?)",
            (tenant, time.time(), actor, action, target, canonical(detail)),
        )

    def page(self, tenant, kind, limit=100):
        with self.connect() as db:
            return self.list(db, tenant, kind, limit)


def opaque_id(prefix):
    return prefix + "-" + base64.urlsafe_b64encode(os.urandom(15)).decode().rstrip("=")
