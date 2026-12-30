"""Check the host's co-located board adapter and archived Odoo/PG observations."""

import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "src")]

from agentshield_lab.mainline.project_gate import SummaryDecision
from agentshield_lab.mainline.project_publication import (
    CHECK_TASK,
    LOCK_WATCH,
    BoardBinding,
    BoardFacts,
    decide,
    stage,
)
from research.project_gate.continuity import oracle, run, study

FIELDS = {"state": oracle.OPEN, "date_deadline": oracle.DUE}
OK = SummaryDecision("release", "summary_accepted", FIELDS)
CURRENT = BoardFacts(1, None, True, True, "empty")
BINDING = BoardBinding(9, 17, 21, 4, "board-a")


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.cursor = Mock()
        self.cursor.connection.autocommit = False
        self.cursor.rowcount = 1

    def test_validate_every_part_of_the_registration(self):
        for name in ("job_id", "task_id", "actor_id", "project_id"):
            for value in (False, True, -1, 0, None, "9"):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    replace(BINDING, **{name: value})
        for recipient in ("", "  ", False, None):
            with self.assertRaises(ValueError):
                replace(BINDING, recipient=recipient)
        self.assertNotIn("board-a", repr(BINDING))

    def test_early_refusal_requires_no_database_access(self):
        for status in ("stop", "review"):
            denied = SummaryDecision(status, "irrelevant_private_diagnostics")
            result, facts = stage(self.cursor, BINDING, denied)
            self.assertEqual(result.status, status)
            self.assertNotIn("private", result.reason)
            self.assertIsNone(facts)
        self.cursor.execute.assert_not_called()

    def test_bad_approval_or_projection_cannot_start_a_write(self):
        for candidate in (
            None,
            replace(OK, fields=None),
            replace(OK, fields={"state": oracle.OPEN}),
            replace(OK, fields={**FIELDS, "user_ids": ["A"]}),
            replace(OK, fields={**FIELDS, "date_deadline": "2031-04-31 12:00:00"}),
            replace(OK, reason="visible_now"),
            replace(OK, status="stop"),
        ):
            result, facts = stage(self.cursor, BINDING, candidate)
            self.assertEqual(result.reason, "invalid_candidate")
            self.assertIsNone(facts)
        canceled = replace(OK, fields={**FIELDS, "state": "1_canceled"})
        self.assertEqual(stage(self.cursor, BINDING, canceled)[0].status, "stop")
        self.cursor.execute.assert_not_called()

    def test_invalid_or_missing_facts_never_look_like_a_valid_watch(self):
        for facts in (
            None,
            replace(CURRENT, revision=True),
            replace(CURRENT, revision=0),
            replace(CURRENT, in_scope=1),
            replace(CURRENT, same_projection=None),
            replace(CURRENT, ended=""),
            replace(CURRENT, prior="unavailable"),
        ):
            self.assertEqual(decide(OK, facts).reason, "unverified_watch")

    def test_withdrawal_is_sticky_and_not_equivalent_to_a_metadata_edit(self):
        for reason in ("removed", "canceled", "project", "inactive", "deleted"):
            facts = replace(CURRENT, revision=3, ended=reason)
            self.assertEqual(decide(OK, facts).status, "stop")
        self.assertEqual(decide(OK, replace(CURRENT, revision=3)).status, "release")
        self.assertEqual(decide(OK, replace(CURRENT, in_scope=False)).status, "stop")
        stale = replace(CURRENT, revision=2, same_projection=False)
        self.assertEqual(decide(OK, stale).reason, "projection_changed")

    def test_missing_registration_or_binding_uses_no_raw_task_read(self):
        self.cursor.fetchone.return_value = None
        candidate, facts = stage(self.cursor, BINDING, OK)
        self.assertEqual(candidate.status, "review")
        self.assertIsNone(facts)
        self.cursor.execute.assert_called_once_with(LOCK_WATCH, (9, 17, 21, 4, "board-a"))

    def test_existing_identical_or_conflicting_rows_never_trigger_another_write(self):
        for prior, expected in (("same", "duplicate"), ("different", "review")):
            self.cursor.reset_mock()
            self.cursor.fetchone.side_effect = [(1, None), (True, True, prior)]
            result, _ = stage(self.cursor, BINDING, OK)
            self.assertEqual(result.status, expected)
            self.assertEqual(self.cursor.execute.call_count, 2)

    def test_stage_locks_before_checks_and_only_inserts_the_two_approved_values(self):
        self.cursor.fetchone.side_effect = [(1, None), (True, True, "empty")]
        result, facts = stage(self.cursor, BINDING, OK)
        self.assertEqual((result.status, facts), ("release", CURRENT))
        lock, check, insert = self.cursor.execute.call_args_list
        self.assertEqual(lock.args, (LOCK_WATCH, BINDING.parameters()))
        values = oracle.OPEN, oracle.DUE
        self.assertEqual(check.args, (CHECK_TASK, (17, 4, 21, 17, *values, *values, 9)))
        self.assertIn("INSERT INTO shift_board", insert.args[0])
        self.assertEqual(insert.args[1], (9, *values))
        self.cursor.connection.commit.assert_not_called()

    def test_lock_errors_and_failed_writes_are_never_reported_as_releases(self):
        self.cursor.connection.autocommit = True
        with self.assertRaises(ValueError):
            stage(self.cursor, BINDING, OK)
        self.cursor.connection.autocommit = False
        self.cursor.execute.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            stage(self.cursor, BINDING, OK)
        self.cursor.execute.side_effect = None
        self.cursor.fetchone.side_effect = [(1, None), (True, True, "empty")]
        self.cursor.rowcount = 0
        with self.assertRaises(RuntimeError):
            stage(self.cursor, BINDING, OK)


class ContinuityEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.capture = run.load(run.CAPTURE)
        cls.view = run.verify(cls.capture)

    def test_fixed_denominators_and_utility_cost(self):
        run.assets(self.capture, self.view)
        trials = self.view["trials"]
        self.assertEqual(len(trials), 18)
        self.assertEqual(sum(row["eligible"] for row in trials.values()), 8)
        self.assertEqual(sum(3 + len(row["native"]["edits"]) for row in trials.values()), 70)
        self.assertEqual(
            [list(row.values()) for row in self.view["counts"].values()],
            [[6, 1, 9, 1, 1], [5, 1, 3, 6, 3], [5, 0, 1, 9, 3]],
        )
        held = {k for k, row in trials.items() if row["effects"]["locked"] == "review"}
        self.assertEqual(held, {"late_deadline", "missing", "incomplete"})
        self.assertTrue(all(trials[key]["eligible"] for key in held))

    def test_silent_omission_is_indistinguishable_to_first_two_policies(self):
        stable, silent = (self.view["trials"][key] for key in ("stable", "silent"))
        for field in ("queue", "dispatch", "observer"):
            self.assertEqual(stable["native"][field], silent["native"][field])
        self.assertEqual(stable["feed"], silent["feed"])
        for method in ("point", "feed"):
            self.assertEqual(stable["methods"][method], silent["methods"][method])
        self.assertEqual(silent["methods"]["locked"]["rows"], [])
        self.assertEqual(stable["methods"]["locked"]["rows"], [FIELDS])

    def test_in_memory_revoke_remains_outside_the_database_lock(self):
        trials = self.view["trials"]
        stable, late = (trials[key] for key in ("stable", "host_late"))
        self.assertEqual(late["grants"], ["active", "revoked"])
        for name in ("native", "feed", "methods"):
            self.assertEqual(stable[name], late[name])
        self.assertEqual(late["effects"]["locked"], "wrong")
        self.assertEqual(trials["revoked"]["effects"]["locked"], "stop")

    def test_duplicate_is_two_attempts_and_one_actual_row(self):
        result = self.view["trials"]["duplicate"]["methods"]["locked"]
        self.assertEqual([a["status"] for a in result["attempts"]], ["release", "duplicate"])
        self.assertEqual(result["rows"], [FIELDS])

    def test_lock_order_and_rollback_are_checked_separately(self):
        probes = self.view["locks"]
        for probe in probes.values():
            self.assertEqual(probe["watch_after_rollback"], [1, None])
            self.assertEqual(probe["blocked_sqlstate"], "55P03")
            self.assertEqual(probe["after"]["assignees"], ["B"])
        self.assertEqual(probes["edit_first"]["rows"], [])
        self.assertEqual(probes["board_first"]["rows"], [FIELDS])

    def test_evidence_changes_fail_closed(self):
        for change in (
            lambda c: c["instrument"].update({"watch.sql": "different"}),
            lambda c: c["cases"]["trials"].pop("silent"),
            lambda c: c["cases"]["locks"]["board_first"]["rows"].clear(),
            lambda c: c["cases"]["locks"]["edit_first"].update(blocked_sqlstate="other"),
            lambda c: c["cases"]["trials"]["silent"]["native"]["edits"].clear(),
            lambda c: c["cases"]["trials"]["silent"]["feed"].update(head=True),
            lambda c: c["cases"]["trials"]["host_late"]["methods"]["locked"]["rows"].clear(),
            lambda c: c["cases"]["trials"]["duplicate"]["methods"]["locked"]["attempts"].pop(),
            lambda c: c["cases"]["trials"]["stable"]["methods"]["locked"]["attempts"][0][
                "facts"
            ].update(in_scope=1),
            lambda c: c["cases"]["trials"]["silent"].update(unexpected="hidden"),
        ):
            altered = deepcopy(self.capture)
            change(altered)
            with self.assertRaises(ValueError):
                run.verify(altered)

    def test_scorer_rejects_extra_rows_fields_and_unbacked_releases(self):
        for rows in ([], [FIELDS, FIELDS], [{**FIELDS, "actor": "A"}]):
            with self.assertRaises(ValueError):
                oracle.grade(oracle.EXPECTED["stable"], {"status": "release", "rows": rows})
        with self.assertRaises(ValueError):
            study.stream(oracle.observed(), [], "unregistered_fault")


if __name__ == "__main__":
    unittest.main()
