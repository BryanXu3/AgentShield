"""Persistent grant authority for the local reference deployment."""

import json
import uuid
from dataclasses import asdict, replace
from datetime import datetime

from .contracts import GRANT_IDENTITY_FIELDS, Grant
from .durable_outbox import connection


class PersistentGrantStore:
    def __init__(self, path):
        self.path = path
        with connection(path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS grants "
                "(id TEXT PRIMARY KEY, payload TEXT NOT NULL, revoked INTEGER NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS grant_events "
                "(sequence INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS runtime_metadata (key TEXT PRIMARY KEY, value TEXT)"
            )

    def session_id(self):
        """One random, durable session per authority directory; no grant is renewed."""
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT OR IGNORE INTO runtime_metadata VALUES('session_id',?)", (uuid.uuid4().hex,)
            )
            return db.execute(
                "SELECT value FROM runtime_metadata WHERE key='session_id'"
            ).fetchone()[0]

    @staticmethod
    def encode(grant):
        data = asdict(grant)
        data["expires_at"] = grant.expires_at.isoformat()
        return json.dumps(data)

    @staticmethod
    def decode(payload):
        data = json.loads(payload)
        data["expires_at"] = datetime.fromisoformat(data["expires_at"])
        for key in ("resources", "fields", "actions", "recipients"):
            data[key] = tuple(data[key])
        return Grant(**data)

    def issue(self, grant):
        with connection(self.path) as db:
            db.execute("INSERT INTO grants VALUES(?,?,0)", (grant.grant_id, self.encode(grant)))
            self.event(db, "issue", grant)

    def get(self, grant_id):
        with connection(self.path) as db:
            row = db.execute(
                "SELECT payload FROM grants WHERE id=? AND revoked=0", (grant_id,)
            ).fetchone()
        return self.decode(row[0]) if row else None

    def status(self, grant_id):
        with connection(self.path) as db:
            row = db.execute("SELECT revoked FROM grants WHERE id=?", (grant_id,)).fetchone()
        return "missing" if row is None else "revoked" if row[0] else "active"

    def revoke(self, grant_id):
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM grants WHERE id=?", (grant_id,)).fetchone()
            if row is None:
                raise KeyError(grant_id)
            db.execute("UPDATE grants SET revoked=1 WHERE id=?", (grant_id,))
            self.event(db, "revoke", self.decode(row[0]))

    def rotate(self, grant_id, **changes):
        if GRANT_IDENTITY_FIELDS.intersection(changes):
            raise ValueError("Grant identity fields cannot be reassigned; issue a new grant")
        with connection(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload FROM grants WHERE id=? AND revoked=0", (grant_id,)
            ).fetchone()
            if row is None:
                raise KeyError(grant_id)
            grant = self.decode(row[0])
            grant = replace(grant, version=grant.version + 1, **changes)
            db.execute("UPDATE grants SET payload=? WHERE id=?", (self.encode(grant), grant_id))
            self.event(db, "rotate", grant)
            return grant

    @staticmethod
    def event(db, action, grant):
        db.execute(
            "INSERT INTO grant_events(payload) VALUES(?)",
            (json.dumps({"action": action, "grant_id": grant.grant_id, "version": grant.version}),),
        )

    @property
    def events(self):
        with connection(self.path) as db:
            return [
                json.loads(row[0])
                for row in db.execute("SELECT payload FROM grant_events ORDER BY sequence")
            ]
