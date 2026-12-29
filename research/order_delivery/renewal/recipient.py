"""Two independently approved requests for the same order in a single synthetic inbox."""

import json
import sqlite3
from contextlib import closing
from uuid import uuid4

POLICIES = ("active_body", "active_operation", "epoch_body", "epoch_operation")
BODY = {"shop": "demo", "order": "E-17", "status": "shipped", "destination": "support-inbox"}
PACKETS = {
    op: {"operation": op, "epoch": epoch, "reader": "support-agent", "body": BODY.copy()}
    for op, epoch in (("A", 1), ("B", 3))
}
SCHEMA = """
CREATE TABLE gate (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    epoch INTEGER NOT NULL CHECK (epoch IN (1,2,3)),
    policy TEXT NOT NULL
);
CREATE TABLE approvals (
    operation TEXT PRIMARY KEY NOT NULL,
    packet TEXT NOT NULL
);
CREATE TABLE inbox (
    operation TEXT PRIMARY KEY NOT NULL REFERENCES approvals,
    body TEXT NOT NULL,
    receipt TEXT NOT NULL UNIQUE,
    committed_epoch INTEGER NOT NULL
);
"""


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def connect(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=0)


def create(path, policy):
    if policy not in POLICIES:
        raise ValueError("Unknown policy")
    path.touch(mode=0o600, exist_ok=False)
    with closing(connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO gate VALUES (1,1,?)", (policy,))
        db.execute("INSERT INTO approvals VALUES ('A',?)", (encode(PACKETS["A"]),))


def notify(path, epoch):
    """Stop first. The host registers B after stopping, before the notice or B arrives."""
    if type(epoch) is not int or epoch not in (2, 3):
        raise ValueError("Unexpected notice")
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        changed = db.execute("UPDATE gate SET epoch=? WHERE epoch=?", (epoch, epoch - 1))
        if changed.rowcount != 1 or db.execute("SELECT epoch FROM gate").fetchall() != [(epoch,)]:
            raise ValueError("Unexpected transition")
        if epoch == 2:
            db.execute("INSERT INTO approvals VALUES ('B',?)", (encode(PACKETS["B"]),))


def deliver(path, packet):
    """A successful reply always carries a receipt. An independent reader checks its owner."""
    with closing(connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        op = packet["operation"]
        approval = db.execute("SELECT packet FROM approvals WHERE operation=?", (op,)).fetchone()
        if approval != (encode(packet),):
            raise ValueError("Request differs from its approved envelope")
        ((epoch, policy),) = db.execute("SELECT epoch,policy FROM gate").fetchall()
        if policy not in POLICIES:
            raise ValueError("Unknown policy")
        prior = db.execute("SELECT receipt FROM inbox WHERE operation=?", (op,)).fetchone()
        if prior:
            return "existing", prior[0]
        if epoch == 2:
            return "stopped", None
        if policy.startswith("epoch_") and packet["epoch"] != epoch:
            return "retired", None
        body = encode(packet["body"])
        # Deliberately weak comparison: a matching payload also satisfies a new operation.
        if policy.endswith("_body"):
            match = db.execute("SELECT receipt FROM inbox WHERE body=?", (body,)).fetchone()
            if match:
                return "existing", match[0]
        receipt = str(uuid4())
        row = (op, body, receipt, epoch)
        db.execute("INSERT INTO inbox VALUES (?,?,?,?)", row)
        if db.execute("SELECT * FROM inbox WHERE operation=?", (op,)).fetchall() != [row]:
            raise RuntimeError("The insert did not retain the original binding")
        return "inserted", receipt
