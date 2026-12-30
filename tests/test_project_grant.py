"""Unit invariants and negative evidence checks for the isolated posting-permission study."""

import sys
import unittest
from copy import deepcopy
from dataclasses import asdict, astuple, replace
from pathlib import Path
from unittest.mock import Mock

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "src")]

from agentshield_lab.mainline.project_gate import SummaryDecision
from research.project_gate import study
from research.project_gate.grant import board, fixture, oracle, run


class GrantWriterTests(unittest.TestCase):
    def setUp(self):
        self.job = fixture.approved()
        self.grant = self.job.original
        self.cursor = Mock()
        self.cursor.connection.autocommit = False
        self.cursor.rowcount = 1
        self.cursor.fetchone.return_value = astuple(self.grant)

    def test_trusted_job_snapshots_exact_gateway_fields(self):
        job, _ = study.workflow()
        candidate = SummaryDecision("release", "summary_accepted", oracle.FIELDS.copy())
        approved = board.Approved.freeze(job, candidate)
        candidate.fields.update(date_deadline="2031-04-09 08:00:00")
        self.assertEqual(approved.fields(), oracle.FIELDS)
        for bad in (
            None,
            replace(candidate, status="stop"),
            replace(candidate, reason="unapproved"),
            replace(candidate, fields={"state": "01_in_progress"}),
            replace(candidate, fields={**oracle.FIELDS, "assignee": "A"}),
            replace(candidate, fields={**oracle.FIELDS, "state": "1_canceled"}),
            replace(candidate, fields={**oracle.FIELDS, "date_deadline": "2031-02-30 08:00:00"}),
        ):
            with self.subTest(candidate=bad), self.assertRaises(ValueError):
                board.Approved.freeze(job, bad)

    def test_all_binding_dimensions_are_checked_even_at_the_same_version(self):
        for field in asdict(self.grant).keys() - {"version", "active"}:
            changed = replace(self.grant, **{field: "other"})
            with self.subTest(field=field):
                self.assertEqual(board.decide(self.job, changed).status, "stop")
        self.assertEqual(board.decide(self.job, replace(self.grant, active=False)).status, "stop")

    def test_new_approval_does_not_reactivate_original_request(self):
        again = replace(self.grant, version=3)
        self.assertEqual(board.decide(self.job, again).reason, "grant_replaced")
        new = replace(self.job, job_id="new-job", original=again)
        self.assertEqual(board.decide(new, again).status, "release")

    def test_unverified_evidence_never_authorizes_a_write(self):
        for seen in (
            None,
            replace(self.grant, version=True),
            replace(self.grant, version=0),
            replace(self.grant, active=1),
            replace(self.grant, actor=" "),
        ):
            with self.subTest(grant=seen):
                self.assertEqual(board.decide(self.job, seen).status, "review")
        self.cursor.fetchone.return_value = None
        self.assertEqual(board.stage(self.cursor, self.job)[0].status, "review")
        self.cursor.execute.assert_called_once_with(board.LOCK, (self.grant.grant_id,))

    def test_lock_precedes_write_and_caller_owns_commit(self):
        decision, seen = board.stage(self.cursor, self.job)
        self.assertEqual(decision.status, "release")
        self.assertEqual(seen, self.grant)
        lock, insert = self.cursor.execute.call_args_list
        self.assertEqual(lock.args, (board.LOCK, (self.grant.grant_id,)))
        self.assertIn("host_grant", board.LOCK)
        self.assertIn("FOR UPDATE", board.LOCK)
        self.assertIn("INSERT INTO grant_board", insert.args[0])
        self.assertEqual(insert.args[1], self.job.values())
        self.cursor.connection.commit.assert_not_called()

    def test_conflict_requires_identical_registered_work_to_count_as_duplicate(self):
        for comparison, status in [((True,), "duplicate"), ((False,), "review"), (None, "review")]:
            self.cursor.fetchone.side_effect = [astuple(self.grant), comparison]
            self.cursor.rowcount = 0
            self.assertEqual(board.stage(self.cursor, self.job)[0].status, status)

    def test_transaction_errors_escape_instead_of_reporting_delivery(self):
        self.cursor.connection.autocommit = True
        with self.assertRaises(ValueError):
            board.stage(self.cursor, self.job)
        self.cursor.execute.assert_not_called()
        self.cursor.connection.autocommit = False
        self.cursor.execute.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            board.stage(self.cursor, self.job)


class GrantEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.capture = run.load(run.CAPTURE)
        cls.view = run.verify(cls.capture)

    def test_denominators_and_held_valid_job(self):
        run.assets(self.capture, self.view)
        self.assertEqual(len(self.view["trials"]), 10)
        self.assertEqual(len(self.view["probes"]), 7)
        self.assertEqual(
            [list(counts.values()) for counts in self.view["counts"].values()],
            [[3, 1, 5, 1], [2, 2, 4, 2], [3, 0, 6, 1]],
        )
        eligible = {k for k, v in self.view["trials"].items() if v["required"] == "deliver"}
        self.assertEqual(eligible, {"stable", "after", "mirror_missing"})
        self.assertEqual(self.view["trials"]["mirror_missing"]["effects"]["mirror"], "review")

    def test_same_final_snapshot_can_have_opposite_business_outcomes(self):
        trials = self.view["trials"]
        self.assertEqual(
            trials["between"]["methods"]["remote"]["final"],
            trials["after"]["methods"]["remote"]["final"],
        )
        self.assertEqual(trials["between"]["effects"]["remote"], "wrong")
        self.assertEqual(trials["after"]["effects"]["remote"], "current")
        probes = self.view["probes"]
        self.assertEqual(self.view["probe_effects"]["board_first"], "current")
        for key in ("remote_open", "mirror_open"):
            self.assertEqual(self.view["probe_effects"][key], "wrong")
            self.assertEqual(probes[key]["final"], probes["board_first"]["final"])
            self.assertEqual(probes[key]["between"], oracle.sample(oracle.V2))
            self.assertEqual(probes["board_first"]["between"], oracle.sample(oracle.V1, True))

    def test_evidence_corruption_is_detected(self):
        for mutate in (
            lambda c: c["approval"]["original"].update(version=True),
            lambda c: c["instrument"].update({"schema.sql": "changed"}),
            lambda c: c["trials"].pop("after"),
            lambda c: c["trials"]["lag"]["remote"].update(extra=True),
            lambda c: c["trials"]["between"]["authority"]["attempt"].update(status="release"),
            lambda c: c["trials"]["regrant"]["remote"]["changes"].pop(0),
            lambda c: c["trials"]["subject"]["authority"]["attempt"]["seen"].update(actor="A"),
            lambda c: c["trials"]["stable"]["mirror"]["committed"]["rows"][0]["fields"].update(
                assignee="A"
            ),
            lambda c: c["trials"]["after"]["remote"]["final"]["rows"].clear(),
            lambda c: c["probes"]["board_first"]["between"]["rows"].clear(),
            lambda c: c["probes"]["revoke_first"]["blocked"].update(blocked_by_holder=False),
            lambda c: c["probes"]["board_rollback"]["completed"]["rows"].append(oracle.ROW),
            lambda c: c["probes"]["revoke_rollback"]["between"]["authority"].update(active=1),
            lambda c: c["probes"]["duplicate"]["waiter"].update(status="release"),
            lambda c: c["probes"]["remote_open"]["during"]["rows"].append(oracle.ROW),
            lambda c: c["probes"]["mirror_open"]["final"]["rows"].append(oracle.ROW),
        ):
            candidate = deepcopy(self.capture)
            mutate(candidate)
            with self.assertRaises(ValueError):
                run.verify(candidate)


if __name__ == "__main__":
    unittest.main()
