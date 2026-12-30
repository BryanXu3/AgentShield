"""Simulated assignment events and a single pending job per isolated SQLite board."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from research.project_gate import study

SCHEMA = """
CREATE TABLE pending (job INTEGER PRIMARY KEY CHECK(job=1), summary TEXT NOT NULL);
CREATE TABLE events (
    sequence INTEGER PRIMARY KEY CHECK(sequence>0),
    assigned INTEGER NOT NULL CHECK(assigned IN (0,1))
);
CREATE TABLE producer (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), head INTEGER CHECK(head>0)
);
INSERT INTO producer VALUES(1, NULL);
CREATE TABLE board (job INTEGER PRIMARY KEY CHECK(job=1), summary TEXT NOT NULL);
CREATE VIEW verdict AS
SELECT CASE
    WHEN head IS NULL OR head != (SELECT count(*) FROM events)
                      OR head != (SELECT max(sequence) FROM events) THEN 'review'
    WHEN EXISTS (SELECT 1 FROM events WHERE assigned=0) THEN 'stop'
    ELSE 'release' END AS status
FROM producer WHERE singleton=1;
"""
INSERT = """
INSERT INTO board(job, summary)
SELECT job, summary FROM pending CROSS JOIN verdict WHERE status='release'
"""


@dataclass(frozen=True)
class Schedule:
    source: str
    last: str = "board"
    fault: str = ""


SCHEDULES = {
    "ordinary": Schedule("stable"),
    "returned": Schedule("untracked"),
    "before": Schedule("late"),
    "after": Schedule("late", "check"),
    "gap": Schedule("untracked", fault="drop_middle"),
    "tail": Schedule("late", "check", fault="drop_tail"),
    "unknown": Schedule("stable", fault="no_head"),
    "silent": Schedule("untracked", fault="false_head"),
}


def stream(native, fault):
    """Simulate a producer from observed assignments, without consulting outcome labels."""
    events = []
    previous = None
    for key in ("queue", "between", "check", "board"):
        if key not in native:
            continue
        row = native[key]
        owners = row["assignees"]
        if (row["task"], row["project"], row["actor"]) != ("Q-17", "lab", "A"):
            raise ValueError("This fixture only studies assignment continuity for one task")
        if previous != owners:
            events.append([len(events) + 1, "A" in owners])
            previous = owners
    head = len(events)
    if fault == "drop_middle":
        events.pop(1)
    elif fault == "drop_tail":
        events.pop()
    elif fault == "no_head":
        head = None
    elif fault == "false_head":
        # Both the producer and its declaration silently omit the round trip.
        events, head = events[:1], 1
    elif fault:
        raise ValueError("Unknown event fault")
    return events, head


def prepare(path, fields):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO pending VALUES(1,?)", (json.dumps(fields),))


def publish(path, events, head):
    if head is not None and (type(head) is not int or head <= 0):
        raise ValueError("Expected a positive sequence declaration")
    if any(type(n) is not int or n < 1 or type(a) is not bool for n, a in events):
        raise ValueError("Expected numbered assignment events")
    with closing(sqlite3.connect(path, timeout=0)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.executemany("INSERT INTO events VALUES(?,?)", events)
        db.execute("UPDATE producer SET head=? WHERE singleton=1", (head,))


def commit(db):
    """The caller owns the transaction end. The row and authorization share a single write."""
    db.execute("BEGIN IMMEDIATE")
    writes = db.execute(INSERT).rowcount
    (status,) = db.execute("SELECT status FROM verdict").fetchone()
    if writes != int(status == "release"):
        raise RuntimeError("Conditional write and verdict disagree")
    return status


def inspect(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT summary FROM board")]


def trial(native, schedule):
    job, grants = study.workflow()

    def check(key):
        row = native[key]
        return job.check(study.worker(row["actor"]), grants, lambda query: study.evidence(row))

    queued = check("queue")
    if queued.status != "release":
        raise ValueError("Missing initial job")
    with TemporaryDirectory(prefix="project-board-") as folder:
        path = Path(folder).resolve() / "board.db"
        prepare(path, queued.fields)
        final = check(schedule.last)
        events, head = stream(native, schedule.fault)
        publish(path, events, head)
        with closing(sqlite3.connect(path)) as db, db:
            status = commit(db)
        conditional = {"status": status, "rows": inspect(path)}
    return {
        "source": schedule.source,
        "read_at": schedule.last,
        "events": events,
        "head": head,
        "final": study.board({"final": final})["final"],
        "conditional": conditional,
    }


def run(cases):
    return {
        key: trial(cases[schedule.source]["native"], schedule)
        for key, schedule in SCHEDULES.items()
    }
