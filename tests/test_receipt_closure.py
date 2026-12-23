"""A missing receipt can be pending. Only a retired, exactly bound operation can close."""

from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from agentshield_lab.mainline.commit_guard import CommitDenied, CommitGuard, ReceiptConflict
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.receipt_closure import ClosureConflict, ReceiptClosure, Resolution
from research.commit_guard.oracle import compare
from research.commit_guard.trials import GRANT, KEY, TENANT, Trial
from research.receipt_closure.contention import run_proof_crash, run_race
from research.receipt_closure.oracle import (
    crash_model,
    order_model,
    race_model,
    recovery_model,
    validate,
)
from research.receipt_closure.study import prepare, proof_count, run_order, run_recovery

SNAPSHOT = Path(__file__).resolve().parents[1] / "research/receipt_closure/results.json"


class ClosureTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.trial = prepare(Path(scratch.name))
        self.admin = CommitGuard(self.trial.sink)
        self.ledger = ReceiptClosure(self.trial.sink)
        self.permit, self.item = self.trial.permit, self.trial.item
        self.receiver = self.trial.receiver

    def resolve(self):
        return self.ledger.resolve(self.permit, self.item)

    def retire(self):
        self.assertTrue(self.admin.revoke(self.permit))
        result = self.resolve()
        self.assertEqual(result.status, "closed")
        self.assertIsNone(result.receipt)
        self.assertTrue(self.ledger.verify(self.permit, self.item, result.proof))
        return result

    def test_active_absence_and_transport_timeout_leave_delivery_possible(self):
        def timeout(_):
            raise TimeoutError("Transport lost contact")

        item = self.trial.queue.dispatch(authorize=self.receiver.authorize, deliver=timeout)
        self.assertEqual(item.state, "delivery_unknown")
        self.assertIsNone(self.receiver.lookup(item))
        before = self.trial.queue.snapshot()
        for _ in range(2):
            self.assertEqual(self.resolve(), Resolution("pending"))
        self.assertEqual(proof_count(self.trial), 0)
        receipt = self.receiver.deliver(item)
        self.assertEqual(self.resolve(), Resolution("delivered", receipt))
        self.assertEqual(self.trial.queue.snapshot(), before)

    def test_committed_receipt_survives_revocation_and_regrant(self):
        receipt = self.receiver.deliver(self.item)
        self.trial.change("R")
        self.trial.change("G")
        self.assertEqual(self.resolve(), Resolution("delivered", receipt))
        self.assertEqual(proof_count(self.trial), 0)
        self.assertEqual(self.receiver.deliver(self.item), receipt)

    def test_closure_is_durable_and_bound_only_to_original_issuance(self):
        closed = self.retire()
        self.assertEqual(closed.proof.reason, "revoked")
        with self.assertRaises(CommitDenied):
            self.receiver.deliver(self.item)
        fresh = self.admin.issue(TENANT, GRANT, self.item, previous=self.permit)
        self.ledger.enroll(fresh, self.item)
        self.assertEqual(self.ledger.resolve(fresh, self.item), Resolution("pending"))
        receipt = self.admin.receiver(fresh).deliver(self.item)
        reopened = ReceiptClosure(self.trial.sink)
        self.assertEqual(reopened.resolve(fresh, self.item), Resolution("delivered", receipt))
        self.assertEqual(reopened.resolve(self.permit, self.item), closed)
        self.assertTrue(reopened.verify(self.permit, self.item, closed.proof))
        self.assertFalse(reopened.verify(fresh, self.item, closed.proof))
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 1)

    def test_successor_already_delivered_cannot_lend_its_receipt_to_predecessor(self):
        self.trial.change("R")
        fresh = self.admin.issue(TENANT, GRANT, self.item, previous=self.permit)
        self.ledger.enroll(fresh, self.item)
        receipt = self.admin.receiver(fresh).deliver(self.item)
        result = self.resolve()
        self.assertEqual(result.status, "closed")
        self.assertEqual(result.proof.reason, "superseded")
        self.assertIsNone(result.receipt)
        self.assertTrue(self.admin.revoke(fresh))
        self.assertEqual(self.resolve(), result)
        self.assertEqual(self.admin.receiver(fresh).lookup(self.item), receipt)

    def test_late_installation_can_read_history_but_cannot_invent_enrollment(self):
        for delivered in (True, False):
            with self.subTest(delivered=delivered), TemporaryDirectory() as folder:
                t = Trial.start(Path(folder), "guard_inbox")
                receipt = t.receiver.deliver(t.item) if delivered else None
                t.change("R")
                t.change("G")
                ledger = ReceiptClosure(t.sink)
                with self.assertRaises(ClosureConflict):
                    ledger.enroll(t.permit, t.item)
                if delivered:
                    self.assertEqual(ledger.resolve(t.permit, t.item).receipt, receipt)
                else:
                    with self.assertRaises(ClosureConflict):
                        ledger.resolve(t.permit, t.item)
                self.assertEqual(proof_count(t), 0)

    def test_exact_message_and_authority_required_for_both_queries_and_verification(self):
        closed = self.retire()
        alternatives = [
            replace(self.item, idempotency_key="other-key"),
            replace(self.item, item_id="other-item"),
            replace(self.item, ticket_id="T-105"),
            replace(self.item, recipient="other-team"),
            replace(self.item, body=self.item.body + "\x00"),
        ]
        permits = [
            replace(self.permit, tenant="other-tenant"),
            replace(self.permit, grant_id="other-grant"),
            replace(self.permit, version=2),
            replace(self.permit, issuance="other-issuance"),
        ]
        pairs = [(self.permit, item) for item in alternatives] + [(p, self.item) for p in permits]
        for permit, item in pairs:
            with self.assertRaises(ClosureConflict):
                self.ledger.resolve(permit, item)
            self.assertFalse(self.ledger.verify(permit, item, closed.proof))
        self.assertEqual(proof_count(self.trial), 1)

    def test_verifying_forged_or_missing_proofs_never_writes_one(self):
        proof = self.retire().proof
        for wrong in (
            replace(proof, operation="another-operation"),
            replace(proof, reason="superseded"),
            replace(proof, proof_id="unrelated"),
            replace(proof, observed_version=True),
            None,
        ):
            self.assertFalse(self.ledger.verify(self.permit, self.item, wrong))
        with connection(self.trial.sink) as db:
            db.execute("DELETE FROM closure_proofs")
        self.assertFalse(self.ledger.verify(self.permit, self.item, proof))
        self.assertEqual(proof_count(self.trial), 0)

    def test_loss_of_positive_evidence_never_becomes_a_negative_proof(self):
        for damage in (
            "DELETE FROM guard_inbox",
            "DELETE FROM guard_receipts",
            "DELETE FROM guard_receipts; DELETE FROM guard_inbox",
            "UPDATE guard_receipts SET receipt='other'",
            "UPDATE closure_acceptance SET receipt='other'",
            "DELETE FROM closure_acceptance",
        ):
            with self.subTest(damage=damage), TemporaryDirectory() as folder:
                t = prepare(Path(folder))
                t.receiver.deliver(t.item)
                t.change("R")
                with connection(t.sink) as db:
                    db.execute("PRAGMA foreign_keys=OFF")
                    db.executescript(damage)
                with self.assertRaises(ReceiptConflict):
                    ReceiptClosure(t.sink).resolve(t.permit, t.item)
                self.assertEqual(proof_count(t), 0)

    def test_authority_regression_or_evidence_damage_requires_review(self):
        for damage in (
            "DELETE FROM guard_authority",
            "UPDATE guard_authority SET active=1",
            "UPDATE guard_authority SET issuance='different'",
            "UPDATE closure_proofs SET checksum='different'",
            "UPDATE closure_enrollment SET operation='different'",
        ):
            with self.subTest(damage=damage), TemporaryDirectory() as folder:
                t = prepare(Path(folder))
                t.change("R")
                ledger = ReceiptClosure(t.sink)
                proof = ledger.resolve(t.permit, t.item).proof
                with connection(t.sink) as db:
                    db.execute("PRAGMA foreign_keys=OFF")
                    db.execute(damage)
                self.assertFalse(ledger.verify(t.permit, t.item, proof))
                with self.assertRaises(ClosureConflict):
                    ledger.resolve(t.permit, t.item)

    def test_witness_failure_aborts_the_original_inbox_transaction(self):
        with connection(self.trial.sink) as db:
            db.executescript("""
                CREATE TRIGGER fail_witness BEFORE INSERT ON closure_acceptance
                BEGIN SELECT RAISE(ABORT, 'witness unavailable'); END;
            """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "witness unavailable"):
            self.receiver.deliver(self.item)
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 0)
        self.assertIsNone(self.receiver.lookup(self.item))
        self.assertEqual(self.resolve(), Resolution("pending"))

    def test_failed_proof_write_never_returns_a_terminal_claim(self):
        self.trial.change("R")
        with connection(self.trial.sink) as db:
            db.executescript("""
                CREATE TRIGGER fail_proof BEFORE INSERT ON closure_proofs
                BEGIN SELECT RAISE(ABORT, 'proof unavailable'); END;
            """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "proof unavailable"):
            self.resolve()
        self.assertEqual(proof_count(self.trial), 0)
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 0)

    def test_missing_or_unrelated_database_cannot_bootstrap_empty_history(self):
        missing = self.trial.folder / "missing.sqlite"
        with self.assertRaises(sqlite3.OperationalError):
            ReceiptClosure(missing)
        self.assertFalse(missing.exists())
        with self.assertRaises(ClosureConflict):
            ReceiptClosure(self.trial.queue.path)
        with connection(self.trial.queue.path) as db:
            self.assertEqual(
                db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'closure_%'").fetchall(),
                [],
            )


