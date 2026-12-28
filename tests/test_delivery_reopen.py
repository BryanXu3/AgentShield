"""Opening an existing delivery must not bootstrap or repair a store by accident."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agentshield_lab.mainline.commit_guard import CommitGuard
from agentshield_lab.mainline.conditional_stop import stop_if_pending
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver, connection
from agentshield_lab.mainline.outbox import OutboxError
from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.receipt_closure import ReceiptClosure
from agentshield_lab.mainline.sender_resolution import SenderResolution
from agentshield_lab.mainline.ticket_delivery import KEY, TicketDelivery, recover_delivery
from agentshield_lab.mainline.ticket_inspection import Inspection, inspect_ticket
from research.ticket_delivery.inspection.run import make_fixture, snapshot
from research.ticket_delivery.worker import read_reply


class ReopenTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.root / "pair #1? %"
        self.queue = self.folder / "queue.sqlite"
        self.recipient = self.folder / "recipient.sqlite"

    def rejected_unchanged(self):
        original = snapshot(self.folder)
        with self.assertRaises((OutboxError, sqlite3.DatabaseError, FileNotFoundError)):
            recover_delivery(self.folder)
        self.assertEqual(snapshot(self.folder), original)

    def test_recovery_never_migrates_a_plain_outbox_or_an_unenrolled_guard(self):
        self.folder.mkdir()
        queue = DurableOutbox(self.queue)
        guard = CommitGuard(self.recipient)
        self.rejected_unchanged()
        ledger = ReceiptClosure(guard.path)
        self.rejected_unchanged()
        SenderResolution(queue, ledger)
        # The installation exists, but there is no operation to reconcile.
        self.rejected_unchanged()

    def test_empty_files_and_archived_databases_stay_as_found(self):
        make_fixture(self.folder, "lost_ack")
        for file in (self.recipient, self.queue):
            with self.subTest(file=file.name):
                backup = file.rename(file.with_suffix(".archive"))
                self.rejected_unchanged()
                file.touch()
                self.rejected_unchanged()
                file.write_bytes(b"incomplete copy")
                self.rejected_unchanged()
                backup.replace(file)
        self.assertEqual(recover_delivery(self.folder).status, "delivered")

    def test_missing_protocol_objects_are_never_reinstalled_by_recovery(self):
        for name, sql in (
            ("recipient.sqlite", "DROP TRIGGER closure_record_receipt"),
            ("recipient.sqlite", "DROP TABLE closure_acceptance"),
            ("recipient.sqlite", "DROP TABLE closure_proofs"),
            ("queue.sqlite", "DROP TABLE sender_bindings"),
            ("queue.sqlite", "ALTER TABLE deliveries RENAME COLUMN guard_operation TO absent"),
        ):
            with self.subTest(sql=sql):
                self.folder = self.root / str(sql.split()[-1])
                make_fixture(self.folder, "lost_ack")
                with connection(self.folder / name) as db:
                    db.execute(sql)
                self.rejected_unchanged()

    def test_existing_handles_do_not_recreate_an_archived_file_on_reads_or_writes(self):
        self.folder.mkdir()
        admin = CommitGuard(self.recipient)
        queue = DurableOutbox(self.queue)
        sender = SenderResolution(queue, ReceiptClosure(admin.path))
        item = sender.stage(idempotency_key=KEY, ticket_id="T-104", recipient="team", body="ok")
        permit = admin.issue("example", "reply", item)
        sender.bind(KEY, permit)
        receiver = admin.receiver(permit)
        sink = LocalReceiver(self.folder / "local")
        for file in (self.queue, self.recipient, Path(sink.path)):
            file.rename(file.with_suffix(".archive"))
        original = snapshot(self.folder)
        for operation in (
            lambda: sender.proof(KEY),
            lambda: sender.reconcile(KEY),
            lambda: queue.get(KEY),
            queue.snapshot,
            queue.recover_expired,
            lambda: receiver.authorize(item),
            lambda: receiver.lookup(item),
            lambda: receiver.deliver(item),
            lambda: admin.revoke(permit),
            lambda: admin.effect_count(permit.tenant, KEY),
            lambda: sink.lookup(item),
            lambda: sink.deliver(item),
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(sqlite3.OperationalError):
                    operation()
                self.assertEqual(snapshot(self.folder), original)

    def test_reopen_has_no_creation_or_schema_writes_even_on_success(self):
        make_fixture(self.folder, "lost_ack")
        native, modes, statements = sqlite3.connect, [], []

        def observe(database, **kwargs):
            self.assertTrue(kwargs["uri"])
            modes.append(database.rsplit("?mode=", 1)[-1])
            self.assertIn(modes[-1], {"ro", "rw"})
            db = native(database, **kwargs)
            db.set_trace_callback(lambda sql: statements.append(sql.split()[0].upper()))
            return db

        with patch.object(sqlite3, "connect", observe):
            sender = SenderResolution.reopen(self.queue, self.recipient)
            self.assertEqual(sender.queue.get(KEY).state, "delivery_unknown")
            self.assertTrue(modes and set(modes) == {"ro"})
            result = recover_delivery(self.folder)
            original = snapshot(self.folder)
            self.assertEqual(recover_delivery(self.folder), result)
            self.assertEqual(snapshot(self.folder), original)
        self.assertEqual(result.status, "delivered")
        self.assertIn("rw", modes)
        self.assertIn("UPDATE", statements)
        self.assertTrue({"CREATE", "ALTER", "DROP"}.isdisjoint(statements))

    def test_canceled_then_explicitly_retired_does_not_suggest_queue_recovery(self):
        principal, task, grant = t104_contracts()
        store = GrantStore()
        store.issue(grant)
        pep = TicketDelivery(self.folder, principal, task, store, grant.grant_id)
        request = read_reply(pep)
        dispatch = pep.sender.dispatch

        def revoke(*args, **kwargs):
            store.revoke(grant.grant_id)
            return dispatch(*args, **kwargs)

        with patch.object(pep.sender, "dispatch", revoke):
            self.assertFalse(pep.call("submit_reply", request)["allowed"])
        approval = pep.approval
        result = stop_if_pending(
            pep.sender.ledger, expected_permit=approval.permit, expected_item=approval.item
        )
        self.assertTrue(result.changed)
        self.assertEqual(
            inspect_ticket(self.folder, source_grant=grant, expected=approval),
            Inspection("canceled", "retired", "revoked", "retain_record"),
        )
        self.rejected_unchanged()


if __name__ == "__main__":
    unittest.main()
