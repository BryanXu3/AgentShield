"""Withdrawal is a separate administrator action, scoped to one original issuance."""

from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from agentshield_lab.mainline.commit_guard import CommitDenied, CommitGuard, ReceiptConflict
from agentshield_lab.mainline.conditional_stop import StopResult, stop_if_pending
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.outbox import OutboxItem
from agentshield_lab.mainline.receipt_closure import ClosureConflict, ReceiptClosure, Resolution
from research.commit_guard.oracle import compare
from research.conditional_stop.faults import run_crash, run_race
from research.conditional_stop.oracle import (
    CONTROLS,
    control_model,
    crash_model,
    order_model,
    pending_model,
    race_model,
    regrant_model,
    validate,
)
from research.conditional_stop.run import SNAPSHOT, read_snapshot
from research.conditional_stop.study import run_control, run_order, run_pending, run_regrant


class StopTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "recipient.sqlite"
        self.admin = CommitGuard(self.path)
        self.ledger = ReceiptClosure(self.path)
        self.item = OutboxItem("case:1", "T-13", "internal", "Review matching résumé.")
        self.permit = self.admin.issue("team", "single", self.item)
        self.receiver = self.admin.receiver(self.permit)
        self.ledger.enroll(self.permit, self.item)

    def stop(self):
        return stop_if_pending(self.ledger, expected_permit=self.permit, expected_item=self.item)

    def query(self, sql):
        with connection(self.path) as db:
            return [tuple(row) for row in db.execute(sql)]

    def test_observation_never_revokes_and_a_repeat_stop_recovers_the_same_proof(self):
        for _ in range(3):
            self.assertEqual(self.ledger.resolve(self.permit, self.item), Resolution("pending"))
        self.assertTrue(self.receiver.authorize(self.item))
        first = self.stop()
        self.assertTrue(first.changed)
        self.assertIsNone(first.resolution.receipt)
        self.assertEqual(first.resolution.proof.reason, "revoked")
        self.assertFalse(self.receiver.authorize(self.item))
        with self.assertRaises(CommitDenied):
            self.receiver.deliver(self.item)
        self.ledger = ReceiptClosure(self.path)
        self.assertEqual(self.stop(), StopResult(False, first.resolution))
        self.assertTrue(self.ledger.verify(self.permit, self.item, first.resolution.proof))
        self.assertEqual(self.query("SELECT COUNT(*) FROM closure_proofs"), [(1,)])

    def test_every_permit_and_message_field_must_match_before_revocation(self):
        for field in ("tenant", "grant_id", "version", "issuance"):
            value = 2 if field == "version" else "different"
            other = replace(self.permit, **{field: value})
            with self.subTest(field=field), self.assertRaises(ClosureConflict):
                stop_if_pending(self.ledger, expected_permit=other, expected_item=self.item)
        for field in ("idempotency_key", "item_id", "ticket_id", "recipient", "body"):
            other = replace(self.item, **{field: getattr(self.item, field) + "\x00"})
            with self.subTest(field=field), self.assertRaises(ClosureConflict):
                stop_if_pending(self.ledger, expected_permit=self.permit, expected_item=other)
        with self.assertRaises(ClosureConflict):
            stop_if_pending(self.ledger, expected_permit=None, expected_item=self.item)
        with self.assertRaises(ClosureConflict):
            stop_if_pending(self.ledger, expected_permit=self.permit, expected_item=None)
        with self.assertRaises(ValueError):
            stop_if_pending(
                self.ledger, expected_permit=self.permit, expected_item=replace(self.item, body="")
            )
        self.assertTrue(self.receiver.authorize(self.item))
        self.assertEqual(self.query("SELECT * FROM closure_proofs"), [])

    def test_stopping_one_permit_cannot_withdraw_an_independent_grant_for_the_same_text(self):
        other = self.admin.issue("team", "independent", self.item)
        self.ledger.enroll(other, self.item)
        result = self.stop()
        self.assertTrue(result.changed)
        self.assertTrue(self.admin.receiver(other).authorize(self.item))
        receipt = self.admin.receiver(other).deliver(self.item)
        self.assertEqual(self.stop().resolution, result.resolution)
        self.assertEqual(self.ledger.resolve(other, self.item).receipt, receipt)
        self.assertFalse(self.ledger.verify(other, self.item, result.resolution.proof))

    def test_delivery_wins_without_even_attempting_an_authority_or_proof_write(self):
        receipt = self.receiver.deliver(self.item)
        with connection(self.path) as db:
            db.executescript("""
                CREATE TRIGGER no_change BEFORE UPDATE ON guard_authority
                BEGIN SELECT RAISE(ABORT, 'unexpected revoke'); END;
                CREATE TRIGGER no_proof BEFORE INSERT ON closure_proofs
                BEGIN SELECT RAISE(ABORT, 'unexpected proof'); END;
            """)
        self.assertEqual(self.stop(), StopResult(False, Resolution("delivered", receipt)))
        self.assertTrue(self.receiver.authorize(self.item))
        self.assertEqual(self.receiver.deliver(self.item), receipt)
        self.assertEqual(self.admin.effect_count("team", self.item.idempotency_key), 1)

    def test_missing_registration_is_an_error_even_if_a_historical_receipt_exists(self):
        receipt = self.receiver.deliver(self.item)
        with connection(self.path) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("DELETE FROM closure_enrollment")
        self.assertEqual(self.ledger.resolve(self.permit, self.item).receipt, receipt)
        with self.assertRaises(ClosureConflict):
            self.stop()
        self.assertTrue(self.receiver.authorize(self.item))

    def test_active_original_and_another_owners_receipt_require_review(self):
        other = self.admin.issue("team", "different", self.item)
        receipt = self.admin.receiver(other).deliver(self.item)
        with self.assertRaises(ClosureConflict):
            self.stop()
        self.assertTrue(self.receiver.authorize(self.item))
        self.assertEqual(self.admin.receiver(other).lookup(self.item), receipt)
        self.assertEqual(self.query("SELECT * FROM closure_proofs"), [])

    def test_a_retired_issuance_cannot_touch_its_replacement(self):
        self.assertTrue(self.admin.revoke(self.permit))
        changed = replace(self.item, body="Another review", item_id="two", idempotency_key="case:2")
        fresh = self.admin.issue("team", "single", changed, previous=self.permit)
        with connection(self.path) as db:
            db.executescript("""
                CREATE TRIGGER no_update BEFORE UPDATE ON guard_authority
                BEGIN SELECT RAISE(ABORT, 'unexpected authority edit'); END;
            """)
        stale = self.stop()
        self.assertEqual((stale.changed, stale.resolution.proof.reason), (False, "superseded"))
        self.assertTrue(self.admin.receiver(fresh).authorize(changed))
        self.assertTrue(self.ledger.verify(self.permit, self.item, stale.resolution.proof))

    def test_a_surviving_witness_blocks_revocation_after_loss_of_both_positive_rows(self):
        self.receiver.deliver(self.item)
        with connection(self.path) as db:
            db.executescript("DELETE FROM guard_receipts; DELETE FROM guard_inbox;")
        with self.assertRaises(ReceiptConflict):
            self.stop()
        self.assertTrue(self.receiver.authorize(self.item))
        self.assertEqual(self.query("SELECT * FROM closure_proofs"), [])

    def test_a_contradictory_proof_and_active_grant_cannot_be_silently_repaired(self):
        first = self.stop()
        with connection(self.path) as db:
            db.execute("UPDATE guard_authority SET active=1")
        with self.assertRaises(ClosureConflict):
            self.stop()
        self.assertTrue(self.receiver.authorize(self.item))
        self.assertEqual(
            self.query("SELECT proof_id FROM closure_proofs"), [(first.resolution.proof.proof_id,)]
        )

    def test_suppressed_or_corrupted_writes_roll_back_the_whole_transaction(self):
        failures = (
            "BEFORE UPDATE ON guard_authority BEGIN SELECT RAISE(IGNORE); END",
            "AFTER INSERT ON closure_proofs BEGIN DELETE FROM closure_proofs; END",
            "AFTER INSERT ON closure_proofs BEGIN UPDATE guard_authority SET active=1; END",
            "AFTER INSERT ON closure_proofs BEGIN UPDATE closure_proofs SET checksum='other'; END",
        )
        for sql in failures:
            with self.subTest(trigger=sql):
                with connection(self.path) as db:
                    db.execute(f"CREATE TRIGGER fault {sql}")
                with self.assertRaises(ClosureConflict):
                    self.stop()
                self.assertTrue(self.receiver.authorize(self.item))
                self.assertEqual(self.query("SELECT * FROM closure_proofs"), [])
                with connection(self.path) as db:
                    db.execute("DROP TRIGGER fault")

    def test_missing_recipient_is_not_recreated(self):
        self.path.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            self.stop()
        self.assertFalse(self.path.exists())


