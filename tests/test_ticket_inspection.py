"""Stopped, single-operation SQLite snapshots. No live service or transport required."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import unittest
from contextlib import ExitStack
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agentshield_lab.mainline.commit_guard import CommitGuard, GuardedReceiver
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.durable_outbox import DurableOutbox, connection
from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.receipt_closure import ReceiptClosure
from agentshield_lab.mainline.sender_resolution import SenderResolution
from agentshield_lab.mainline.ticket_delivery import TicketDelivery
from agentshield_lab.mainline.ticket_inspection import Inspection, inspect_ticket
from research.ticket_delivery.inspection.run import SNAPSHOT, generate, make_fixture, snapshot
from research.ticket_delivery.worker import read_reply

REVIEW = Inspection("review", "unknown", "unknown", "manual_review")


class InspectionTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.folder = self.root / "case #1?"
        self.principal, self.task, self.grant = t104_contracts()

    def session(self, folder):
        store = GrantStore()
        store.issue(self.grant)
        return TicketDelivery(folder, self.principal, self.task, store, self.grant.grant_id)

    def inspect(self, folder=None, **kwargs):
        folder = folder or self.folder
        before = snapshot(folder)
        result = inspect_ticket(folder, source_grant=self.grant, **kwargs)
        self.assertEqual(before, snapshot(folder))
        return result

    def test_interrupted_and_normal_processes_match_the_public_codes(self):
        report = generate()
        self.assertEqual((json.dumps(report, indent=2) + "\n").encode(), SNAPSHOT.read_bytes())
        cases = report["cases"]
        self.assertEqual(
            [
                cases[point]["stage"]
                for point in ("after_stage", "after_issue", "after_enroll", "after_bind")
            ],
            ["staged", "issued", "enrolled", "bound"],
        )
        self.assertEqual(cases["after_claim"]["stage"], cases["after_commit"]["stage"])
        self.assertEqual(cases["after_claim"]["evidence"], "pending")
        self.assertEqual(cases["after_commit"]["evidence"], "receipt")
        self.assertEqual(cases["after_commit"]["advice"], "review_lease")
        self.assertEqual(cases["same_key_other_operation"], asdict(REVIEW))
        self.assertEqual(cases["missing_file"], asdict(REVIEW))
        self.assertEqual(cases["revoked_at_claim"]["advice"], "review_live_permit")
        self.assertEqual(cases["reissued"]["advice"], "preserve_successor")
        self.assertEqual(cases["closed"]["evidence"], "revoked")
        self.assertEqual(cases["normal"]["evidence"], "receipt")

    def test_sqlite_connections_are_immutable_and_no_service_constructor_runs(self):
        make_fixture(self.folder, "closed")
        native = sqlite3.connect
        connections, forbidden = [], []

        def authorize(action, *details):
            if action in {
                sqlite3.SQLITE_SELECT,
                sqlite3.SQLITE_READ,
                sqlite3.SQLITE_FUNCTION,
                sqlite3.SQLITE_PRAGMA,
            }:
                return sqlite3.SQLITE_OK
            forbidden.append(action)
            return sqlite3.SQLITE_DENY

        def open_readonly(database, **kwargs):
            self.assertTrue(database.endswith("?mode=ro&immutable=1") and kwargs["uri"])
            db = native(database, **kwargs)
            connections.append(database)
            db.set_authorizer(authorize)
            return db

        with ExitStack() as stack:
            stack.enter_context(patch.object(sqlite3, "connect", open_readonly))
            for cls in (DurableOutbox, CommitGuard, ReceiptClosure, SenderResolution):
                stack.enter_context(patch.object(cls, "__init__", side_effect=AssertionError))
            stack.enter_context(
                patch.object(GuardedReceiver, "deliver", side_effect=AssertionError)
            )
            self.assertEqual(self.inspect().stage, "not_delivered")
        self.assertEqual(len(connections), 2)
        self.assertEqual(forbidden, [])

    def test_no_new_proof_when_revocation_was_the_last_commit(self):
        make_fixture(self.folder, "after_revoke")
        with patch.object(ReceiptClosure, "_proof", side_effect=AssertionError):
            self.assertEqual(
                self.inspect(),
                Inspection("delivery_unknown", "retired", "none", "check_retirement"),
            )

    def test_source_context_copy_path_and_independent_approval(self):
        pep = self.session(self.folder)
        self.assertEqual(self.inspect().stage, "empty")
        self.assertTrue(pep.call("submit_reply", read_reply(pep))["allowed"])
        other = self.session(self.root / "second")
        self.assertTrue(other.call("submit_reply", read_reply(other))["allowed"])
        self.assertEqual(self.inspect(expected=other.approval), REVIEW)
        self.assertEqual(self.inspect(expected=pep.approval).stage, "delivered")
        copy = self.root / "copy"
        self.folder.rename(copy)
        self.assertEqual(self.inspect(copy), REVIEW)
        self.assertEqual(self.inspect(copy, original_directory=self.folder).stage, "delivered")
        self.grant = replace(self.grant, version=2)
        self.assertEqual(self.inspect(copy, original_directory=self.folder), REVIEW)

    def test_replacement_before_binding_needs_the_original_approval(self):
        pep = self.session(self.folder)
        with patch.object(pep.sender, "bind", side_effect=OSError):
            self.assertFalse(pep.call("submit_reply", read_reply(pep))["allowed"])
        first = pep.approval
        self.assertEqual(self.inspect(expected=first).stage, "issued")
        self.assertTrue(pep.admin.revoke(first.permit))
        pep.admin.issue(
            first.permit.tenant, first.permit.grant_id, first.item, previous=first.permit
        )
        self.assertEqual(self.inspect(), REVIEW)
        result = self.inspect(expected=first)
        self.assertEqual(
            result, Inspection("issued", "successor_active", "none", "preserve_successor")
        )

    def test_missing_damaged_and_unstable_files_are_never_initialized(self):
        self.assertEqual(inspect_ticket(self.folder, source_grant=self.grant), REVIEW)
        self.assertFalse(self.folder.exists())
        make_fixture(self.folder, "normal")
        queue = self.folder / "queue.sqlite"
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = queue.with_name(queue.name + suffix)
            sidecar.touch()
            self.assertEqual(self.inspect(), REVIEW)
            sidecar.unlink()
        queue.write_bytes(b"not a database")
        self.assertEqual(self.inspect(), REVIEW)
        queue.unlink()
        self.assertEqual(self.inspect(), REVIEW)
        self.assertFalse(queue.exists())

    def test_conflicting_evidence_never_promotes_a_queue_result(self):
        make_fixture(self.folder, "normal")
        for number, (database, change) in enumerate(
            (
                ("queue", "UPDATE deliveries SET state='unexpected'"),
                ("queue", "UPDATE deliveries SET receipt=lower(hex(randomblob(16)))"),
                ("queue", "UPDATE sender_bindings SET issuance='different'"),
                ("queue", "UPDATE deliveries SET body='different'"),
                ("recipient", "UPDATE guard_authority SET body='different'"),
                ("recipient", "DELETE FROM closure_acceptance"),
                ("recipient", "DELETE FROM guard_receipts"),
                ("recipient", "DELETE FROM closure_enrollment"),
                ("recipient", "UPDATE guard_inbox SET item_id='different'"),
            )
        ):
            with self.subTest(change=change):
                copy = self.root / str(number)
                shutil.copytree(self.folder, copy)
                with connection(copy / f"{database}.sqlite") as db:
                    db.execute(change)
                self.assertEqual(self.inspect(copy, original_directory=self.folder), REVIEW)

    def test_lost_retirement_evidence_does_not_recreate_a_terminal_proof(self):
        make_fixture(self.folder, "closed")
        with connection(self.folder / "recipient.sqlite") as db:
            db.execute("UPDATE closure_proofs SET checksum='wrong'")
        self.assertEqual(self.inspect(), REVIEW)
        with connection(self.folder / "recipient.sqlite") as db:
            db.execute("DELETE FROM closure_proofs")
        self.assertEqual(self.inspect(), REVIEW)

    def test_operator_cli_returns_only_codes_even_for_missing_files(self):
        make_fixture(self.folder, "after_issue")
        command = [
            sys.executable,
            "-I",
            "-B",
            "-S",
            str(SNAPSHOT.with_name("run.py")),
            "--inspect",
            str(self.folder),
        ]
        for status in (0, 2):
            expected = asdict(self.inspect())
            before = snapshot(self.folder)
            process = subprocess.run(command, capture_output=True, timeout=15)
            self.assertEqual(process.returncode, status)
            self.assertEqual(process.stderr, b"")
            self.assertEqual(json.loads(process.stdout), expected)
            self.assertEqual(before, snapshot(self.folder))
            if status == 0:
                (self.folder / "recipient.sqlite").unlink()
