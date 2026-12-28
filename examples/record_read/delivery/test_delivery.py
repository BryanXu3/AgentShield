"""Local integration and independent checks of the actual inbox contents."""

from __future__ import annotations

import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from agentshield_lab.mainline import record_read
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.record_selection import RecordSelection
from examples.record_read.delivery.run import SNAPSHOT, Fixture, before_lock, generate
from examples.record_read.run import EXPECTED, REQUEST
from examples.record_read.selection.run import ExpenseSession

STATUS = {"fields": ["status"]}


class Protocol(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.site = Fixture(Path(tmp) / "private.sqlite")
        self.command = self.site.command()

    def receipt(self):
        with connection(self.site.path, mode="ro") as db:
            (row,) = db.execute("SELECT operation, recipient, envelope FROM inbox")
        self.assertEqual(tuple(row)[:2], ("one-review", "review-desk"))
        return json.loads(row["envelope"])

    def test_projection_and_recipient_are_exact_even_if_arguments_change(self):
        fields = ["status"]

        def choose(choices):
            fields.append("amount_cents")
            return choices[0]

        reader = replace(self.site.reader, fetch=RecordSelection(self.site.session.one, choose))
        command = replace(self.command, reader=reader)
        self.assertEqual(command.deliver({"fields": fields}), "committed")
        self.assertEqual(
            self.receipt(),
            {
                "grant": "read-one",
                "version": 1,
                "tenant": "south",
                "source": "expenses",
                "record": "R17",
                "purpose": "expense_review",
                "fields": {"status": "posted"},
            },
        )

    def test_arguments_cannot_route_or_supply_authority(self):
        for extra in ("grant", "operation", "version", "recipient", "row", "tenant"):
            result = self.command.deliver({**REQUEST, extra: "private"})
            self.assertEqual(result, "invalid_arguments")
        self.assertEqual(self.site.session.sql.selects, 0)
        self.assertEqual(self.site.count(), 0)

    def test_no_shortcut_for_session_or_same_version_grant_edits(self):
        bad = replace(self.site.reader.task, session_id="different")
        other = replace(self.command, reader=replace(self.site.reader, task=bad))
        self.assertEqual(other.deliver(REQUEST), "grant_session_mismatch")
        altered = replace(self.site.approval, fields=(*self.site.approval.fields, "memo"))
        with connection(self.site.path, mode="rw") as db:
            db.execute("UPDATE grants SET payload=?", (self.site.admin.encode(altered),))
        self.assertEqual(self.command.deliver(REQUEST), "approval_inactive")
        self.assertEqual(self.site.session.sql.selects, 0)
        self.assertEqual(self.site.count(), 0)

    def test_malformed_approval_cannot_alias_a_grant_or_pollute_a_receipt(self):
        for change in (
            {"version": True},
            {"version": 1.0},
            {"version": 0},
            {"version": -1},
            {"actions": None},
            {"recipients": None},
            {"fields": ["status"]},
            {"resources": (None,)},
            {"expires_at": datetime(2040, 1, 1)},
            {"subject_user_id": ""},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(self.command, approval=replace(self.site.approval, **change))
        self.assertEqual(self.site.count(), 0)
        self.assertEqual(self.site.session.sql.selects, 0)
        self.assertEqual(self.command.deliver(REQUEST), "committed")
        self.assertIs(type(self.receipt()["version"]), int)

    def test_expiry_during_a_repeated_hour_pins_the_issued_offset(self):
        try:
            zone = ZoneInfo("America/New_York")
        except ZoneInfoNotFoundError:
            self.skipTest("Local time zone database unavailable")
        first = datetime(2030, 11, 3, 1, 30, tzinfo=zone)
        self.assertNotEqual(first.utcoffset(), first.replace(fold=1).utcoffset())
        for fold in (0, 1):
            expires = first.replace(fold=fold)
            original = self.site.admin.rotate(self.site.reader.grant_id, expires_at=expires)
            op = replace(self.command, approval=original, operation=f"hour-{fold}")
            other = replace(original, expires_at=first.replace(fold=1 - fold))
            with patch.object(record_read, "_now", return_value=first - timedelta(days=1)):
                self.assertEqual(replace(op, approval=other).deliver(REQUEST), "approval_inactive")
                self.assertEqual(op.deliver(REQUEST), "committed")
                stored = self.site.admin.get(original.grant_id)
                self.assertEqual(replace(op, approval=stored).deliver(REQUEST), "already_committed")
        self.assertEqual(self.site.count(), 2)

    def test_expiry_at_last_authority_check(self):
        expiry = self.site.approval.expires_at
        ticks = [expiry - timedelta(seconds=1)] * 3 + [expiry]
        with patch.object(record_read, "_now", side_effect=ticks):
            self.assertEqual(self.command.deliver(REQUEST), "authorization_changed_during_read")
        self.assertEqual(self.site.count(), 0)

    def test_grant_replacement_does_not_reuse_an_existing_receipt(self):
        self.assertEqual(self.command.deliver(REQUEST), "committed")
        new = self.site.admin.rotate(self.site.reader.grant_id)
        self.assertEqual(self.command.deliver(REQUEST), "approval_inactive")
        self.assertEqual(replace(self.command, approval=new).deliver(REQUEST), "operation_conflict")
        self.assertEqual(self.receipt()["version"], 1)

    def test_second_authorized_recipient_needs_a_different_operation(self):
        approval = self.site.admin.rotate(
            self.site.reader.grant_id, recipients=("review-desk", "second-desk")
        )
        first = replace(self.command, approval=approval)
        second = replace(first, recipient="second-desk")
        self.assertEqual(first.deliver(REQUEST), "committed")
        self.assertEqual(second.deliver(REQUEST), "operation_conflict")
        self.assertEqual(self.receipt()["fields"], EXPECTED)
        self.assertEqual(replace(second, operation="other-review").deliver(REQUEST), "committed")
        self.assertEqual(first.deliver(REQUEST), "already_committed")
        self.assertEqual(self.site.count(), 2)

    def test_reordering_fields_confirms_once_and_changed_source_never_replaces(self):
        self.assertEqual(self.command.deliver(REQUEST), "committed")
        reordered = {"fields": list(reversed(REQUEST["fields"]))}
        self.assertEqual(self.command.deliver(reordered), "already_committed")
        self.site.revise()
        self.assertEqual(self.command.deliver(REQUEST), "projection_changed")
        fresh = RecordSelection(ExpenseSession(self.site.path).one, lambda choices: choices[0])
        cold = replace(self.command, reader=replace(self.site.reader, fetch=fresh))
        self.assertEqual(cold.deliver(REQUEST), "operation_conflict")
        self.assertEqual(self.receipt()["fields"], EXPECTED)

    def test_same_value_different_type_is_a_changed_projection(self):
        def cached(query):
            (actual,) = self.site.session.one(query)
            return (replace(actual, fields={**actual.fields, "amount_cents": 420000.0}),)

        reader = replace(
            self.site.reader, fetch=RecordSelection(cached, lambda choices: choices[0])
        )
        result = replace(self.command, reader=reader).deliver(REQUEST)
        self.assertEqual(result, "projection_changed")
        self.assertEqual(self.site.count(), 0)

    def test_only_projected_values_are_compared(self):
        def change_amount():
            with connection(self.site.path, mode="rw") as db:
                db.execute("UPDATE expense SET amount_cents=10 WHERE tenant='south'")

        self.assertEqual(self.site.command(before_lock(change_amount)).deliver(STATUS), "committed")
        self.assertEqual(self.receipt()["fields"], {"status": "posted"})

    def test_deleted_source_while_selected(self):
        def remove():
            with connection(self.site.path, mode="rw") as db:
                db.execute("DELETE FROM expense WHERE tenant='south'")

        result = self.site.command(before_lock(remove)).deliver(REQUEST)
        self.assertEqual(result, "source_unavailable")
        self.assertEqual(self.site.count(), 0)

    def test_missing_database_is_never_recreated_and_invalid_grant_data_stays_private(self):
        with connection(self.site.path, mode="rw") as db:
            db.execute("UPDATE grants SET payload='private'")
        self.assertEqual(self.command.deliver(REQUEST), "grant_unavailable")
        self.assertEqual(self.site.count(), 0)
        self.site.path.unlink()
        self.assertEqual(self.command.deliver(REQUEST), "unconfirmed")
        self.assertFalse(self.site.path.exists())

    def test_concurrent_conflicting_projections_have_one_winner(self):
        for request in (REQUEST, STATUS):
            self.assertTrue(self.site.reader.read(request)["allowed"])
        concurrent = self.site.command(before_lock(Barrier(2, timeout=10).wait))
        with ThreadPoolExecutor(2) as pool:
            statuses = list(pool.map(concurrent.deliver, (REQUEST, STATUS)))
        self.assertCountEqual(statuses, ["committed", "operation_conflict"])
        winning = (REQUEST, STATUS)[statuses.index("committed")]
        self.assertEqual(self.receipt()["fields"], {k: EXPECTED[k] for k in winning["fields"]})


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = generate()
        cls.cases = cls.report["cases"]

    def test_snapshot_excludes_raw_local_data(self):
        self.assertEqual(self.report, json.loads(SNAPSHOT.read_bytes()))
        for private in ("review-desk", "R17", "420000", "posted", "read-one", "south", "north"):
            self.assertNotIn(private, json.dumps(self.report))

    def test_order_from_committed_events(self):
        for case, order, rows, outcomes in (
            ("split_check", ["revoke", "inbox"], [1], ["committed"]),
            ("revoke_first", ["revoke"], [0], ["approval_inactive"]),
            ("rotate_first", ["rotate"], [0], ["approval_inactive"]),
            ("commit_first", ["inbox", "revoke"], [1, 1], ["committed", "approval_inactive"]),
        ):
            result = self.cases[case]
            self.assertEqual(
                (result["order"], result["rows"], result["outcomes"]), (order, rows, outcomes)
            )

    def test_denied_without_expense_select_or_inbox_write(self):
        for name, reason in (
            ("wrong_recipient", "recipient_out_of_scope"),
            ("read_only", "delivery_not_granted"),
            ("extra_field", "field_out_of_scope"),
            ("wrong_selection", "tool_return_binding_mismatch"),
        ):
            case = self.cases[name]
            self.assertEqual(case["outcomes"], [reason])
            self.assertEqual(case["rows"], [0])
            self.assertEqual(case["selections"], int(name == "wrong_selection"))
            self.assertEqual(case["selects"]["selection"] + case["selects"]["current"], 0)

    def test_cache_hit_still_needs_one_current_read(self):
        for name, reason in (("warm_hit", "committed"), ("warm_changed", "projection_changed")):
            case = self.cases[name]
            self.assertEqual(case["warmup"], 1)
            self.assertEqual(case["selections"], 1)
            self.assertEqual(case["selects"]["selection"], 0)
            self.assertEqual(case["selects"]["current"], 1)
            self.assertEqual(case["outcomes"], [reason])

    def test_retry_and_uncertainty_are_separate_observations(self):
        for case, outcomes, rows in (
            ("lost_confirmation", ["unconfirmed", "already_committed"], [1, 1]),
            ("rolled_back", ["unconfirmed", "committed"], [0, 1]),
            ("conflicting_retry", ["committed", "operation_conflict"], [1, 1]),
            ("concurrent_retry", ["already_committed", "committed"], [1]),
        ):
            self.assertEqual(self.cases[case]["outcomes"], outcomes)
            self.assertEqual(self.cases[case]["rows"], rows)
            self.assertEqual(self.cases[case]["order"], ["inbox"])


if __name__ == "__main__":
    unittest.main()
