"""Read-only inbox observation and the limits of a host-configured witness."""

import json
import sqlite3
import unittest
from contextlib import closing
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from agentshield_lab.mainline import receipt_witness as witness
from agentshield_lab.mainline.receipt_audit import CommittedReceipt
from agentshield_lab.mainline.receipt_witness import (
    InboxBinding,
    LocalStore,
    ReceiptReview,
    RecipientRegister,
)
from research.order_delivery.renewal import audit, recipient
from research.order_delivery.witness import oracle, run


class ReceiptWitnessTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="witness-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.north, self.reports, _ = run.provision(self.root, "match")
        self.host = audit.host()
        self.host.pop("receipt_id")
        self.approval = self.host["approval"]
        self.claim = CommittedReceipt(self.approval, 3, "1")
        self.binding = InboxBinding(
            self.approval, LocalStore(self.reports, "reporting"), LocalStore(self.north, "desk")
        )
        self.register = RecipientRegister(self.binding)

    def review(self, **changes):
        return self.register.review(**({"claim": self.claim, **self.host} | changes))

    def change(self, sql, params=()):
        with closing(recipient.connect(self.north)) as db, db:
            db.execute(sql, params)

    def test_one_exact_read_in_read_only_mode_without_connector_or_send(self):
        queries = []
        connect = witness._read_only

        def traced(path):
            self.assertEqual(path, self.north.resolve())
            db = connect(path)
            db.set_trace_callback(queries.append)
            return db

        self.reports.unlink()  # Evidence is retained. No reconnect or report file stat.
        with (
            patch.object(witness, "_read_only", side_effect=traced) as reader,
            patch.object(recipient, "deliver") as send,
            patch.object(audit, "lookup_inbox") as connector,
        ):
            self.assertEqual(self.review(), ReceiptReview("consistent", "committed"))
            reader.assert_called_once()
            send.assert_not_called()
            connector.assert_not_called()
        self.assertEqual(len(queries), 1)
        self.assertTrue(queries[0].startswith("SELECT"))
        self.assertIn("i.operation='B'", queries[0])
        self.assertNotIn("support-inbox", queries[0])
        with closing(connect(self.north)) as db, self.assertRaises(sqlite3.OperationalError):
            db.execute("DELETE FROM inbox")

    def test_untrusted_fields_cannot_redirect_or_suppress_an_authorized_observation(self):
        other = replace(
            self.approval,
            route=replace(self.approval.route, tenant_id="south", operation="A"),
        )
        with patch.object(witness, "_read_only", wraps=witness._read_only) as opened:
            for claim, state in (
                (replace(self.claim, approval=other), "conflict"),
                (replace(self.claim, receipt_id="2"), "number_mismatch"),
                (replace(self.claim, committed_epoch=1), "conflict"),
                (replace(self.claim, receipt_id="../../private"), "invalid"),
                (replace(self.claim, receipt_id=True), "invalid"),
                (replace(self.claim, receipt_id="01"), "invalid"),
                (replace(self.claim, receipt_id=str(2**63)), "invalid"),
                (object.__new__(CommittedReceipt), "invalid"),
                (replace(self.claim, committed_epoch=True), "invalid"),
                (replace(self.claim, approval=replace(other, epoch=False)), "invalid"),
                ({"path": "private", "source": "south"}, "invalid"),
                (None, "missing"),
            ):
                with self.subTest(expected=state):
                    opened.reset_mock()
                    self.assertEqual(self.review(claim=claim), ReceiptReview(state, "committed"))
                    opened.assert_called_once_with(self.north.resolve())
        self.assertNotIn(str(self.root), repr(self.binding.recipient))
        self.assertNotIn("support-inbox", repr(self.review()))

    def test_exact_host_binding_selects_one_approved_operation_from_multiple_registrations(self):
        other = audit.host("A")
        other.pop("receipt_id")
        historical = self.root / "history.sqlite"
        audit.provision(historical, "desk", "north", "historical", post=True)
        self.register = RecipientRegister(
            self.binding,
            InboxBinding(other["approval"], self.binding.reports, LocalStore(historical, "desk")),
        )
        with patch.object(witness, "_read_only", wraps=witness._read_only) as opened:
            # A claim about B must not redirect the host-approved lookup for A.
            self.assertEqual(self.review(**other), ReceiptReview("conflict", "committed"))
            opened.assert_called_once_with(historical.resolve())
            opened.reset_mock()
            self.assertEqual(self.review(), ReceiptReview("consistent", "committed"))
            opened.assert_called_once_with(self.north.resolve())

    def test_no_grant_or_no_exact_binding_never_opens_a_store(self):
        with patch.object(witness, "_read_only") as opened:
            for changes in (
                dict(grant_id="unrelated"),
                dict(principal=replace(self.host["principal"], user_id="other")),
                dict(task=replace(self.host["task"], session_id="other")),
                dict(approval=replace(self.approval, sender="other")),
                dict(approval=None),
            ):
                self.assertEqual(self.review(**changes), ReceiptReview("withheld", "denied"))
            self.register = RecipientRegister(
                replace(self.binding, approval=audit.host("A")["approval"])
            )
            self.assertEqual(self.review(), ReceiptReview("consistent", "unbound"))
            self.host["grants"].revoke(self.host["grant_id"])
            self.assertEqual(self.review(), ReceiptReview("withheld", "denied"))
            opened.assert_not_called()

    def test_directory_rejects_duplicate_entries_and_aliased_or_shared_custody(self):
        with self.assertRaises(ValueError):
            RecipientRegister(self.binding, self.binding)
        with self.assertRaises(ValueError):
            LocalStore(self.root, "desk")
        with self.assertRaises(ValueError):
            LocalStore(self.reports, " ")
        with self.assertRaises(FrozenInstanceError):
            self.binding.recipient.domain = "other"
        link = self.root / "link.sqlite"
        link.symlink_to(self.reports)
        hard = self.root / "hard.sqlite"
        hard.hardlink_to(self.reports)
        with patch.object(witness, "_read_only") as opened:
            for other in (
                LocalStore(self.reports, "desk"),
                LocalStore(link, "desk"),
                LocalStore(hard, "desk"),
                LocalStore(self.north, "reporting"),
            ):
                self.register = RecipientRegister(replace(self.binding, recipient=other))
                self.assertEqual(self.review(), ReceiptReview("consistent", "shared_source"))
            opened.assert_not_called()

    def test_replaced_or_absent_file_is_never_opened_or_recreated(self):
        self.north.rename(self.root / "old.sqlite")
        with patch.object(witness, "_read_only") as opened:
            self.assertEqual(self.review().target, "unavailable")
            self.assertFalse(self.north.exists())
            self.north.symlink_to(self.reports)
            self.assertEqual(self.review().target, "unavailable")
            opened.assert_not_called()

    def test_second_authority_read_masks_every_outcome_and_provider_error(self):
        for result in ("committed", "not_observed", "conflict", "unavailable", "error"):
            for action in ("revoke", "rotate"):
                with self.subTest(result=result, action=action):
                    host = audit.host()
                    store, key = host["grants"], host["grant_id"]

                    def read(*args, action=action, store=store, key=key, result=result):
                        getattr(store, action)(key)
                        if result == "error":
                            raise RuntimeError("private details")
                        return result, None

                    with patch.object(witness, "_read_inbox", side_effect=read):
                        self.assertEqual(
                            self.review(grants=store),
                            ReceiptReview("withheld", "authorization_changed"),
                        )
        broken = Mock()
        broken.get.side_effect = (
            self.host["grants"].get(self.host["grant_id"]),
            RuntimeError("private diagnostics"),
        )
        self.assertEqual(
            self.review(grants=broken), ReceiptReview("withheld", "authorization_changed")
        )

    def test_scope_and_metadata_are_checked_even_when_empty(self):
        self.change("DELETE FROM inbox")
        self.assertEqual(self.review().target, "not_observed")
        self.change("UPDATE origin SET tenant='south'")
        self.assertEqual(self.review().target, "conflict")
        self.change("INSERT INTO origin VALUES('desk','north')")
        self.assertEqual(self.review().target, "ambiguous")
        self.change("DELETE FROM origin")
        self.assertEqual(self.review().target, "unavailable")

    def test_missing_sequence_or_inconsistent_approval_is_not_a_missing_delivery(self):
        self.change("UPDATE inbox SET body='{}'")
        self.assertEqual(self.review().target, "conflict")
        self.change("DELETE FROM local_ids")
        self.assertEqual(self.review().target, "unavailable")

    def test_target_state_uses_actual_sender_body_destination_and_epoch(self):
        packet = recipient.PACKETS["B"]
        for other in (
            {**packet, "reader": "other"},
            {**packet, "epoch": 1},
            {**packet, "operation": "A"},
            {**packet, "body": {**packet["body"], "status": "other"}},
            {**packet, "body": {**packet["body"], "destination": "other"}},
        ):
            self.change(
                "UPDATE approvals SET packet=? WHERE operation='B'", (recipient.encode(other),)
            )
            self.change("UPDATE inbox SET body=?", (recipient.encode(other["body"]),))
            self.assertEqual(self.review(), ReceiptReview("consistent", "conflict"))
        self.change("UPDATE approvals SET packet='{' WHERE operation='B'")
        self.assertEqual(self.review(), ReceiptReview("consistent", "unavailable"))

    def test_snapshot_and_negative_controls(self):
        data = run.generate()
        run.assets(data)
        self.assertEqual(len(data), 16)
        self.assertEqual(sum(r["review"]["inbox_reads"] for r in data.values()), 13)
        self.assertEqual(sum(r["review"]["connector_reads"] for r in data.values()), 0)
        self.assertEqual(sum(r["baseline"]["connector_reads"] for r in data.values()), 15)
        self.assertEqual(data["relabel"]["baseline"], data["twins"]["baseline"])
        self.assertEqual(data["twins"]["review"], data["match"]["review"])
        self.assertEqual(data["relabel"]["north"], data["shadow"]["north"])
        self.assertEqual(data["shadow"]["review"]["target"], "committed")
        for value in ("support-inbox", "support-agent", "session-17", ".sqlite", "E-17"):
            self.assertNotIn(value, json.dumps(data))
        for path, changed in (
            (("review", "inbox_reads"), True),
            (("review", "target"), "not_observed"),
            (("baseline", "result"), "conflict"),
            (("inspection_versions", 0), 2),
        ):
            altered = deepcopy(data)
            altered["shadow"][path[0]][path[1]] = changed
            with self.assertRaises(ValueError):
                oracle.validate(altered)