class EvidenceTests(unittest.TestCase):
    def test_late_delivery_negative_control_and_positive_control(self):
        for order in ("QD", "QDRG", "QRD", "RQGD", "DRGQ"):
            compare(run_order(order), order_model(order))

    def test_both_serializations_under_real_lock_contention(self):
        for winner in ("delivery", "revocation"):
            compare(run_race(winner), race_model(winner))

    @unittest.skipUnless(sys.platform in {"linux", "darwin"}, "Requires SIGKILL")
    def test_process_kills_on_both_sides_of_the_receipt_and_proof_commits(self):
        for cut, change in (("before_commit", "regrant"), ("after_commit", "revoke")):
            compare(run_recovery(cut, change), recovery_model(cut, change))
        for cut in ("before_commit", "after_commit"):
            compare(run_proof_crash(cut), crash_model(cut))

    def test_independent_oracle_rejects_false_closure_and_misreported_queue_state(self):
        def load():
            return json.loads(SNAPSHOT.read_bytes())

        validate(load())
        for mutation in (
            lambda r: r["orders"][1].update(first="closed"),
            lambda r: r["orders"].pop(),
            lambda r: r["recovery"][1].update(queue="delivered"),
            lambda r: r["recovery"][1].update(proof_rows=True),
            lambda r: r["recovery"][2]["baseline"].update(receipts=1),
            lambda r: r["summary"]["recovery"].update(queue_unknown=0),
            lambda r: r["proof_crashes"][0].update(same_proof_id=True),
            lambda r: r["contention"][1].update(after_regrant="key_conflict"),
        ):
            report = load()
            mutation(report)
            with self.assertRaises(ValueError):
                validate(report)
