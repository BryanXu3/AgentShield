"""Order delivery tests require only the standard library and the redacted PG observations."""

import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from research.order_delivery import oracle, receiver


class EvidenceTests(unittest.TestCase):
    def test_snapshot_and_denominators(self):
        data = oracle.read_snapshot()
        counts = oracle.validate(data)
        oracle.web_assets(data)
        self.assertEqual(len(data["controls"]), 13)
        cases = data["orders"] | data["controls"]
        runs = [path for case in cases.values() for path in case.values()]
        points = [point for path in runs for point in path]
        self.assertEqual((len(runs), len(points)), (92, 580))
        self.assertEqual(sum(pt["result"] == "lost" for pt in points), 14)
        self.assertEqual(
            [tuple(counts[m].values()) for m in oracle.POLICIES],
            [
                (10, 4, 3, 3, None, 0, 9, 3),
                (10, 2, 1, 1, 0, 0, 9, 3),
                (10, 2, 1, 1, 0, 0, 9, 3),
                (10, 2, 1, 0, 0, 10, 4, 1),
            ],
        )

    def test_every_checkpoint_and_type(self):
        data = oracle.read_snapshot()
        for key, runs in (data["orders"] | data["controls"]).items():
            for steps in runs.values():
                for point in steps:
                    for field, value in point.items():
                        point[field] = bool(value) if type(value) is int else None
                        with self.assertRaises(ValueError):
                            oracle.check_case(key, runs)
                        point[field] = value
        oracle.validate(data)
        data["controls"]["extra"] = data["controls"].pop("duplicate")
        with self.assertRaises(ValueError):
            oracle.validate(data)


class RecipientTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "recipient.sqlite"
        self.packet = {
            "operation": str(uuid4()),
            "shop": "synthetic",
            "reader": "ga_reader",
            "region": "east",
            "order": 1,
            "state": "open",
            "revision": 1,
            "epoch": 1,
            "destination": "support-inbox",
        }
        self.events = {
            n: {
                "operation": self.packet["operation"],
                "event": str(uuid4()),
                "epoch": n,
                "active": n != 2,
            }
            for n in (1, 2, 3)
        }

    def enroll(self, policy="barrier"):
        setup = {
            "policy": policy,
            "binding": receiver.binding(self.packet),
            "initial": self.events[1],
        }
        self.assertEqual(receiver.receive(self.path, "enroll", setup), {"result": "enrolled"})

    def deliver(self):
        return receiver.receive(self.path, "deliver", self.packet)

    def notice(self, epoch):
        return receiver.receive(self.path, "change", self.events[epoch])

    def test_receipt_is_recovered_after_retirement_only_for_the_original(self):
        self.enroll()
        original = self.deliver()
        self.assertEqual(original["result"], "inserted")
        self.notice(2)
        self.notice(3)
        for name, value in self.packet.items():
            wrong = True if type(value) is int else "other"
            with self.assertRaises(ValueError):
                receiver.receive(self.path, "deliver", {**self.packet, name: wrong})
        with self.assertRaises(FileExistsError):
            self.enroll()
        self.assertEqual(self.deliver(), {"result": "existing", "receipt": original["receipt"]})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM inbox").fetchone(), (1,))

    def test_reordered_and_duplicate_notifications(self):
        self.enroll("monotone")
        self.assertEqual(self.notice(2), {"result": "applied", "ack": self.events[2]})
        self.assertEqual(self.notice(2), {"result": "duplicate", "ack": self.events[2]})
        self.notice(3)
        for generation in (2, 1):
            self.assertEqual(self.notice(generation), {"result": "stale"})
        self.assertEqual(self.deliver(), {"result": "refused"})

    def test_delayed_grant_reopens_the_arrival_control(self):
        self.enroll("arrival")
        self.notice(2)
        self.assertEqual(self.deliver(), {"result": "refused"})
        self.notice(1)
        self.assertEqual(self.deliver()["result"], "inserted")

    def test_foreign_and_conflicting_events_cannot_advance_the_gate(self):
        self.enroll()
        for patch in (
            {"operation": str(uuid4())},
            {"active": 0},
            {"epoch": True},
            {"epoch": 3},
            {"extra": 1},
            {"epoch": 1, "active": True},
        ):
            with self.assertRaises(ValueError):
                receiver.receive(self.path, "change", {**self.events[2], **patch})
        self.assertEqual(self.deliver()["result"], "inserted")

    def test_the_recheck_baseline_has_no_fence_channel(self):
        self.enroll("recheck")
        with self.assertRaises(ValueError):
            self.notice(2)

    def test_busy_is_neither_a_receipt_nor_a_refusal(self):
        self.enroll()
        with closing(sqlite3.connect(self.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            for action, payload in (("change", self.events[2]), ("deliver", self.packet)):
                with self.assertRaises(sqlite3.OperationalError) as error:
                    receiver.receive(self.path, action, payload)
                self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
        self.assertEqual(self.deliver()["result"], "inserted")

    def test_no_reply_for_a_silently_changed_write(self):
        self.enroll()
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TRIGGER drop_gate AFTER UPDATE ON gate BEGIN DELETE FROM gate; END;
                CREATE TRIGGER drop_inbox AFTER INSERT ON inbox BEGIN DELETE FROM inbox; END;
            """)
            with self.assertRaises(RuntimeError):
                self.notice(2)
            with self.assertRaises(RuntimeError):
                self.deliver()
            self.assertEqual(db.execute("SELECT epoch FROM gate").fetchall(), [(1,)])
            self.assertEqual(db.execute("SELECT * FROM inbox").fetchall(), [])

    def interrupted(self, action, payload, cut):
        worker = subprocess.run(
            [sys.executable, "-ISB", receiver.__file__],
            cwd=self.path.parent,
            input=receiver.encode({"action": action, "payload": payload, "cut": cut}),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(worker.returncode, 71 if cut == "before" else 72)
        self.assertEqual(worker.stdout, "")

    def test_lost_receipt_before_and_after_commit(self):
        self.enroll()
        self.interrupted("deliver", self.packet, "before")
        self.assertEqual(receiver.receive(self.path, "inspect", self.packet), {"result": "empty"})
        self.interrupted("deliver", self.packet, "after")
        status = receiver.receive(self.path, "inspect", self.packet)
        self.assertEqual(status["result"], "existing")
        self.assertEqual(self.deliver(), status)

    def test_lost_fence_ack_before_and_after_commit(self):
        self.enroll()
        self.interrupted("change", self.events[2], "before")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT epoch FROM gate").fetchall(), [(1,)])
        self.interrupted("change", self.events[2], "after")
        self.assertEqual(self.deliver(), {"result": "refused"})
        self.assertEqual(self.notice(2), {"result": "duplicate", "ack": self.events[2]})
