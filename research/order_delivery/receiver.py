"""Single-subscription local receiver. Run one trusted request in each fresh interpreter."""

import hashlib
import json
import os
import sqlite3
import sys
import uuid
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE gate (
    operation TEXT PRIMARY KEY NOT NULL,
    binding TEXT NOT NULL,
    policy TEXT NOT NULL CHECK (policy IN ('recheck','arrival','monotone','barrier')),
    epoch INTEGER NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0,1)),
    event TEXT NOT NULL
);
CREATE TABLE inbox (
    operation TEXT PRIMARY KEY NOT NULL REFERENCES gate,
    document TEXT NOT NULL,
    receipt TEXT NOT NULL UNIQUE
);
"""


def encode(packet):
    return json.dumps(packet, sort_keys=True, separators=(",", ":"), allow_nan=False)


def binding(packet):
    return hashlib.sha256(encode(packet).encode()).hexdigest()


def check_event(event):
    if (
        set(event) != {"operation", "event", "epoch", "active"}
        or type(event["epoch"]) is not int
        or event["epoch"] not in (1, 2, 3)
        or event["active"] is not (event["epoch"] != 2)
        or any(str(uuid.UUID(event[k])) != event[k] for k in ("operation", "event"))
    ):
        raise ValueError("Unexpected subscription event")


def change(db, event, current, policy):
    check_event(event)
    epoch, prior = current
    if policy == "recheck":
        raise ValueError("Sender-only policy has no notification path")
    if event["epoch"] == epoch:
        if event["event"] != prior:
            raise ValueError("Conflicting event at the same epoch")
        return {"result": "duplicate", "ack": event}
    if event["epoch"] < epoch and policy != "arrival":
        return {"result": "stale"}
    # The arrival control deliberately replaces the cursor even on a backward step.
    cursor = db.execute(
        "UPDATE gate SET epoch=:epoch, active=:active, event=:event WHERE operation=:operation",
        event,
    )
    rows = db.execute("SELECT operation,epoch,active,event FROM gate").fetchall()
    expected = (event["operation"], event["epoch"], int(event["active"]), event["event"])
    if cursor.rowcount != 1 or rows != [expected]:
        raise RuntimeError("Lost subscription")
    return {"result": "applied", "ack": event}


def transact(db, action, payload):
    key = payload["operation"]
    ((digest, policy, epoch, active, prior),) = db.execute(
        "SELECT binding,policy,epoch,active,event FROM gate WHERE operation=?", (key,)
    ).fetchall()
    if epoch not in (1, 2, 3) or active != int(epoch != 2):
        raise ValueError("Inconsistent subscription")
    if action == "change":
        return change(db, payload, (epoch, prior), policy)
    if action not in ("deliver", "inspect") or binding(payload) != digest:
        raise ValueError("Unexpected operation")
    row = db.execute("SELECT document,receipt FROM inbox WHERE operation=?", (key,)).fetchone()
    if row is not None:
        if row[0] != encode(payload):
            raise ValueError("Receipt binding mismatch")
        return {"result": "existing", "receipt": row[1]}
    if action == "inspect":
        return {"result": "empty"}
    if not active or epoch != payload["epoch"]:
        return {"result": "refused"}
    receipt = str(uuid.uuid4())
    expected = (key, encode(payload), receipt)
    cursor = db.execute("INSERT INTO inbox VALUES (?,?,?)", expected)
    rows = db.execute("SELECT operation,document,receipt FROM inbox").fetchall()
    if cursor.rowcount != 1 or rows != [expected]:
        raise RuntimeError("Missing write")
    return {"result": "inserted", "receipt": receipt}


def receive(path, action, payload, cut=None):
    """The reply leaves the worker only after SQLite commits. Cuts simulate process loss."""
    if cut not in (None, "before", "after"):
        raise ValueError("Unknown interruption")
    if action == "enroll":
        event = payload["initial"]
        check_event(event)
        if event["epoch"] != 1:
            raise ValueError("Original grant required")
        path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=0)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        if action == "enroll":
            db.executescript(SCHEMA)
            with db:
                db.execute(
                    "INSERT INTO gate VALUES (?,?,?,1,1,?)",
                    (event["operation"], payload["binding"], payload["policy"], event["event"]),
                )
            return {"result": "enrolled"}
        with db:
            db.execute("BEGIN IMMEDIATE")
            reply = transact(db, action, payload)
            if cut == "before":
                os._exit(71)
        if cut == "after":
            os._exit(72)
        return reply


if __name__ == "__main__":
    print(encode(receive(Path("recipient.sqlite"), **json.load(sys.stdin))))
