"""Compare a detached permission check and a transaction-bound local inbox."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Lock
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from agentshield_lab.mainline import persistent_grants
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.persistent_grants import PersistentGrantStore
from agentshield_lab.mainline.record_selection import RecordSelection
from examples.record_read.delivery import inbox
from examples.record_read.delivery.inbox import ExpenseDelivery
from examples.record_read.quickstart import host
from examples.record_read.run import EXPECTED, REQUEST, _seed
from examples.record_read.selection.run import ExpenseSession

SNAPSHOT = Path(__file__).with_name("results.json")
CASES = (
    "split_check",
    "revoke_first",
    "commit_first",
    "rotate_first",
    "wrong_recipient",
    "read_only",
    "wrong_selection",
    "extra_field",
    "warm_hit",
    "warm_changed",
    "lost_confirmation",
    "rolled_back",
    "conflicting_retry",
    "concurrent_retry",
)

# These observers participate in the transactions they report. Rollbacks leave no events.
OBSERVERS = """
    CREATE TABLE observed (sequence INTEGER PRIMARY KEY, event TEXT NOT NULL);
    CREATE TRIGGER receipt AFTER INSERT ON inbox BEGIN
        INSERT INTO observed(event) VALUES ('inbox');
    END;
    CREATE TRIGGER authority AFTER UPDATE ON grants BEGIN
        INSERT INTO observed(event)
        VALUES (CASE NEW.revoked WHEN 1 THEN 'revoke' ELSE 'rotate' END);
    END;
    CREATE TRIGGER revised AFTER UPDATE ON expense BEGIN
        INSERT INTO observed(event) VALUES ('edit');
    END;
