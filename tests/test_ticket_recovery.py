"""Recover only an expired T-104 claim with the independent original approval."""

from __future__ import annotations

import json
import sqlite3
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agentshield_lab.mainline import durable_outbox, ticket_recovery
from agentshield_lab.mainline.commit_guard import CommitGuard, GuardedReceiver
from agentshield_lab.mainline.conditional_stop import stop_if_pending
from agentshield_lab.mainline.durable_outbox import DurableOutbox
from agentshield_lab.mainline.outbox import OutboxError
from agentshield_lab.mainline.receipt_closure import ClosureConflict, ReceiptClosure
from agentshield_lab.mainline.sender_resolution import SenderResolution
from agentshield_lab.mainline.ticket_delivery import KEY
from agentshield_lab.mainline.ticket_recovery import ClaimRecovery, recover_ticket_claim
from research.ticket_delivery.recovery.run import SNAPSHOT, generate
from research.ticket_delivery.recovery.study import interrupt, row, session
from research.ticket_delivery.worker import read_reply


class TicketRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())) / "case #1?"
        self.queue_path = self.folder / "queue.sqlite"
        self.recipient = self.folder / "recipient.sqlite"

    def interrupted(self, *, committed=False):
        self.original = interrupt(self.folder, committed=committed)
        self.sender = SenderResolution.reopen(self.queue_path, self.recipient)
        self.queue = self.sender.queue
        self.initial = row(self.queue)
        self.clock = self.enterContext(
            patch.object(ticket_recovery, "time", return_value=self.initial["lease"])
        )

    def recover(self, expected=None):
        return recover_ticket_claim(self.folder, expected=expected or self.original)

    def test_independent_retention_before_binding_and_claim(self):
        copies, observations = [], []

        def retain(approved):
            observations.append(row(pep.sender.queue)["state"])
            copies.append(approved)
            approved.item.body = "changed host copy"

        pep = session(self.folder, retain_approval=retain)
        request = read_reply(pep)
        self.assertFalse(pep.call("submit_reply", {**request, "retain_approval": True})["allowed"])
        self.assertFalse(copies)
        reply = pep.call("submit_reply", request)
        self.assertTrue(reply["allowed"])
        self.assertEqual(observations, ["awaiting_permit"])
        self.assertNotEqual(copies[0].item.body, pep.approval.item.body)
        self.assertEqual(pep.environment.outbox[0]["body"], pep.approval.item.body)
        with self.assertRaises(ClosureConflict):
            self.recover(copies[0])
        self.assertEqual(self.recover(pep.approval), ClaimRecovery("delivered", False, "receipt"))
        self.assertEqual(row(pep.sender.queue)["receipt"], reply["receipt"])

    def test_retention_failure_leaves_an_active_permit_for_operator_review(self):
        for index, callback in enumerate(
            (Mock(side_effect=OSError("private")), Mock(return_value=False))
        ):
            with self.subTest(index=index), patch.object(GuardedReceiver, "deliver") as send:
                pep = session(self.folder.with_name(str(index)), retain_approval=callback)
                reply = pep.call("submit_reply", read_reply(pep))
                self.assertEqual(reply["reason"], "business_rejected:ApprovalRetentionError")
                self.assertNotIn("private", str(reply))
                original = pep.approval
                self.assertTrue(pep.admin.receiver(original.permit).authorize(original.item))
                queued = row(pep.sender.queue)
                self.assertEqual((queued["state"], queued["attempts"]), ("awaiting_permit", 0))
                self.assertIsNone(queued["guard_operation"])
                send.assert_not_called()

    def test_wrong_independent_approval_cannot_expire_even_a_committed_claim(self):
        self.interrupted(committed=True)
        for field in ("item_id", "idempotency_key", "ticket_id", "recipient", "body"):
            different = replace(self.original.item, **{field: "other"})
            with self.subTest(field=field), self.assertRaises(ClosureConflict):
                self.recover(replace(self.original, item=different))
        with self.assertRaises(ClosureConflict):
            self.recover(
                replace(self.original, permit=replace(self.original.permit, issuance="other"))
            )
        self.assertEqual(row(self.queue), self.initial)
        result = self.recover()
        self.assertEqual(result, ClaimRecovery("delivered", True, "receipt"))

    def test_bad_lease_or_clock_is_never_a_deadline(self):
        self.interrupted()
        for bad in (True, "later", float("inf"), None):
            self.clock.return_value = bad
            with self.subTest(value=bad), self.assertRaises(OutboxError):
                self.recover()
            self.assertEqual(row(self.queue), self.initial)
        self.clock.return_value = self.initial["lease"]
        for bad in (None, "unknown", float("inf"), -1):
            with self.queue._db() as db:
                db.execute("UPDATE deliveries SET lease=?", (bad,))
            with self.subTest(value=bad), self.assertRaises(ClosureConflict):
                self.recover()
            self.assertEqual(row(self.queue)["state"], "claimed")

    def test_missing_stores_and_original_enrollment_leave_claim_alone(self):
        self.interrupted()
        for path in (self.queue_path, self.recipient):
            moved = path.with_suffix(".offline")
            path.rename(moved)
            with self.assertRaises(sqlite3.OperationalError):
                self.recover()
            self.assertFalse(path.exists())
            moved.rename(path)
        with self.sender.ledger._db(write=True) as db:
            db.execute("DELETE FROM closure_enrollment")
        with self.assertRaises(ClosureConflict):
            self.recover()
        self.assertEqual(row(self.queue), self.initial)

    def test_suppressed_or_inconsistent_writes_roll_back_even_the_expiry(self):
        self.interrupted(committed=True)
        for action in (
            "BEFORE UPDATE OF state ON deliveries BEGIN SELECT RAISE(IGNORE); END",
            "AFTER UPDATE OF state ON deliveries WHEN NEW.state='delivery_unknown' "
            "BEGIN UPDATE deliveries SET body='changed'; END",
            "AFTER UPDATE OF state ON deliveries WHEN NEW.state='delivered' "
            "BEGIN UPDATE deliveries SET receipt='changed'; END",
        ):
            with self.queue._db() as db:
                db.execute("CREATE TRIGGER fault " + action)
            with self.subTest(action=action), self.assertRaises(ClosureConflict):
                self.recover()
            self.assertEqual(row(self.queue), self.initial)
            with self.queue._db() as db:
                db.execute("DROP TRIGGER fault")
        self.assertEqual(self.recover().state, "delivered")

    def test_terminal_evidence_is_rechecked_and_no_retirement_is_invented(self):
        self.interrupted()
        original = self.original
        admin = CommitGuard(self.recipient)
        self.assertTrue(admin.revoke(original.permit))
        with (
            patch.object(ReceiptClosure, "resolve", side_effect=AssertionError),
            patch.object(ReceiptClosure, "_proof", side_effect=AssertionError),
        ):
            self.assertEqual(self.recover(), ClaimRecovery("delivery_unknown", True, "none"))
            self.assertEqual(self.recover(), ClaimRecovery("delivery_unknown", False, "none"))
        stopped = stop_if_pending(
            self.sender.ledger, expected_permit=original.permit, expected_item=original.item
        )
        self.assertFalse(stopped.changed)
        self.assertEqual(self.recover(), ClaimRecovery("not_delivered", False, "revoked"))
        self.assertEqual(self.sender.proof(KEY), stopped.resolution.proof)
        with self.sender.ledger._db(write=True) as db:
            db.execute("DELETE FROM closure_proofs")
        with self.assertRaises(ClosureConflict):
            self.recover()
        with self.sender.ledger._db(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM closure_proofs").fetchone()[0], 0)

    def test_bound_but_unclaimed_or_canceled_cannot_be_restarted(self):
        for name in ("guarded_queued", "canceled"):
            folder = self.folder.with_name(name)
            pep = session(folder)
            dispatch = pep.sender.dispatch

            def hold(*args, name=name, pep=pep, dispatch=dispatch, **kwargs):
                if name == "guarded_queued":
                    raise OSError
                pep.grants.revoke(pep.grant_id)
                return dispatch(*args, **kwargs)

            with (
                patch.object(pep.sender, "dispatch", hold),
                patch.object(GuardedReceiver, "deliver") as send,
            ):
                self.assertFalse(pep.call("submit_reply", read_reply(pep))["allowed"])
                before = row(pep.sender.queue)
                self.assertEqual(before["state"], name)
                with self.assertRaises(OutboxError):
                    recover_ticket_claim(folder, expected=pep.approval)
                self.assertEqual(before, row(pep.sender.queue))
                send.assert_not_called()


class LateCompletionTests(unittest.TestCase):
    def late_result(self, *, failed=False, changed=None):
        root = self.enterContext(TemporaryDirectory())
        queue = DurableOutbox(Path(root) / "queue")
        for key in ("one", "two"):
            queue.enqueue(idempotency_key=key, ticket_id="case", recipient="desk", body="ok")
        queue.claim(idempotency_key="two", now=10, lease_seconds=5)
        other = row(queue, "two")
        clock = [10]

        def late(item):
            if changed:
                column, replacement = changed
                with queue._db() as db:
                    db.execute(f"UPDATE deliveries SET {column}=? WHERE key='one'", (replacement,))
            clock[0] = 15
            if failed:
                raise TimeoutError
            return "receipt"

        with patch.object(durable_outbox, "time", SimpleNamespace(time=lambda: clock[0])):
            result = queue.dispatch(
                idempotency_key="one", authorize=lambda _: True, deliver=late, lease_seconds=5
            )
        self.assertEqual(row(queue, "two"), other)
        return queue, result

    def test_ordinary_late_success_and_failure_leave_the_second_expired_row_for_batch(self):
        for failed in (False, True):
            with self.subTest(failed=failed):
                queue, result = self.late_result(failed=failed)
                self.assertEqual(result.state, "delivery_unknown")
                self.assertEqual(queue.recover_expired(now=15), 1)

    def test_late_callback_cannot_expire_a_replacement_claim(self):
        for changed in (("owner", "other"), ("attempts", 2), ("item_id", "other")):
            with self.subTest(field=changed[0]):
                _, result = self.late_result(changed=changed)
                self.assertEqual(result.state, "claimed")
                self.assertIsNone(result.receipt)


class RecoveryStudyTests(unittest.TestCase):
    def test_real_interruptions_race_and_late_workers_match_the_public_report(self):
        report = generate()
        raw = json.dumps(report, indent=2)
        self.assertEqual(SNAPSHOT.read_bytes(), (raw + "\n").encode())
        self.assertNotRegex(raw, "[0-9a-f]{32}|internal-case|T-104|grant-104")
        cases = report["cases"]
        for cut in ("claim", "commit"):
            self.assertFalse(cases[f"{cut}_before"]["expired"])
            for when in ("at", "after"):
                self.assertTrue(cases[f"{cut}_{when}"]["expired"])
                self.assertEqual(
                    cases[f"{cut}_{when}"]["state"],
                    "delivered" if cut == "commit" else "delivery_unknown",
                )
        self.assertEqual(cases["revoked_only"]["evidence"], "none")
        self.assertEqual(cases["stopped"]["evidence"], "revoked")
        self.assertEqual(cases["superseded"]["evidence"], "superseded")
        self.assertEqual(cases["batch"]["expired_rows"], 2)
        self.assertEqual(cases["race"]["expiries"], 1)
        self.assertEqual(cases["late_accept"]["after_arrival"], "delivered")
        self.assertEqual(cases["late_stopped"]["after_arrival"], "not_delivered")
        self.assertEqual(cases["late_ack"]["at_expiry"], "delivered")
        self.assertEqual(cases["late_ack"]["ticket"], "open")
        self.assertEqual(cases["late_ack"]["transport_calls"], 1)
