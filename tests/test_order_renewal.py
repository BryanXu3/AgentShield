"""Verify two same-body operations independently of the browser's rendering logic."""

import json
import sqlite3
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from research.order_delivery.renewal import oracle, recipient, run


class RenewalEvidenceTests(unittest.TestCase):
    def test_all_fresh_trials_match_the_fixture_and_both_exports(self):
        data = run.generate()
        counts = run.assets(data)
        self.assertEqual(
            [tuple(counts[key].values()) for key in oracle.METHODS],
            [(12, 4, 10, 12), (12, 6, 0, 0), (12, 0, 6, 6), (12, 0, 0, 0)],
        )
        runs = [
            trace for cases in data.values() for case in cases.values() for trace in case.values()
        ]
        self.assertEqual((len(runs), sum(map(len, runs))), (48, 312))
        self.assertNotIn("support-inbox", json.dumps(data))

    def test_oracle_detects_wrong_owner_types_and_missing_or_extra_trials(self):
        original = json.loads((run.HERE / "results.json").read_bytes())
        for field, value in (
            ("step", "A"),
            ("owner", "B"),
            ("result", "inserted"),
            ("inbox", ["B"]),
            ("epoch", 3.0),
        ):
            data = deepcopy(original)
            point = data["pending"]["NAB"]["active_body"][3]
            self.assertEqual((point["step"], point["owner"]), ("B", "A"))
            point[field] = value
            with self.assertRaises(ValueError):
                oracle.validate(data)
        for group in ("pending", "posted"):
            data = deepcopy(original)
            data[group]["NAB"].pop("active_operation")
            with self.assertRaises(ValueError):
                oracle.validate(data)
            data[group] = {**original[group], "extra": {}}
            with self.assertRaises(ValueError):
                oracle.validate(data)


class RecipientBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "inbox.sqlite"
        self.a, self.b = recipient.PACKETS.values()
        recipient.create(self.path, "epoch_operation")

    def test_separate_receipts_for_the_same_body_and_exact_recovery_while_stopped(self):
        first = recipient.deliver(self.path, self.a)
        self.assertEqual(first[0], "inserted")
        with self.assertRaises(ValueError):
            recipient.deliver(self.path, self.b)
        recipient.notify(self.path, 2)
        self.assertEqual(recipient.deliver(self.path, self.a), ("existing", first[1]))
        self.assertEqual(recipient.deliver(self.path, self.b), ("stopped", None))
        recipient.notify(self.path, 3)
        second = recipient.deliver(self.path, self.b)
        self.assertEqual(second[0], "inserted")
        self.assertNotEqual(first[1], second[1])
        for packet, expected in ((self.b, second), (self.a, first)):
            self.assertEqual(recipient.deliver(self.path, packet), ("existing", expected[1]))

    def test_envelope_changes_cannot_recover_an_existing_receipt(self):
        original = recipient.deliver(self.path, self.a)
        for key, value in (
            ("operation", "unapproved"),
            ("reader", "different"),
            ("epoch", True),
            ("epoch", 3),
            ("extra", "field"),
            *(("body", {**self.a["body"], field: "different"}) for field in self.a["body"]),
        ):
            with self.assertRaises(ValueError):
                recipient.deliver(self.path, {**self.a, key: value})
        self.assertEqual(recipient.deliver(self.path, self.a), ("existing", original[1]))

    def test_busy_writer_and_late_notices_never_advance_the_gate(self):
        with self.assertRaises(FileExistsError):
            recipient.create(self.path, "active_body")
        with closing(recipient.connect(self.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError) as error:
                recipient.notify(self.path, 2)
            self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
        for invalid in (3, True, 2.0):
            with self.assertRaises(ValueError):
                recipient.notify(self.path, invalid)
        recipient.notify(self.path, 2)
        recipient.notify(self.path, 3)
        with self.assertRaises(ValueError):
            recipient.notify(self.path, 2)
        self.assertEqual(recipient.deliver(self.path, self.a), ("retired", None))
        self.assertEqual(recipient.deliver(self.path, self.b)[0], "inserted")

    def test_changed_insert_rolls_back_before_returning_a_receipt(self):
        with closing(recipient.connect(self.path)) as db:
            db.executescript("""
                CREATE TRIGGER alter_insert AFTER INSERT ON inbox
                BEGIN UPDATE inbox SET body='different'; END;
            """)
            with self.assertRaises(RuntimeError):
                recipient.deliver(self.path, self.a)
            self.assertEqual(db.execute("SELECT * FROM inbox").fetchall(), [])

    def test_observer_rejects_a_receipt_outside_the_committed_inbox(self):
        _, token = recipient.deliver(self.path, self.a)
        known = {}
        with self.assertRaises(ValueError):
            run.observe(self.path, "H", "inserted", "unrelated", known)
        run.observe(self.path, "H", "inserted", token, known)
        with closing(recipient.connect(self.path)) as db, db:
            db.execute("DELETE FROM inbox")
        with self.assertRaises(ValueError):
            run.observe(self.path, "A", "existing", token, known)
