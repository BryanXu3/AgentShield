"""Read access is distinct from delivery. Never release an unbound receipt or raw data."""

import json
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.receipt_audit import CommittedReceipt, audit_receipt, receipt_resource
from research.order_delivery.renewal import audit, oracle


class ReceiptAuditTests(unittest.TestCase):
    def setUp(self):
        self.host = audit.host()
        self.approval = self.host["approval"]
        self.grant = self.host["grants"].get(self.host["grant_id"])
        self.row = CommittedReceipt(self.approval, 3, "1")
        self.lookup = Mock(return_value=(self.row,))

    def run_check(self, **changes):
        return audit_receipt(**(self.host | changes), lookup=self.lookup)

    def test_only_the_exact_route_is_sent_and_only_a_status_is_returned(self):
        self.assertEqual(self.run_check(), "verified")
        self.lookup.assert_called_once_with(self.approval.route)
        self.assertNotIn("support-inbox", repr(self.row))
        self.assertNotIn("support-inbox", receipt_resource(self.approval))

    def test_unbound_or_invalid_grants_never_reach_the_connector(self):
        for change in (
            dict(tenant_id="south"),
            dict(grant_id="another"),
            dict(actions=("submit_reply",)),
            dict(actions="inspect_receipt"),
            dict(fields=()),
            dict(version=True),
            dict(subject_user_id="other"),
            dict(subject_agent_id="other"),
            dict(task_id="other"),
            dict(session_id="other"),
            dict(purpose="support"),
            dict(expires_at=datetime.now(UTC) - timedelta(minutes=1)),
            dict(expires_at=datetime.now().replace(tzinfo=None)),
            dict(resources=("B",)),
        ):
            with self.subTest(change=change):
                store = GrantStore()
                store.issue(replace(self.grant, **change))
                self.assertEqual(self.run_check(grants=store), "denied")
        store = Mock()
        store.get.side_effect = RuntimeError("private diagnostics")
        self.assertEqual(self.run_check(grants=store), "denied")
        self.assertEqual(self.run_check(receipt_id=" "), "denied")
        self.lookup.assert_not_called()

    def test_every_approval_component_is_checked_at_entry_and_against_actual_origin(self):
        a = self.approval
        for other in (
            *(
                replace(a, route=replace(a.route, **{key: "other"}))
                for key in ("connector", "tenant_id", "destination", "operation")
            ),
            replace(a, sender="other"),
            replace(a, epoch=1),
            replace(a, body_digest="0" * 64),
        ):
            with self.subTest(resource=receipt_resource(other)):
                self.assertNotEqual(receipt_resource(other), receipt_resource(a))
                self.lookup.reset_mock()
                self.assertEqual(self.run_check(approval=other), "denied")
                self.lookup.assert_not_called()
                self.lookup.return_value = (replace(self.row, approval=other),)
                self.assertEqual(self.run_check(), "conflict")
        for key, value in (("committed_epoch", 1), ("receipt_id", "2")):
            self.lookup.return_value = (replace(self.row, **{key: value}),)
            self.assertEqual(self.run_check(), "conflict")

    def test_missing_ambiguous_and_malformed_evidence_never_confirms_delivery(self):
        for rows, status in (
            ((), "not_observed"),
            ((self.row, self.row), "ambiguous"),
            (None, "unavailable"),
            ([self.row], "unavailable"),
            (("private field",), "unavailable"),
            ((replace(self.row, receipt_id=True),), "unavailable"),
            ((replace(self.row, committed_epoch=3.0),), "unavailable"),
            ((replace(self.row, approval=replace(self.approval, epoch=True)),), "unavailable"),
        ):
            self.lookup.return_value = rows
            self.assertEqual(self.run_check(), status)
        self.lookup.side_effect = RuntimeError("private diagnostics")
        self.assertEqual(self.run_check(), "unavailable")
        for bad in (
            None,
            replace(self.approval, epoch=True),
            replace(self.approval, body_digest="x"),
        ):
            with self.assertRaises(ValueError):
                receipt_resource(bad)
            self.assertEqual(self.run_check(approval=bad), "denied")

    def test_revoke_or_change_during_lookup_masks_success_absence_and_errors(self):
        for action in ("rotate", "revoke"):
            for result in ("ok", "empty", "timeout"):
                host = audit.host()

                def fetch(route, action=action, result=result, host=host):
                    getattr(host["grants"], action)(host["grant_id"])
                    if result == "timeout":
                        raise TimeoutError("private")
                    return (self.row,) if result == "ok" else ()

                self.assertEqual(audit_receipt(**host, lookup=fetch), "authorization_changed")

    def test_snapshots_and_deliberately_relabelled_failure(self):
        data = audit.generate()
        audit.assets(data)
        self.assertEqual(len(data), 10)
        self.assertEqual(data["relabel"]["audit"], "verified")
        self.assertEqual(data["relabel"]["target_rows"], 0)
        self.assertEqual(data["revoked"]["lookups"], 0)
        self.assertEqual(data["rotated"]["inspection_versions"], [1, 2])
        self.assertEqual(data["tenant"]["reported"], ["desk/south"])
        self.assertEqual(data["relabel"]["reported"], ["desk/north"])
        self.assertNotIn("support-inbox", json.dumps(data))
        for key, value in (("lookups", True), ("target_rows", 1), ("audit", "verified")):
            altered = deepcopy(data)
            altered["tenant"][key] = value
            with self.assertRaises(ValueError):
                oracle.validate_audits(altered)
