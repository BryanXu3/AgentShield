"""Optional integration checks. Every session uses a real MCP stdio subprocess."""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from research.ticket_delivery.mcp_handoff.gateway import STATUS, SUBMISSION
from research.ticket_delivery.mcp_handoff.run import FIELDS, SNAPSHOT, _session, generate
from research.ticket_delivery.run import _recipient, _sender


class SessionComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = asyncio.run(generate())
        cls.cases = cls.report["cases"]

    def test_snapshot_and_disclosure(self):
        self.assertEqual(self.report, json.loads(SNAPSHOT.read_bytes()))
        summary = self.report["summary"]
        self.assertEqual(summary["sessions"], summary["closed"])
        self.assertEqual(summary["sessions"], 2 * len(self.cases))
        self.assertEqual(summary["calls"], sum(row["calls"] for row in self.cases.values()))
        self.assertNotRegex(
            json.dumps(self.report, ensure_ascii=False),
            r"[0-9a-f]{32}|sqlite|internal-case|T-104|/|C-000|user-104|agent-104|退款|扣款",
        )

    def test_three_lost_responses_do_not_have_one_meaning(self):
        controls = {
            "after_claim": ("claimed", "delivery_unknown", "pending", True, 0),
            "after_commit": ("claimed", "delivered", "receipt", True, 1),
            "before_response": ("delivered", "delivered", "receipt", False, 1),
        }
        for name, expected in controls.items():
            case = self.cases[name]
            self.assertEqual(case["submit"], "connection_closed")
            self.assertNotIn("retry", case)
            self.assertEqual(
                tuple(case[key] for key in ("initial", "cold", "evidence", "expired", "effects")),
                expected,
            )

    def test_two_binding_failures_at_different_stages(self):
        refresh = self.cases["refresh_mismatch"]
        reply = self.cases["reply_mismatch"]
        self.assertEqual(refresh["refresh"], "tool_return_binding_mismatch")
        self.assertEqual(refresh["stale_submit"], "missing_evidence")
        self.assertEqual(refresh["corrected_read"], "projection_read")
        self.assertEqual(refresh["submit"], "replied")
        self.assertEqual(reply["submit"], "tool_return_binding_mismatch")
        self.assertEqual(reply["reread"], "replied")
        self.assertEqual(reply["cold"], "delivered")
        self.assertEqual(reply["effects"], 1)

    def test_no_issuance_before_authorized_reads_or_with_extra_arguments(self):
        for name in ("wrong_subject", "over_scope", "extra_arguments"):
            case = self.cases[name]
            self.assertEqual(
                (case["effects"], case["initial"], case["cold"]), (0, "absent", "review")
            )
        self.assertEqual(self.cases["wrong_subject"]["read"], "grant_subject_mismatch")
        self.assertEqual(self.cases["over_scope"]["refresh"], "field_out_of_scope")
        self.assertEqual(self.cases["over_scope"]["submit"], "missing_evidence")
        self.assertEqual(self.cases["extra_arguments"]["rejected_fields"], 6)
        self.assertEqual(
            {name: list(schema) for name, schema in SUBMISSION.items()},
            {
                "get_ticket": [],
                "query_customer": ["fields"],
                "search_policy": [],
                "submit_reply": ["action"],
            },
        )
        self.assertEqual(STATUS, {"delivery_status": {}})

    def test_live_reads_and_historical_receipts_are_independent(self):
        normal, revoked, lost = (self.cases[key] for key in ("normal", "revoked", "lost_approval"))
        self.assertEqual(normal["retry"], "ticket_evidence_mismatch")
        self.assertEqual(normal["reread"], "replied")
        self.assertEqual(revoked["reread"], "grant_missing_or_revoked")
        self.assertEqual(revoked["retry"], "grant_missing_or_revoked")
        self.assertEqual(revoked["cold"], "delivered")
        self.assertEqual((lost["submit"], lost["cold"], lost["effects"]), ("replied", "review", 1))


class AdditionalControls(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "synthetic-study").write_text("normal")
        self.cost = Counter()

    async def test_unauthorized_action_and_wrong_argument_types(self):
        async with _session(self.root, "sender", self.cost) as call:
            self.assertEqual(await call("get_ticket"), "open")
            self.assertEqual(await call("query_customer", fields="segment"), "invalid_arguments")
            self.assertEqual(await call("query_customer", fields=FIELDS), "projection_read")
            self.assertEqual(await call("search_policy"), "policy_read")
            self.assertEqual(await call("submit_reply", action=True), "invalid_arguments")
            self.assertEqual(await call("submit_reply", action="refunded"), "refund_unproven")
            self.assertEqual(await call("delivery_status"), "tool_unavailable")
        self.assertFalse(any(_sender(self.root / "delivery").values()))
        self.assertFalse(any(_recipient(self.root / "delivery").values()))

    async def test_observer_snapshot_is_not_live_revalidation(self):
        async with _session(self.root, "sender", self.cost) as call:
            await call("get_ticket")
            await call("query_customer", fields=FIELDS)
            await call("search_policy")
            self.assertEqual(await call("submit_reply", action="review"), "replied")
        async with _session(self.root, "observer", self.cost) as call:
            first = await call("delivery_status")
            self.assertEqual(first["code"], "delivered")
            (self.root / "private" / "approval.sqlite").unlink()
            self.assertEqual(await call("delivery_status"), first)
        async with _session(self.root, "observer", self.cost) as call:
            self.assertEqual((await call("delivery_status"))["code"], "review")
        self.assertFalse((self.root / "private" / "approval.sqlite").exists())
        self.assertEqual((self.root / "events").read_bytes().count(b"D"), 1)


if __name__ == "__main__":
    unittest.main()
