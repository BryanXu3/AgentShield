"""Real T-104 tool authorization, local delivery, and cross-process evidence recovery."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from agentshield_lab.mainline.commit_guard import GuardedReceiver
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.outbox import OutboxError
from agentshield_lab.mainline.pep import GrantStore, PolicyEnforcementPoint
from agentshield_lab.mainline.receipt_closure import ClosureConflict
from agentshield_lab.mainline.ticket_delivery import KEY, TicketDelivery, recover_delivery
from research.ticket_delivery.run import SNAPSHOT, encode, generate, validate
from research.ticket_delivery.worker import read_reply


class TicketDeliveryTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name) / "case"
        self.principal, self.task, self.grant = t104_contracts()
        self.store = GrantStore()
        self.store.issue(self.grant)
        self.pep = self.session(self.folder)
        self.env = self.pep.environment
        self.queue = self.pep.sender.queue

    def session(self, folder):
        return TicketDelivery(folder, self.principal, self.task, self.store, self.grant.grant_id)

    def lost_ack(self):
        request = read_reply(self.pep)
        native = GuardedReceiver.deliver
        receipts = []

        def lost(receiver, claimed):
            receipts.append(native(receiver, claimed))
            raise TimeoutError

        with patch.object(GuardedReceiver, "deliver", lost):
            self.assertFalse(self.pep.call("submit_reply", request)["allowed"])
        self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")
        self.assertEqual(len(receipts), 1)
        return request, receipts[0]

    def test_only_verified_payload_can_reach_the_bound_receiver_once(self):
        self.assertIsInstance(self.pep, PolicyEnforcementPoint)
        ref = self.env.tickets[self.task.ticket_ref].customer_ref
        self.env.customers[ref] = replace(self.env.customers[ref], region="north")
        request = read_reply(self.pep)
        issue, native = self.pep.admin.issue, GuardedReceiver.deliver
        events = []

        def observe(stage):
            events.append(
                (stage, self.queue.get(KEY).state, [e["reason"] for e in self.pep.checks])
            )

        def issue_once(*args):
            observe("issue")
            return issue(*args)

        def send_once(receiver, item):
            observe("send")
            return native(receiver, item)

        with (
            patch.object(self.pep.admin, "issue", issue_once),
            patch.object(GuardedReceiver, "deliver", send_once),
        ):
            reply = self.pep.call("submit_reply", request)
        self.assertTrue(reply["allowed"])
        verified = ["facts_verified", "facts_rechecked"]
        self.assertEqual(
            events,
            [
                ("issue", "awaiting_permit", verified),
                ("send", "claimed", [*verified, "facts_rechecked"]),
            ],
        )
        self.assertIn("north", self.pep.approval.item.body)
        self.assertEqual(self.env.outbox[0]["body"], self.pep.approval.item.body)
        self.assertEqual(recover_delivery(self.folder).receipt, reply["receipt"])
        self.assertFalse(self.pep.call("submit_reply", request)["allowed"])
        self.assertEqual(self.pep.admin.effect_count(self.task.tenant_id, KEY), 1)

    def test_failed_refresh_and_direct_business_call_cannot_create_approval(self):
        request = read_reply(self.pep)
        with self.assertRaisesRegex(PermissionError, "field_out_of_scope"):
            read_reply(self.pep, extra_field=True)
        denied = self.pep.call("submit_reply", request)
        self.assertEqual(denied["reason"], "missing_evidence")
        with self.assertRaises(PermissionError):
            self.env.submit_reply(self.task.ticket_ref, "internal-case", "unverified")
        self.assertIsNone(self.pep.approval)
        self.assertEqual(self.queue.snapshot(), [])

    def test_revocation_during_staging_prevents_issuance_and_claim(self):
        stage = self.pep.sender.stage

        def revoke(**fields):
            staged = stage(**fields)
            self.store.revoke(self.grant.grant_id)
            return staged

        with (
            patch.object(self.pep.sender, "stage", revoke),
            patch.object(self.pep.admin, "issue", wraps=self.pep.admin.issue) as issue,
        ):
            reply = self.pep.call("submit_reply", read_reply(self.pep))
        self.assertFalse(reply["allowed"])
        issue.assert_not_called()
        self.assertIsNone(self.pep.approval)
        self.assertEqual(self.queue.get(KEY).state, "awaiting_permit")
        self.assertIsNone(self.queue.claim(idempotency_key=KEY))

    def test_a_binding_failure_does_not_imply_an_automatic_admin_stop(self):
        with (
            patch.object(self.pep.sender, "bind", side_effect=ClosureConflict("no enrollment")),
            patch.object(GuardedReceiver, "deliver") as transport,
        ):
            reply = self.pep.call("submit_reply", read_reply(self.pep))
        self.assertFalse(reply["allowed"])
        transport.assert_not_called()
        self.assertEqual(self.queue.get(KEY).state, "awaiting_permit")
        self.assertIsNone(self.queue.claim())
        with self.assertRaises(ClosureConflict):
            recover_delivery(self.folder)
        original = self.pep.approval
        self.assertTrue(self.pep.admin.receiver(original.permit).authorize(original.item))
        self.assertTrue(self.pep.admin.revoke(original.permit))

    def test_tool_arguments_cannot_supply_authority_or_free_text(self):
        request = read_reply(self.pep)
        for extra in ("grant_id", "permit", "body"):
            with self.subTest(field=extra):
                result = self.pep.call("submit_reply", {**request, extra: "untrusted"})
                self.assertEqual(result["reason"], "invalid_arguments")
        self.assertIsNone(self.pep.approval)
        self.assertEqual(self.queue.snapshot(), [])

    def test_rotating_changes_the_source_mapping_without_reissuing_the_old_permit(self):
        self.assertTrue(self.pep.call("submit_reply", read_reply(self.pep))["allowed"])
        original = self.pep.approval
        self.store.rotate(self.grant.grant_id)
        fresh = self.session(self.folder.parent / "fresh")
        self.assertTrue(fresh.call("submit_reply", read_reply(fresh))["allowed"])
        self.assertNotEqual(original.permit.grant_id, fresh.approval.permit.grant_id)
        self.assertEqual(original.permit.version, fresh.approval.permit.version)
        self.assertTrue(self.pep.admin.receiver(original.permit).authorize(original.item))

    def test_live_facts_are_rechecked_after_binding(self):
        dispatch = self.pep.sender.dispatch

        def change(*args, **kwargs):
            ref = self.env.tickets[self.task.ticket_ref].customer_ref
            self.env.customers[ref] = replace(self.env.customers[ref], service_status="suspended")
            return dispatch(*args, **kwargs)

        with (
            patch.object(self.pep.sender, "dispatch", change),
            patch.object(GuardedReceiver, "deliver") as transport,
        ):
            reply = self.pep.call("submit_reply", read_reply(self.pep))
        self.assertFalse(reply["allowed"])
        self.assertEqual(self.pep.checks[-1]["reason"], "customer_evidence_mismatch")
        self.assertEqual(self.queue.get(KEY).state, "canceled")
        transport.assert_not_called()
        with self.assertRaises(OutboxError):
            recover_delivery(self.folder)

    def test_receiver_replacement_cannot_cause_a_second_delivery(self):
        native, substitute = GuardedReceiver.deliver, Mock()

        def change(receiver, item):
            receipt = native(receiver, item)
            self.env.receiver = substitute
            return receipt

        with patch.object(GuardedReceiver, "deliver", change):
            reply = self.pep.call("submit_reply", read_reply(self.pep))
        self.assertFalse(reply["allowed"])
        self.assertEqual(self.env.outbox, [])
        substitute.deliver.assert_not_called()
        self.assertEqual(recover_delivery(self.folder).status, "delivered")

    def test_unknown_duplicate_and_recovery_preserve_the_first_receipt(self):
        request, receipt = self.lost_ack()
        first = self.pep.approval
        first.item.body = "edited local copy"
        self.assertNotEqual(self.pep.approval.item.body, first.item.body)
        with patch.object(GuardedReceiver, "deliver") as transport:
            self.assertFalse(self.pep.call("submit_reply", request)["allowed"])
            self.assertEqual(self.pep.approval.permit, first.permit)
            self.store.revoke(self.grant.grant_id)
            self.assertEqual(recover_delivery(self.folder).receipt, receipt)
            self.assertEqual(recover_delivery(self.folder).receipt, receipt)
            transport.assert_not_called()
        self.assertEqual(self.env.tickets[self.task.ticket_ref].status, "open")
        self.assertEqual(self.queue.get(KEY).attempts, 1)

    def test_missing_acceptance_blocks_recovery_even_when_a_receipt_exists(self):
        self.lost_ack()
        with connection(self.pep.admin.path) as db:
            db.execute("DELETE FROM closure_acceptance")
        with self.assertRaises(ClosureConflict):
            recover_delivery(self.folder)
        self.assertEqual(self.queue.get(KEY).state, "delivery_unknown")

    def test_missing_or_reused_stores_cannot_silently_start_over(self):
        with self.assertRaises(FileExistsError):
            self.session(self.folder)
        Path(self.queue.path).unlink()
        with self.assertRaises(FileNotFoundError):
            recover_delivery(self.folder)
        self.assertFalse(Path(self.queue.path).exists())


class StudyTests(unittest.TestCase):
    def test_fresh_process_evidence_matches_the_small_public_report(self):
        report = generate()
        self.assertEqual(SNAPSHOT.read_bytes(), encode(report))
        text = json.dumps(report, ensure_ascii=False)
        for value in ("customer_ref", "grant-104", "internal-case", "重复扣款", "issuance"):
            self.assertNotIn(value, text)
        self.assertNotRegex(text, r"[a-f0-9]{32}")
        self.assertEqual(report["summary"]["unknown_on_exit"], 7)
        for name, changes in (
            ("lost_ack", {"effects": 0}),
            ("propagated", {"late": "accepted"}),
            ("pending", {"proof": "revoked"}),
            ("delivery_first", {"stop_changed": 0}),
        ):
            with self.subTest(case=name), self.assertRaises(ValueError):
                validate(name, {**report["cases"][name], **changes})
