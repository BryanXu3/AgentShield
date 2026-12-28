"""Single-operation approval retention and independent T-104 restart."""

from __future__ import annotations

import json
import os
import shutil
import stat
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from agentshield_lab.mainline.approval_store import ApprovalStore, ApprovalStoreError, handoff_paths
from agentshield_lab.mainline.commit_guard import GuardedReceiver
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.receipt_closure import ClosureConflict, _digest
from agentshield_lab.mainline.ticket_recovery import ClaimRecovery
from research.ticket_delivery.handoff.run import SNAPSHOT, _child, generate
from research.ticket_delivery.recovery.study import row, session
from research.ticket_delivery.run import _recipient, _sender
from research.ticket_delivery.worker import read_reply


class ApprovalStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.private = self.root / "private #1?"
        self.delivery = self.root / "delivery #1?"
        self.path = self.private / "approval.sqlite"
        self.grant = t104_contracts()[2]

    def create(self, source=None):
        return ApprovalStore.create(
            self.private, delivery=self.delivery, source_grant=source or self.grant
        )

    def reopen(self):
        return ApprovalStore.reopen(self.private, delivery=self.delivery)

    def submit(self):
        store = self.create()
        sender = session(self.delivery, retain_approval=store.retain)
        self.assertTrue(sender.call("submit_reply", read_reply(sender))["allowed"])
        return store, sender.approval

    def test_exclusive_paths_and_detached_read_only_reopen(self):
        writer, approved = self.submit()
        self.assertEqual(stat.S_IMODE(self.private.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        initial = self.path.read_bytes()
        reader = self.reopen()
        reader.load().item.body = "mutated"
        self.assertTrue(reader.load() == approved)
        writer.retain(approved)
        with self.assertRaisesRegex(ApprovalStoreError, "read_only"):
            reader.retain(approved)
        with self.assertRaisesRegex(ApprovalStoreError, "approval_conflict"):
            writer.retain(replace(approved, item=replace(approved.item, body="different")))
        self.assertEqual(reader.recover(), ClaimRecovery("delivered", False, "receipt"))
        self.assertTrue(self.path.read_bytes() == initial)

    def test_trusted_parent_alias_is_stable_but_leaf_redirects_are_rejected(self):
        alias = self.root / "linked-parent"
        alias.symlink_to(self.root.resolve(), target_is_directory=True)
        private, delivery = handoff_paths(alias)
        self.assertEqual(handoff_paths(self.root), (private, delivery))
        store = ApprovalStore.create(private, delivery=delivery, source_grant=self.grant)
        sender = session(delivery, retain_approval=store.retain)
        self.assertTrue(sender.call("submit_reply", read_reply(sender))["allowed"])
        root = self.root.resolve()
        reader = ApprovalStore.reopen(root / "private", delivery=root / "delivery")
        self.assertEqual(reader.recover(), ClaimRecovery("delivered", False, "receipt"))
        for leaf in ("private", "delivery"):
            with self.subTest(leaf=leaf):
                leaf_path, moved = root / leaf, root / (leaf + "-old")
                leaf_path.rename(moved)
                leaf_path.symlink_to(moved, target_is_directory=True)
                with self.assertRaises(ApprovalStoreError):
                    ApprovalStore.reopen(root / "private", delivery=root / "delivery")
                leaf_path.unlink()
                moved.rename(leaf_path)

    def test_no_reuse_or_relocation(self):
        self.create()
        with self.assertRaisesRegex(ApprovalStoreError, "store_exists"):
            self.create()
        with self.assertRaisesRegex(ApprovalStoreError, "missing_approval"):
            self.reopen().recover()
        with self.assertRaisesRegex(ApprovalStoreError, "wrong_store"):
            ApprovalStore.reopen(self.private, delivery=self.root / "other")
        copy = self.root / "another"
        shutil.copytree(self.private, copy)
        with self.assertRaisesRegex(ApprovalStoreError, "wrong_store"):
            ApprovalStore.reopen(copy, delivery=self.delivery)
        for target in (copy, copy / "nested", self.delivery):
            if target == self.delivery:
                target.mkdir()
            with self.assertRaisesRegex(ApprovalStoreError, "delivery_already_exists"):
                ApprovalStore.create(copy, delivery=target, source_grant=self.grant)

    def test_private_files_links_and_sidecars(self):
        self.submit()
        for path, mode, original in ((self.private, 0o750, 0o700), (self.path, 0o640, 0o600)):
            path.chmod(mode)
            with self.assertRaisesRegex(ApprovalStoreError, "unsafe_permissions"):
                self.reopen()
            path.chmod(original)
        backup = self.root / "backup"
        os.link(self.path, backup)
        with self.assertRaisesRegex(ApprovalStoreError, "unsafe_permissions"):
            self.reopen()
        self.path.unlink()
        self.path.symlink_to(backup)
        with self.assertRaisesRegex(ApprovalStoreError, "unsafe_permissions"):
            self.reopen()
        self.path.unlink()
        backup.rename(self.path)
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = self.path.with_name(self.path.name + suffix)
            sidecar.touch()
            with self.assertRaisesRegex(ApprovalStoreError, "unfinished_store"):
                self.reopen()
            self.assertTrue(sidecar.exists())
            sidecar.unlink()

    def test_read_only_restart_cannot_create_journal_files(self):
        self.submit()
        with connection(self.path, mode="rw") as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        initial = self.path.read_bytes()
        self.assertEqual(list(self.private.iterdir()), [self.path])
        with self.assertRaisesRegex(ApprovalStoreError, "unsupported_journal"):
            self.reopen()
        self.assertEqual(list(self.private.iterdir()), [self.path])
        self.assertTrue(self.path.read_bytes() == initial)

    def test_unfinished_writer_blocks_reads_until_rollback(self):
        self.submit()
        reader = self.reopen()
        with connection(self.path, mode="rw") as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE handoff SET witness='in progress'")
            with self.assertRaisesRegex(ApprovalStoreError, "unfinished_store"):
                reader.recover()
            self.assertTrue(db.in_transaction)
            db.rollback()
        self.assertEqual(reader.recover().state, "delivered")

    def test_missing_file_never_recreated(self):
        self.submit()
        reader = self.reopen()
        for path in (self.delivery / "queue.sqlite", self.delivery / "recipient.sqlite", self.path):
            moved = path.with_suffix(".offline")
            path.rename(moved)
            with self.subTest(file=path.name), self.assertRaises(ApprovalStoreError):
                reader.recover()
            self.assertFalse(path.exists())
            moved.rename(path)
        self.assertEqual(reader.recover().state, "delivered")

    def test_damaged_or_unsupported_approval_is_never_filled_in(self):
        self.submit()
        with connection(self.path, mode="ro") as db:
            original, binding = db.execute("SELECT document,binding FROM handoff").fetchone()
        data = json.loads(original)
        del data["item"]["attempts"]
        missing = json.dumps(data, sort_keys=True, separators=(",", ":"))
        for text, witness in (
            (original, "damaged"),
            ("{}", _digest(binding, "{}")),
            (missing, _digest(binding, missing)),
            (b"invalid", "damaged"),
        ):
            with connection(self.path, mode="rw") as db:
                db.execute("UPDATE handoff SET document=?, witness=?", (text, witness))
            with self.assertRaisesRegex(ApprovalStoreError, "invalid_approval"):
                self.reopen().recover()
        with connection(self.path, mode="rw") as db:
            db.execute("ALTER TABLE handoff RENAME COLUMN document TO retired")
        with self.assertRaises(ApprovalStoreError):
            self.reopen().recover()

    def test_only_its_own_staged_operation_can_win_a_race(self):
        other = session(self.root / "other")
        self.assertTrue(other.call("submit_reply", read_reply(other))["allowed"])
        store = self.create()
        barrier = Barrier(2, timeout=10)

        def write(approval):
            barrier.wait()
            store.retain(approval)

        def retain(original):
            with ThreadPoolExecutor(2) as pool:
                wrong = pool.submit(write, other.approval)
                own = pool.submit(write, original)
                with self.assertRaisesRegex(ApprovalStoreError, "wrong_delivery|approval_conflict"):
                    wrong.result(timeout=15)
                own.result(timeout=15)

        sender = session(self.delivery, retain_approval=retain)
        self.assertTrue(sender.call("submit_reply", read_reply(sender))["allowed"])
        self.assertTrue(self.reopen().load() == sender.approval)

    def assert_blocked(self, store):
        sender = session(self.delivery, retain_approval=store.retain)
        with patch.object(GuardedReceiver, "deliver") as send:
            reply = sender.call("submit_reply", read_reply(sender))
            self.assertEqual(reply["reason"], "business_rejected:ApprovalRetentionError")
            send.assert_not_called()
        self.assertTrue(
            sender.admin.receiver(sender.approval.permit).authorize(sender.approval.item)
        )
        self.assertEqual(row(sender.sender.queue)["state"], "awaiting_permit")
        self.assertFalse(_sender(self.delivery)["sender_bindings"])
        self.assertFalse(_recipient(self.delivery)["closure_enrollment"])
        with self.assertRaisesRegex(ApprovalStoreError, "missing_approval"):
            self.reopen().load()

    def test_wrong_grant_version_blocks_before_binding(self):
        self.assert_blocked(self.create(replace(self.grant, version=2)))

    def test_corruption_during_save_rolls_back_and_blocks_binding(self):
        store = self.create()
        with connection(self.path, mode="rw") as db:
            db.execute("""
                CREATE TRIGGER fault AFTER UPDATE ON handoff
                BEGIN UPDATE handoff SET witness='damaged'; END
            """)
        self.assert_blocked(store)

    def test_missing_recipient_evidence_rolls_back_expiry(self):
        (self.root / "synthetic-study").touch()
        _child(self.root, "after_commit")
        private, delivery = handoff_paths(self.root)
        with connection(delivery / "recipient.sqlite", mode="rw") as db:
            self.assertEqual(db.execute("DELETE FROM closure_acceptance").rowcount, 1)
        queue, ledger = _sender(delivery), _recipient(delivery)
        reader = ApprovalStore.reopen(private, delivery=delivery)
        with self.assertRaises(ClosureConflict):
            reader.recover()
        self.assertTrue(queue == _sender(delivery) and ledger == _recipient(delivery))

    def test_fresh_process_experiment(self):
        report = generate()
        self.assertEqual(report, json.loads(SNAPSHOT.read_bytes()))
        cases = report["cases"]
        for case in (
            "before_save",
            "during_save",
            "after_save",
            "after_enroll",
            "after_bind",
            "lost",
            "unsafe",
            "mismatch",
        ):
            self.assertEqual(cases[case]["state"], "review")
            self.assertFalse(cases[case]["expired"])
        self.assertEqual(cases["active"]["state"], "claimed")
        self.assertEqual(cases["after_claim"]["state"], "delivery_unknown")
        self.assertTrue(cases["after_commit"]["expired"])
        self.assertEqual(cases["source_expired"]["new_read"], "grant_expired")
        self.assertEqual(cases["source_expired"]["evidence"], "receipt")
        self.assertEqual(cases["superseded"]["state"], "not_delivered")
        self.assertEqual(cases["superseded"]["original_rows"], 0)
        self.assertEqual(cases["concurrent"]["writes"], 1)
        self.assertNotRegex(json.dumps(report), r"[0-9a-f]{32}|sqlite|internal-case|T-104|/")