class EvidenceTests(unittest.TestCase):
    def test_compare_real_orders_overlapping_writers_and_successors(self):
        for order in ("SD", "DS"):
            compare(run_order(order), order_model(order))
        for first in ("stop", "delivery"):
            compare(run_race(first), race_model(first))
        for history in ("stopped", "retired", "delivered"):
            compare(run_regrant(history), regrant_model(history))

    def test_failure_controls_leave_both_databases_intact(self):
        for case in CONTROLS:
            compare(run_control(case), control_model(case))

    @unittest.skipUnless(sys.platform in {"linux", "darwin"}, "Needs SIGKILL")
    def test_reopen_after_killing_senders_and_administrators(self):
        for cut in ("after_effect", "before_commit"):
            compare(run_pending(cut), pending_model(cut))
        for cut in ("after_revoke", "after_proof", "after_commit"):
            compare(run_crash(cut), crash_model(cut))

    def test_independent_model_rejects_missing_or_inconsistent_results(self):
        read_snapshot(SNAPSHOT)
        for mutate in (
            lambda data: data["summary"].update(pending_stopped=0),
            lambda data: data["pending"].pop(),
            lambda data: data["orders"][1]["conditional"].update(changed=True),
            lambda data: data["races"][0].update(admin_changes=True),
            lambda data: data["crashes"][0].update(active_after_kill=False),
            lambda data: data["crashes"][2].update(same_proof=False),
            lambda data: data["regrants"][1].update(successor_active=False),
            lambda data: data["controls"][0].update(unchanged=False),
        ):
            data = json.loads(SNAPSHOT.read_bytes())
            mutate(data)
            with self.assertRaises(ValueError):
                validate(data)