"""


class Fixture:
    def __init__(self, path, *, read_only=False):
        self.path = path
        _seed(path)
        self.session = ExpenseSession(path)
        self.selections = 0
        self._lock = Lock()
        reader = host("south", RecordSelection(self.session.one, self.choose))
        grant = reader.grants.get(reader.grant_id)
        self.approval = replace(
            grant,
            actions=grant.actions if read_only else (*grant.actions, "deliver_record"),
            recipients=("review-desk",),
        )
        self.admin = PersistentGrantStore(path)
        self.admin.issue(self.approval)
        self.reader = replace(reader, grants=PersistentGrantStore(path))
        with connection(path, mode="rw") as db:
            db.execute(inbox.SCHEMA)
            db.executescript(OBSERVERS)

    def choose(self, choices):
        with self._lock:
            self.selections += 1
        return choices[0]

    def command(self, delivery=ExpenseDelivery):
        return delivery(self.reader, self.approval, "review-desk", "one-review")

    def revoke(self):
        self.admin.revoke(self.reader.grant_id)

    def revise(self):
        with connection(self.path, mode="rw") as db:
            db.execute("UPDATE expense SET status='settled' WHERE tenant='south'")

    def count(self):
        with connection(self.path, mode="ro") as db:
            return db.execute("SELECT COUNT(*) FROM inbox").fetchone()[0]

    def order(self):
        with connection(self.path, mode="ro") as db:
            return [row[0] for row in db.execute("SELECT event FROM observed ORDER BY sequence")]


class SplitCheck(ExpenseDelivery):
    """Intentional negative control. Release the same write lock after the last check."""

    def _commit(self, fields):
        path = self.reader.grants.path
        with inbox.connection(path, mode="rw") as db:
            db.execute("BEGIN IMMEDIATE")
            if refusal := self._refusal(db, fields):
                return refusal
        self.reader.grants.revoke(self.reader.grant_id)
        with inbox.connection(path, mode="rw") as db:
            db.execute("BEGIN IMMEDIATE")
            return self._store(db, fields)


def before_lock(action):
    class Interleaved(ExpenseDelivery):
        def _commit(self, fields):
            action()
            return super()._commit(fields)

    return Interleaved


class CommitFirst(ExpenseDelivery):
    def _store(self, db, fields):
        # Run the real revoke on a second handle, with only its lock wait disabled.
        @contextmanager
        def no_wait(path):
            with connection(path, mode="rw") as other:
                other.execute("PRAGMA busy_timeout=0")
                yield other

        with patch.object(persistent_grants, "connection", no_wait):
            try:
                self.reader.grants.revoke(self.reader.grant_id)
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
            else:
                raise AssertionError("Revocation unexpectedly acquired the lock")
        return super()._store(db, fields)


def scenario(path, name):
    site = Fixture(path, read_only=name == "read_only")
    if name in ("warm_hit", "warm_changed", "wrong_selection", "concurrent_retry"):
        reader = site.session.peer if name == "wrong_selection" else site.reader
        if reader.read(REQUEST) != {"allowed": True, "fields": EXPECTED}:
            raise AssertionError("Warmup did not read the expected projection")
    warmup, initial = site.session.sql.selects, site.selections
    counts = {"grant": 0, "selection": 0, "current": 0, "inbox": 0}
    lock = Lock()
    lose_confirmation = name == "lost_confirmation"

    def trace(sql):
        if sql.startswith("SELECT "):
            for table, key in (("grants", "grant"), ("expense", "current"), ("inbox", "inbox")):
                if f" FROM {table} " in sql:
                    with lock:
                        counts[key] += 1

    @contextmanager
    def observe(path, *, mode):
        nonlocal lose_confirmation
        with connection(path, mode=mode) as db:
            db.set_trace_callback(trace)
            yield db
        if mode == "rw" and lose_confirmation:
            lose_confirmation = False
            raise sqlite3.OperationalError("Injected after commit")

    outcomes, rows = [], []

    def attempt(command, request=REQUEST):
        outcomes.append(command.deliver(request))
        rows.append(site.count())

    with patch.object(inbox, "connection", observe):
        command = site.command()
        if name == "split_check":
            attempt(site.command(SplitCheck))
        elif name == "revoke_first":
            attempt(site.command(before_lock(site.revoke)))
        elif name == "commit_first":
            attempt(site.command(CommitFirst))
            site.revoke()
            attempt(command)
        elif name == "rotate_first":
            attempt(site.command(before_lock(lambda: site.admin.rotate(site.reader.grant_id))))
        elif name == "wrong_recipient":
            attempt(replace(command, recipient="other-desk"))
        elif name == "wrong_selection":
            choices = RecordSelection(site.session.unpartitioned, site.choose)
            attempt(replace(command, reader=replace(site.reader, fetch=choices)))
        elif name == "extra_field":
            attempt(command, {"fields": ["status", "memo"]})
        elif name == "warm_changed":
            attempt(site.command(before_lock(site.revise)))
        elif name == "lost_confirmation":
            attempt(command)
            attempt(command)
        elif name == "rolled_back":
            with connection(path, mode="rw") as db:
                db.executescript("""
                    CREATE TRIGGER misroute AFTER INSERT ON inbox BEGIN
                        UPDATE inbox SET recipient='other-desk' WHERE operation=NEW.operation;
                    END;
                """)
            attempt(command)
            with connection(path, mode="rw") as db:
                db.execute("DROP TRIGGER misroute")
            attempt(command)
        elif name == "conflicting_retry":
            attempt(command)
            attempt(command, {"fields": ["status"]})
        elif name == "concurrent_retry":
            barrier = Barrier(2, timeout=10)
            same = site.command(before_lock(barrier.wait))
            with ThreadPoolExecutor(2) as pool:
                outcomes.extend(sorted(pool.map(same.deliver, [REQUEST, REQUEST])))
            rows.append(site.count())
        elif name in ("warm_hit", "read_only"):
            attempt(command)
        else:
            raise ValueError("Unknown case")
    counts["selection"] = site.session.sql.selects - warmup
    return {
        "outcomes": outcomes,
        "rows": rows,
        "order": site.order(),
        "warmup": warmup,
        "selections": site.selections - initial,
        "selects": counts,
    }


def generate():
    with TemporaryDirectory() as tmp:
        cases = {name: scenario(Path(tmp) / f"{name}.sqlite", name) for name in CASES}
    guarded = [case for name, case in cases.items() if name != "split_check"]

    def after_revoke(case):
        order = case["order"]
        return "revoke" in order and "inbox" in order[order.index("revoke") + 1 :]

    summary = {
        "guarded_cases": len(guarded),
        "guarded_attempts": sum(len(case["outcomes"]) for case in guarded),
        "guarded_rows": sum(case["rows"][-1] for case in guarded),
        "guarded_after_revoke": sum(map(after_revoke, guarded)),
        "split_after_revoke": int(after_revoke(cases["split_check"])),
    }
    return {"schema": 1, "summary": summary, "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--case", choices=CASES, help="inspect a single synthetic delivery")
    args = parser.parse_args()
    if args.case:
        with TemporaryDirectory() as folder:
            result = scenario(Path(folder) / "inbox.sqlite", args.case)
        print(json.dumps(result, indent=2))
        return
    report = generate()
    raw = json.dumps(report, indent=2) + "\n"
    if args.check:
        if raw.encode() != SNAPSHOT.read_bytes():
            raise SystemExit("Unexpected delivery results")
        print(json.dumps(report["summary"]))
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
