"""The local sender may record evidence for its own original attempt only."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from agentshield_lab.mainline.commit_guard import CommitGuard, GuardedReceiver, ReceiptConflict
from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver, connection
from agentshield_lab.mainline.outbox import OutboxError
from agentshield_lab.mainline.receipt_closure import ClosureConflict, ReceiptClosure, Resolution
from agentshield_lab.mainline.sender_resolution import SenderResolution
from research.commit_guard.oracle import compare
from research.sender_resolution.oracle import (
    CONTROLS,
    RACES,
    control_model,
    crash_model,
    race_model,
    recovery_model,
    validate,
)
from research.sender_resolution.run import SNAPSHOT, read_snapshot
from research.sender_resolution.study import run_control, run_crash, run_race, run_recovery

KEY = "case:review:1"
FIELDS = dict(idempotency_key=KEY, ticket_id="T-27", recipient="review", body="Review café.")


def approved(item):
    return all(getattr(item, field) == value for field, value in FIELDS.items())


class SenderTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        self.queue = DurableOutbox(self.folder / "queue")
        self.admin = CommitGuard(self.folder / "receiver")
        self.sender = self.restart()
        self.item = self.sender.stage(**FIELDS)
        self.permit = self.admin.issue("tenant", "review", self.item)
        self.receiver = self.admin.receiver(self.permit)

    def restart(self):
        return SenderResolution(DurableOutbox(self.queue.path), ReceiptClosure(self.admin.path))

    def uncertain(self, *, committed=False):
        self.sender.bind(KEY, self.permit)
        deliver = GuardedReceiver.deliver

        def interrupt(receiver, item):
            if committed:
                deliver(receiver, item)
            raise TimeoutError

        with patch.object(GuardedReceiver, "deliver", interrupt):
            item = self.restart().dispatch(KEY, authorize=approved)
        self.assertEqual((item.state, item.last_error), ("delivery_unknown", "TimeoutError"))
        self.assertIsNone(item.receipt)

    def test_staged_and_bound_items_are_invisible_to_both_ordinary_claim_paths(self):
        transport = Mock(return_value="unverified")
        for expected in ("awaiting_permit", "guarded_queued"):
            self.assertEqual(self.queue.get(KEY).state, expected)
            self.assertIsNone(self.queue.claim())
            self.assertIsNone(self.queue.claim(idempotency_key=KEY))
            self.assertIsNone(self.queue.dispatch(authorize=approved, deliver=transport))
            if expected == "awaiting_permit":
                with self.assertRaises(ClosureConflict):
                    self.sender.dispatch(KEY, authorize=approved)
                self.sender.bind(KEY, self.permit)
        transport.assert_not_called()
        original = self.restart().dispatch(KEY, authorize=approved)
        self.assertEqual(original.receipt, self.receiver.lookup(self.item))
        self.assertEqual((original.state, original.attempts), ("delivered", 1))
        self.assertIsNone(self.sender.dispatch(KEY, authorize=approved))
        self.assertEqual(self.restart().reconcile(KEY).receipt, original.receipt)
        self.assertEqual(self.admin.effect_count("tenant", KEY), 1)

    def test_ordinary_key_still_works_and_cannot_acquire_a_retroactive_binding(self):
        ordinary = dict(FIELDS, idempotency_key="ordinary")
        self.queue.enqueue(**ordinary)
        with self.assertRaises(OutboxError):
            self.sender.stage(**ordinary)
        sink = LocalReceiver(self.folder / "ordinary")

        def lose(item):
            sink.deliver(item)
            raise TimeoutError

        old = self.queue.dispatch(authorize=lambda _: True, deliver=lose)
        self.assertEqual(old.idempotency_key, "ordinary")
        with self.assertRaises(ClosureConflict):
            self.sender.bind("ordinary", self.permit)
        with self.assertRaises(ClosureConflict):
            self.sender.reconcile("ordinary")
        self.assertEqual(
            self.queue.reconcile("ordinary", lookup_receipt=sink.lookup).state, "delivered"
        )

    def test_enrollment_survives_a_failed_release_without_exposing_a_sendable_item(self):
        with connection(self.queue.path) as db:
            db.executescript("""
                CREATE TRIGGER fail AFTER INSERT ON sender_bindings
                BEGIN SELECT RAISE(ABORT, 'release failed'); END;
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.sender.bind(KEY, self.permit)
        self.assertEqual(self.queue.get(KEY).state, "awaiting_permit")
        self.assertIsNone(self.queue.claim())
        self.assertEqual(self.sender.ledger.resolve(self.permit, self.item), Resolution("pending"))
        with connection(self.queue.path) as db:
            db.execute("DROP TRIGGER fail")
        self.restart().bind(KEY, self.permit)
        self.assertEqual(self.sender.dispatch(KEY, authorize=approved).state, "delivered")

    def test_wrong_original_approval_and_post_bind_substitution_are_rejected(self):
        other = self.admin.issue("tenant", "other", replace(self.item, body="different"))
        with self.assertRaises(ClosureConflict):
            self.sender.bind(KEY, other)
        self.sender.bind(KEY, self.permit)
        self.assertTrue(self.admin.revoke(self.permit))
        fresh = self.admin.issue("tenant", "review", self.item, previous=self.permit)
        with self.assertRaises(ClosureConflict):
            self.sender.bind(KEY, fresh)
        result = self.restart().dispatch(KEY, authorize=approved)
        self.assertEqual(result.state, "canceled")
        self.assertEqual(self.admin.effect_count("tenant", KEY), 0)
        with self.assertRaises(OutboxError):
            self.sender.reconcile(KEY)

    def test_authorizer_cannot_change_the_payload_or_skip_a_failed_check(self):
        def mutate(copy):
            copy.body = "different"
            return True

        self.sender.bind(KEY, self.permit)
        item = self.sender.dispatch(KEY, authorize=mutate)
        self.assertEqual(item.receipt, self.receiver.lookup(self.item))
        self.assertEqual(item.body, self.item.body)
        second = self.sender.stage(**dict(FIELDS, idempotency_key="second"))
        permit = self.admin.issue("tenant", "second", second)
        self.sender.bind("second", permit)
        refused = self.sender.dispatch("second", authorize=lambda _: 1)
        self.assertEqual(refused.state, "canceled")
        self.assertIsNone(self.admin.receiver(permit).lookup(second))

    def test_empty_lookup_stays_pending_until_a_delayed_original_reaches_the_receiver(self):
        self.uncertain()
        before = self.queue.snapshot()
        with patch.object(GuardedReceiver, "deliver", side_effect=AssertionError) as transport:
            for _ in range(2):
                self.assertEqual(self.restart().reconcile(KEY).state, "delivery_unknown")
                self.assertIsNone(self.sender.dispatch(KEY, authorize=approved))
                with self.assertRaises(OutboxError):
                    self.sender.proof(KEY)
            transport.assert_not_called()
        self.assertEqual(before, self.queue.snapshot())
        receipt = self.receiver.deliver(self.item)
        self.assertTrue(self.admin.revoke(self.permit))
        self.admin.issue("tenant", "review", self.item, previous=self.permit)
        final = self.restart().reconcile(KEY)
        self.assertEqual((final.state, final.receipt, final.attempts), ("delivered", receipt, 1))
        self.assertIsNone(final.last_error)

    def test_full_successor_receipt_cannot_be_claimed_through_the_ordinary_api(self):
        self.uncertain()
        self.assertTrue(self.admin.revoke(self.permit))
        fresh = self.admin.issue("tenant", "review", self.item, previous=self.permit)
        self.sender.ledger.enroll(fresh, self.item)
        receipt = self.admin.receiver(fresh).deliver(self.item)
        lookup = Mock(return_value=receipt)
        with self.assertRaises(OutboxError):
            self.queue.reconcile(KEY, lookup_receipt=lookup)
        lookup.assert_not_called()
        old = self.restart().reconcile(KEY)
        self.assertEqual((old.state, old.receipt), ("not_delivered", None))
        proof = self.sender.proof(KEY)
        self.assertEqual(proof.reason, "superseded")
        self.assertFalse(self.sender.ledger.verify(fresh, self.item, proof))
        self.assertEqual(self.restart().proof(KEY), proof)
        self.assertEqual(self.admin.receiver(fresh).lookup(self.item), receipt)

    def test_stale_worker_cannot_overwrite_a_terminal_resolution(self):
        self.sender.bind(KEY, self.permit)
        started, resume = Event(), Event()
        original = GuardedReceiver.deliver

        def delay(receiver, item):
            started.set()
            if not resume.wait(10):
                raise TimeoutError
            return original(receiver, item)

        with patch.object(GuardedReceiver, "deliver", delay), ThreadPoolExecutor(1) as pool:
            worker = pool.submit(self.sender.dispatch, KEY, authorize=approved)
            try:
                self.assertTrue(started.wait(10))
                self.assertIsNone(self.restart().dispatch(KEY, authorize=approved))
                with self.assertRaises(OutboxError):
                    self.restart().reconcile(KEY)
                self.assertEqual(self.queue.recover_expired(now=10**12), 1)
                self.assertTrue(self.admin.revoke(self.permit))
                self.assertEqual(self.restart().reconcile(KEY).state, "not_delivered")
            finally:
                resume.set()
            self.assertEqual(worker.result(timeout=10).state, "not_delivered")
        self.assertEqual(self.admin.effect_count("tenant", KEY), 0)
        self.assertEqual(self.sender.proof(KEY).reason, "revoked")

    def test_failed_local_write_rolls_back_both_fields_and_reuses_recipient_proof(self):
        self.uncertain()
        self.assertTrue(self.admin.revoke(self.permit))
        with connection(self.queue.path) as db:
            db.executescript("""
                CREATE TRIGGER fail BEFORE UPDATE OF state ON deliveries
                BEGIN SELECT RAISE(ABORT, 'state unavailable'); END;
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.sender.reconcile(KEY)
        self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")
        with connection(self.queue.path) as db:
            self.assertIsNone(db.execute("SELECT proof_id FROM sender_bindings").fetchone()[0])
            db.execute("DROP TRIGGER fail")
        with connection(self.admin.path) as db:
            proof_id = db.execute("SELECT proof_id FROM closure_proofs").fetchone()[0]
        self.assertEqual(self.restart().reconcile(KEY).state, "not_delivered")
        self.assertEqual(self.sender.proof(KEY).proof_id, proof_id)
        with connection(self.admin.path) as db:
            db.execute("DELETE FROM closure_proofs")
        with self.assertRaises(ClosureConflict):
            self.restart().reconcile(KEY)
        with connection(self.admin.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM closure_proofs").fetchone()[0], 0)

    def test_ignored_binding_or_release_never_leaves_a_half_staged_sender(self):
        for operation in ("INSERT ON sender_bindings", "UPDATE OF state ON deliveries"):
            with self.subTest(operation=operation):
                with connection(self.queue.path) as db:
                    db.execute(
                        f"CREATE TRIGGER skip BEFORE {operation} BEGIN SELECT RAISE(IGNORE); END"
                    )
                with self.assertRaises(ClosureConflict):
                    self.sender.bind(KEY, self.permit)
                self.assertEqual(self.queue.get(KEY).state, "awaiting_permit")
                with connection(self.queue.path) as db:
                    self.assertIsNone(db.execute("SELECT key FROM sender_bindings").fetchone())
                    db.execute("DROP TRIGGER skip")
        self.sender.bind(KEY, self.permit)
        self.assertEqual(self.queue.get(KEY).state, "guarded_queued")

    def test_silently_dropped_or_changed_evidence_cannot_finalize_a_negative_result(self):
        self.uncertain()
        self.assertTrue(self.admin.revoke(self.permit))
        for sql in (
            "BEFORE UPDATE OF proof_id ON sender_bindings BEGIN SELECT RAISE(IGNORE); END",
            "AFTER UPDATE OF proof_id ON sender_bindings "
            "BEGIN UPDATE sender_bindings SET reason='other'; END",
            "BEFORE UPDATE OF state ON deliveries BEGIN SELECT RAISE(IGNORE); END",
        ):
            with self.subTest(sql=sql):
                with connection(self.queue.path) as db:
                    db.execute("CREATE TRIGGER skip " + sql)
                with self.assertRaises(ClosureConflict):
                    self.sender.reconcile(KEY)
                self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")
                with connection(self.queue.path) as db:
                    self.assertIsNone(
                        db.execute("SELECT proof_id FROM sender_bindings").fetchone()[0]
                    )
                    db.execute("DROP TRIGGER skip")
        self.assertEqual(self.restart().reconcile(KEY).state, "not_delivered")
        self.assertEqual(self.sender.proof(KEY).reason, "revoked")

    def test_changed_receipt_on_the_initial_worker_cannot_escape_as_success(self):
        self.sender.bind(KEY, self.permit)
        with connection(self.queue.path) as db:
            db.executescript("""
                CREATE TRIGGER altered AFTER UPDATE OF state ON deliveries
                WHEN NEW.state='delivered'
                BEGIN UPDATE deliveries SET receipt='different'; END;
            """)
        pending = self.sender.dispatch(KEY, authorize=approved)
        self.assertIn(pending.state, {"claimed", "delivery_unknown"})
        self.assertIsNone(pending.receipt)
        with connection(self.queue.path) as db:
            db.execute("DROP TRIGGER altered")
        self.queue.recover_expired(now=10**12)
        self.assertEqual(self.restart().reconcile(KEY).receipt, self.receiver.lookup(self.item))
        self.assertEqual(self.admin.effect_count("tenant", KEY), 1)

    def test_positive_reconciliation_reads_back_the_exact_receipt_before_commit(self):
        self.uncertain(committed=True)
        with connection(self.queue.path) as db:
            db.executescript("""
                CREATE TRIGGER altered AFTER UPDATE OF state ON deliveries
                BEGIN UPDATE deliveries SET receipt='different'; END;
            """)
        with self.assertRaises(ClosureConflict):
            self.sender.reconcile(KEY)
        self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")
        with connection(self.queue.path) as db:
            db.execute("DROP TRIGGER altered")
        self.assertEqual(self.restart().reconcile(KEY).receipt, self.receiver.lookup(self.item))

    def test_wrong_acknowledgement_cannot_finalize_the_initial_send(self):
        self.sender.bind(KEY, self.permit)
        real = GuardedReceiver.deliver

        def swap(receiver, item):
            real(receiver, item)
            return "wrong-ack"

        with patch.object(GuardedReceiver, "deliver", swap):
            unknown = self.sender.dispatch(KEY, authorize=approved)
        self.assertEqual((unknown.state, unknown.receipt), ("delivery_unknown", None))
        self.assertEqual(self.sender.reconcile(KEY).receipt, self.receiver.lookup(self.item))

    def test_recheck_rejects_wrong_proof_and_proof_presented_as_a_receipt(self):
        self.uncertain()
        self.assertTrue(self.admin.revoke(self.permit))
        ledger = self.sender.ledger
        proof = ledger.resolve(self.permit, self.item).proof
        for result in (
            Resolution("delivered", receipt=proof.proof_id),
            Resolution("closed", proof=replace(proof, operation="other")),
            Resolution("closed", proof=replace(proof, observed_version=True)),
            Resolution("closed", proof=replace(proof, reason="superseded")),
            Resolution("closed", receipt=proof.proof_id, proof=proof),
        ):
            with (
                patch.object(ledger, "resolve", return_value=result),
                self.assertRaises(ClosureConflict),
            ):
                self.sender.reconcile(KEY)
            self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")
        self.sender.reconcile(KEY)
        self.assertEqual(self.sender.proof(KEY), proof)
        with connection(self.queue.path) as db:
            db.execute("UPDATE sender_bindings SET proof_id='different'")
        with self.assertRaises(ClosureConflict):
            self.sender.proof(KEY)
        with self.assertRaises(ClosureConflict):
            self.sender.reconcile(KEY)

    def test_positive_history_needs_the_original_enrollment_and_receiver_file(self):
        self.uncertain(committed=True)
        copy = self.folder / "copy"
        shutil.copyfile(self.admin.path, copy)
        wrong = SenderResolution(self.queue, ReceiptClosure(copy))
        with self.assertRaises(ClosureConflict):
            wrong.reconcile(KEY)
        with connection(self.admin.path) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("DELETE FROM closure_enrollment")
        self.assertIsNotNone(self.receiver.lookup(self.item))
        with self.assertRaises(ClosureConflict):
            self.restart().reconcile(KEY)
        self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")

    def test_mutations_of_the_bound_identity_or_attempt_cannot_consume_a_real_receipt(self):
        self.uncertain(committed=True)
        for table, fields in (
            (
                "deliveries",
                ("item_id", "ticket", "recipient", "body", "attempts", "guard_operation"),
            ),
            ("sender_bindings", ("tenant", "grant_id", "version", "issuance")),
        ):
            for field in fields:
                with self.subTest(field=field), connection(self.queue.path) as db:
                    old = db.execute(f"SELECT {field} FROM {table}").fetchone()[0]
                    value = 2 if isinstance(old, int) else old + "\x00"
                    db.execute(f"UPDATE {table} SET {field}=?", (value,))
                    db.commit()
                    with self.assertRaises(ReceiptConflict):
                        self.sender.reconcile(KEY)
                    self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")
                    db.execute(f"UPDATE {table} SET {field}=?", (old,))
        self.assertEqual(self.restart().reconcile(KEY).state, "delivered")

    def test_missing_operation_marker_does_not_release_a_bound_item_to_ordinary_recovery(self):
        self.uncertain()
        with connection(self.queue.path) as db:
            db.execute("UPDATE deliveries SET guard_operation=NULL")
        with self.assertRaises(OutboxError):
            self.queue.reconcile(KEY, lookup_receipt=lambda _: "unverified")
        with self.assertRaises(ClosureConflict):
            self.restart().reconcile(KEY)
        self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")

    def test_missing_sender_binding_still_blocks_the_legacy_receipt_callback(self):
        self.uncertain()
        with connection(self.queue.path) as db:
            db.execute("DELETE FROM sender_bindings")
        with self.assertRaises(OutboxError):
            self.queue.reconcile(KEY, lookup_receipt=lambda _: "unverified")
        with self.assertRaises(ClosureConflict):
            self.restart().reconcile(KEY)
        self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")


class ExperimentTests(unittest.TestCase):
    def test_real_writer_contention_and_invalid_evidence(self):
        for case in CONTROLS:
            compare(run_control(case), control_model(case))
        for evidence in RACES:
            compare(run_race(evidence), race_model(evidence))

    @unittest.skipUnless(sys.platform in {"darwin", "linux"}, "Needs SIGKILL")
    def test_sender_process_death_and_recovery_of_both_evidence_types(self):
        for cut, change in (("after_effect", "steady"), ("after_commit", "regrant")):
            compare(run_recovery(cut, change), recovery_model(cut, change))
        for outcome in ("delivered", "not_delivered"):
            for cut in ("before_commit", "after_commit"):
                compare(run_crash(outcome, cut), crash_model(outcome, cut))

    def test_recount_rejects_incomplete_or_inconsistent_observations(self):
        read_snapshot(SNAPSHOT)
        for mutate in (
            lambda report: report["summary"]["sender"].update(delivered=5),
            lambda report: report["recovery"].pop(),
            lambda report: report["recovery"][0].update(sender="not_delivered"),
            lambda report: report["recovery"][1].update(prior_retries=True),
            lambda report: report["recovery"][2].update(retries=1),
            lambda report: report["contention"][2].update(original_effects=1),
            lambda report: report["crashes"][2].update(local_witnesses=1),
            lambda report: report["controls"][0].update(receipt_saved=True),
        ):
            report = json.loads(SNAPSHOT.read_bytes())
            mutate(report)
            with self.assertRaises(ValueError):
                validate(report)
