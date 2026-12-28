"""Silent write failures must not yield a successful delivery or retirement decision."""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from agentshield_lab.mainline.commit_guard import CommitGuard, ReceiptConflict
from agentshield_lab.mainline.durable_outbox import DurableOutbox, connection
from agentshield_lab.mainline.outbox import OutboxError
from agentshield_lab.mainline.receipt_closure import ClosureConflict, ReceiptClosure, Resolution
from agentshield_lab.mainline.sender_resolution import SenderResolution


class DeliveryTransactionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.admin = CommitGuard(root / "recipient")
        self.queue = DurableOutbox(root / "queue")
        self.sender = SenderResolution(self.queue, ReceiptClosure(self.admin.path))
        self.item = self.sender.stage(
            idempotency_key="review", ticket_id="T-1", recipient="team", body="Approved"
        )
        self.permit = self.admin.issue("tenant", "review", self.item)
        self.sender.bind("review", self.permit)

    @contextmanager
    def fault(self, path, sql):
        with connection(path) as db:
            db.execute("CREATE TRIGGER fault " + sql)
        try:
            yield
        finally:
            with connection(path) as db:
                db.execute("DROP TRIGGER fault")

    def count(self, table):
        with connection(self.admin.path) as db:
            return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def test_standalone_resolution_rechecks_new_proof_before_returning(self):
        self.assertTrue(self.admin.revoke(self.permit))
        for sql in (
            "BEFORE INSERT ON closure_proofs BEGIN SELECT RAISE(IGNORE); END",
            "AFTER INSERT ON closure_proofs BEGIN DELETE FROM closure_proofs; END",
            "AFTER INSERT ON closure_proofs BEGIN UPDATE closure_proofs SET checksum='other'; END",
        ):
            with self.subTest(sql=sql), self.fault(self.admin.path, sql):
                with self.assertRaises(ClosureConflict):
                    self.sender.ledger.resolve(self.permit, self.item)
                self.assertEqual(self.count("closure_proofs"), 0)
        first = self.sender.ledger.resolve(self.permit, self.item)
        reopened = ReceiptClosure(self.admin.path)
        self.assertEqual(reopened.resolve(self.permit, self.item), first)
        self.assertTrue(reopened.verify(self.permit, self.item, first.proof))
        self.assertEqual(self.count("closure_proofs"), 1)

    def test_existing_receipt_trigger_cannot_silently_lose_the_acceptance_witness(self):
        # The ledger already installed its trigger before this process reopened the receiver.
        reopened = CommitGuard(self.admin.path).receiver(self.permit)
        for sql in (
            "BEFORE INSERT ON closure_acceptance BEGIN SELECT RAISE(IGNORE); END",
            "AFTER INSERT ON closure_acceptance BEGIN DELETE FROM closure_acceptance; END",
            "AFTER INSERT ON closure_acceptance "
            "BEGIN UPDATE closure_acceptance SET receipt='different'; END",
            "BEFORE INSERT ON guard_receipts BEGIN SELECT RAISE(IGNORE); END",
        ):
            with self.subTest(sql=sql), self.fault(self.admin.path, sql):
                with self.assertRaises(ReceiptConflict):
                    reopened.deliver(self.item)
                for table in ("guard_inbox", "guard_receipts", "closure_acceptance"):
                    self.assertEqual(self.count(table), 0)
                self.assertEqual(
                    self.sender.ledger.resolve(self.permit, self.item), Resolution("pending")
                )
        receipt = reopened.deliver(self.item)
        self.assertEqual(reopened.deliver(self.item), receipt)
        self.assertEqual(self.count("closure_acceptance"), 1)

    def test_first_completion_checks_original_message_and_both_binding_records(self):
        statements = (
            "UPDATE deliveries SET body='different'",
            "UPDATE deliveries SET guard_operation=NULL",
            "UPDATE sender_bindings SET issuance='other'",
            "DELETE FROM sender_bindings",
        )
        for index, statement in enumerate(statements):
            # Each case needs a fresh sender because the recipient commits independently.
            with self.subTest(statement=statement), TemporaryDirectory() as folder:
                queue = DurableOutbox(Path(folder) / "queue")
                sender = SenderResolution(queue, self.sender.ledger)
                key = f"review-{index}"
                item = sender.stage(
                    idempotency_key=key, ticket_id="T-2", recipient="team", body="Approved"
                )
                permit = self.admin.issue("tenant", key, item)
                sender.bind(key, permit)
                trigger = (
                    "AFTER UPDATE OF state ON deliveries WHEN NEW.state='delivered' "
                    f"BEGIN {statement}; END"
                )
                with self.fault(queue.path, trigger):
                    result = sender.dispatch(key, authorize=lambda _: True)
                self.assertIn(result.state, {"claimed", "delivery_unknown"})
                self.assertEqual(result.body, item.body)
                self.assertIsNone(result.receipt)
                queue.recover_expired(now=10**12)
                restarted = SenderResolution(DurableOutbox(queue.path), self.sender.ledger)
                self.assertEqual(
                    restarted.reconcile(key).receipt, self.admin.receiver(permit).lookup(item)
                )
                self.assertEqual(self.admin.effect_count("tenant", key), 1)

    def test_invalid_recovery_time_cannot_expire_live_leases(self):
        for key in ("one", "two"):
            self.queue.enqueue(idempotency_key=key, ticket_id="T-3", recipient="team", body="OK")
            self.queue.claim(now=10, lease_seconds=5)
        for invalid in (
            "2026-12-28T00:00:00Z",
            True,
            False,
            float("nan"),
            float("inf"),
            -float("inf"),
            2**63,
        ):
            with self.subTest(value=invalid):
                with self.assertRaises(OutboxError):
                    self.queue.recover_expired(now=invalid)
                with self.assertRaises(OutboxError):
                    self.queue.claim(now=invalid)
                self.assertEqual(self.queue.get("one").state, "claimed")
                self.assertEqual(self.queue.get("two").state, "claimed")
        self.assertEqual(self.queue.recover_expired(now=14.5), 0)
        self.assertEqual(self.queue.recover_expired(now=15), 2)
        self.assertEqual(self.queue.recover_expired(now=16), 0)
