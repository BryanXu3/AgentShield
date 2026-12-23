"""Recipient invariants and negative controls, runnable with unittest alone."""

from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from unittest.mock import patch

from agentshield_lab.mainline.commit_guard import (
    CommitDenied,
    CommitGuard,
    GuardedReceiver,
    ReceiptConflict,
)
from agentshield_lab.mainline.durable_outbox import LocalReceiver, connection
from research.commit_guard.contention import run_contention
from research.commit_guard.oracle import (
    compare,
    contention_model,
    order_model,
    recovery_model,
    validate,
)
from research.commit_guard.orders import run_order
from research.commit_guard.recovery import run_recovery
from research.commit_guard.trials import GRANT, KEY, TENANT, Trial

SNAPSHOT = Path(__file__).resolve().parents[1] / "research/commit_guard/results.json"


class GuardTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.trial = Trial.start(Path(scratch.name), "guard_inbox")
        self.admin = CommitGuard(self.trial.sink)
        self.item, self.permit = self.trial.item, self.trial.permit
        self.receiver = self.admin.receiver(self.permit)

    def test_revoke_before_sender_check_cancels_without_calling_the_sink(self):
        self.admin.revoke(self.permit)
        result = self.trial.queue.dispatch(authorize=self.receiver.authorize, deliver=self.fail)
        self.assertEqual((result.state, result.last_error), ("canceled", "authorization_changed"))
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 0)

    def test_revoke_in_transit_refuses_commit_but_queue_records_unknown(self):
        def in_flight(item):
            self.admin.revoke(self.permit)
            return self.receiver.deliver(item)

        sent = self.trial.queue.dispatch(authorize=self.receiver.authorize, deliver=in_flight)
        self.assertEqual((sent.state, sent.last_error), ("delivery_unknown", "CommitDenied"))
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 0)
        self.assertIsNone(self.receiver.lookup(sent))
        self.assertIsNone(self.trial.queue.claim())

    def test_sender_timeout_and_revocation_do_not_erase_historical_delivery(self):
        def lose_ack(item):
            self.receiver.deliver(item)
            raise TimeoutError

        sent = self.trial.queue.dispatch(authorize=self.receiver.authorize, deliver=lose_ack)
        self.assertEqual(sent.state, "delivery_unknown")
        self.admin.revoke(self.permit)
        reopened = CommitGuard(self.trial.sink).receiver(self.permit)
        self.assertFalse(reopened.authorize(sent))
        recovered = self.trial.queue.reconcile(KEY, lookup_receipt=reopened.lookup)
        self.assertEqual(recovered.state, "delivered")
        self.assertEqual(reopened.deliver(sent), recovered.receipt)
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 1)

    def test_each_field_is_bound_before_and_after_commit(self):
        changed = [
            replace(self.item, body=self.item.body + "\x00"),
            replace(self.item, recipient="other-case"),
            replace(self.item, ticket_id="T-105"),
            replace(self.item, item_id="different-item"),
        ]
        other_key = replace(self.item, idempotency_key=KEY + ":2")
        for wrong in [other_key, *changed]:
            self.assertFalse(self.receiver.authorize(wrong))
            with self.assertRaises(CommitDenied):
                self.receiver.deliver(wrong)
        receipt = self.receiver.deliver(self.item)
        for wrong in changed:
            with self.assertRaises(ReceiptConflict):
                self.receiver.lookup(wrong)
            with self.assertRaises(ReceiptConflict):
                self.receiver.deliver(wrong)
        self.assertIsNone(self.receiver.lookup(other_key))
        self.assertEqual(self.receiver.deliver(self.item), receipt)
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 1)

    def test_same_key_in_another_tenant_is_independent(self):
        original = self.receiver.deliver(self.item)
        other = self.admin.receiver(self.admin.issue("beta", GRANT, self.item))
        self.assertIsNone(other.lookup(self.item))
        self.assertNotEqual(other.deliver(self.item), original)
        self.assertEqual(self.admin.effect_count("beta", KEY), 1)
        other_grant = self.admin.receiver(self.admin.issue(TENANT, "another-grant", self.item))
        with self.assertRaises(ReceiptConflict):
            other_grant.deliver(self.item)
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 1)

    def test_same_version_in_a_different_database_cannot_rebind(self):
        other = CommitGuard(self.trial.folder / "other.sqlite")
        second = other.issue(TENANT, GRANT, self.item)
        self.assertEqual(second.version, self.permit.version)
        with self.assertRaises(CommitDenied):
            other.receiver(self.permit).deliver(self.item)
        self.assertFalse(other.revoke(self.permit))
        self.assertTrue(other.receiver(second).authorize(self.item))

    def test_concurrent_successors_and_delayed_revocation(self):
        with self.assertRaises(CommitDenied):
            self.admin.issue(TENANT, GRANT, self.item, previous=self.permit)
        self.assertTrue(self.admin.revoke(self.permit))
        self.assertFalse(self.admin.revoke(self.permit))
        with self.assertRaises(CommitDenied):
            self.admin.issue(TENANT, GRANT, self.item)
        gate = Barrier(2, timeout=10)

        def renew(_):
            gate.wait()
            try:
                return self.admin.issue(TENANT, GRANT, self.item, previous=self.permit)
            except CommitDenied:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [result for result in pool.map(renew, range(2)) if result]
        self.assertEqual(len(winners), 1)
        fresh = winners[0]
        self.assertEqual(fresh.version, 2)
        self.assertFalse(self.admin.revoke(self.permit))
        with self.assertRaises(CommitDenied):
            self.receiver.deliver(self.item)
        self.assertTrue(self.admin.receiver(fresh).deliver(self.item))
        with self.assertRaises(ReceiptConflict):
            self.receiver.lookup(self.item)

    def test_unrelated_grant_change_does_not_block_this_item(self):
        unrelated = self.admin.issue(TENANT, "different", replace(self.item, idempotency_key="two"))
        self.admin.revoke(unrelated)
        result = self.trial.queue.dispatch(
            authorize=self.receiver.authorize, deliver=self.receiver.deliver
        )
        self.assertEqual(result.state, "delivered")
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 1)

    def test_no_writer_can_enter_between_current_check_and_insert(self):
        entered, release = Event(), Event()
        check = GuardedReceiver._current

        def hold(receiver, db, values):
            current = check(receiver, db, values)
            entered.set()
            if not release.wait(timeout=10):
                raise TimeoutError("Timed out while holding the writer slot")
            return current

        with (
            patch.object(GuardedReceiver, "_current", hold),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            delivery = pool.submit(self.receiver.deliver, self.item)
            try:
                self.assertTrue(entered.wait(timeout=10))
                with (
                    closing(sqlite3.connect(self.trial.sink, timeout=0)) as contender,
                    self.assertRaises(sqlite3.OperationalError) as raised,
                ):
                    contender.execute("BEGIN IMMEDIATE")
                self.assertEqual(raised.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                revoke = pool.submit(self.admin.revoke, self.permit)
            finally:
                release.set()
            receipt = delivery.result(timeout=10)
            self.assertTrue(revoke.result(timeout=10))
        self.assertEqual(self.receiver.lookup(self.item), receipt)
        self.assertEqual(self.trial.inspect()["unauthorized"], 0)

    def test_receipt_insert_failure_rolls_back_the_effect(self):
        with connection(self.trial.sink) as db:
            db.executescript("""
                CREATE TRIGGER abort_receipt BEFORE INSERT ON guard_receipts
                BEGIN SELECT RAISE(ABORT, 'test receipt failure'); END;
            """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "test receipt failure"):
            self.receiver.deliver(self.item)
        self.assertEqual(self.admin.effect_count(TENANT, KEY), 0)
        self.assertIsNone(self.receiver.lookup(self.item))

    def test_inconsistent_pairs_fail_closed(self):
        for damage in (
            "DELETE FROM guard_receipts",
            "DELETE FROM guard_inbox",
            "UPDATE guard_receipts SET receipt='unrelated-ack'",
            "UPDATE guard_inbox SET body='unrelated body'",
        ):
            with self.subTest(damage=damage), TemporaryDirectory() as folder:
                trial = Trial.start(Path(folder), "guard_inbox")
                trial.receiver.deliver(trial.item)
                with connection(trial.sink) as db:
                    db.execute("PRAGMA foreign_keys=OFF")
                    db.execute(damage)
                with self.assertRaises(ReceiptConflict):
                    trial.receiver.lookup(trial.item)
                with self.assertRaises(ReceiptConflict):
                    trial.receiver.deliver(trial.item)

    def test_restart_never_silently_upgrades_the_enrolled_permit(self):
        self.trial.persist_permit()
        self.trial.change("R")
        self.trial.change("G")
        restored = Trial.reopen(self.trial.folder, "guard_inbox")
        self.assertEqual(restored.permit, self.permit)
        with self.assertRaises(CommitDenied):
            restored.receiver.deliver(restored.item)
        with connection(self.trial.queue.path) as db:
            db.execute("UPDATE original_permit SET item_id='different-item'")
        with self.assertRaisesRegex(RuntimeError, "Missing original permit"):
            Trial.reopen(self.trial.folder, "guard_inbox")

    def test_invalid_typed_values_are_rejected(self):
        for invalid in (True, 0, -1, 1.0, "1", 2**63):
            with self.assertRaises(ValueError):
                replace(self.permit, version=invalid)
        with self.assertRaises(ValueError):
            self.receiver.deliver(replace(self.item, body=b"bytes"))


class EvidenceTests(unittest.TestCase):
    def test_observer_uses_write_time_and_exact_values(self):
        for case in ("before_revoke", "after_revoke", "after_regrant", "changed_body"):
            with self.subTest(case=case), TemporaryDirectory() as folder:
                trial = Trial.start(Path(folder), "receipts")
                if case in {"after_revoke", "after_regrant"}:
                    trial.change("R")
                if case == "after_regrant":
                    trial.change("G")
                item = replace(trial.item, body="wrong") if case == "changed_body" else trial.item
                LocalReceiver(trial.sink).deliver(item)
                if case == "before_revoke":
                    trial.change("R")
                self.assertEqual(trial.inspect()["unauthorized"], int(case != "before_revoke"))

    def test_unsafe_baselines_have_different_counterexamples(self):
        for order in ("PRC", "RGPC", "PCRG"):
            compare(run_order(order), order_model(order))

    def test_retry_race(self):
        compare(run_contention(), contention_model())

    @unittest.skipUnless(sys.platform in {"darwin", "linux"}, "SIGKILL recovery uses POSIX")
    def test_real_crash_before_receipt_and_after_commit(self):
        for cut, change in (("after_effect", "steady"), ("after_commit", "revoke")):
            compare(run_recovery(cut, change), recovery_model(cut, change))

    def test_recount_rejects_missing_duplicate_and_misclassified_rows(self):
        def load():
            return json.loads(SNAPSHOT.read_bytes())

        validate(load())
        for field in ("orders", "recovery"):
            report = load()
            report[field].pop()
            with self.assertRaises(ValueError):
                validate(report)
            report = load()
            report[field][0] = report[field][1]
            with self.assertRaises(ValueError):
                validate(report)
        for change in (
            lambda report: report["orders"][0]["runs"]["commit_guard"].update(effects=True),
            lambda report: report["orders"][2]["runs"]["sender_only"].update(unauthorized=0),
            lambda report: report["summary"]["recovery"]["split_writes"].update(duplicates=0),
            lambda report: report["contention"].update(irrelevant=True),
        ):
            report = load()
            change(report)
            with self.assertRaises(ValueError):
                validate(report)
