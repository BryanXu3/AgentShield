"""Decision, lock ordering, reconciliation and independent evidence checks for the joint study."""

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
from agentshield_lab.mainline.project_publication import BoardBinding, BoardFacts
from research.project_gate import study
from research.project_gate.grant.board import Approved
from research.project_gate.joint import board, oracle, run


class JointWriterTests(unittest.TestCase):
    def setUp(self):
        self.binding = BoardBinding(7, 28, 3, 9, "board-a")
        job = board.registered(study.workflow()[0], self.binding)
        decision = SummaryDecision("release", "summary_accepted", oracle.receipt(7)["fields"])
        self.request = board.Request(self.binding, Approved.freeze(job, decision))
        self.permit = self.request.approval.original
        self.facts = BoardFacts(**oracle.facts())
        self.cur = Mock()
        self.cur.connection.autocommit = False
        self.cur.rowcount = 1

    def test_binding_cannot_be_retargeted_to_another_board_or_job(self):
        self.assertEqual(asdict(self.permit), oracle.permit(7))
        for binding in (
            replace(self.binding, job_id=8),
            replace(self.binding, recipient="board-b"),
        ):
            with self.assertRaises(ValueError):
                board.Request(binding, self.request.approval)

    def test_every_permission_dimension_is_required_even_when_task_is_current(self):
        for field in asdict(self.permit):
            value = {"version": 3, "active": False}.get(field, "other")
            changed = replace(self.permit, **{field: value})
            with self.subTest(field=field):
                self.assertEqual(board.decide(self.request, changed, self.facts).status, "stop")
        for missing in (None, replace(self.permit, version=True), replace(self.permit, active=1)):
            self.assertEqual(board.decide(self.request, missing, self.facts).status, "review")

    def test_current_grant_alone_cannot_authorize_a_post(self):
        for facts, status in (
            (None, "review"),
            (replace(self.facts, ended="removed"), "stop"),
            (replace(self.facts, in_scope=False), "stop"),
            (replace(self.facts, same_projection=False), "review"),
            (replace(self.facts, prior="different"), "review"),
            (replace(self.facts, prior="same"), "duplicate"),
        ):
            self.assertEqual(board.decide(self.request, self.permit, facts).status, status)
        self.assertEqual(board.decide(self.request, self.permit, self.facts).status, "release")

    def test_lock_order_bound_task_and_frozen_projection(self):
        self.cur.fetchone.side_effect = [astuple(self.permit), (1, None), (True, True, "empty")]
        answer = board.stage(self.cur, self.request)
        self.assertEqual(answer["status"], "release")
        permit, watch, task, insert = self.cur.execute.call_args_list
        self.assertIn("posting.hold", permit.args[0])
        self.assertEqual(permit.args[1], (7, 28, 3, 9))
        self.assertIn("hold_watch", watch.args[0])
        self.assertEqual(watch.args[1], self.binding.parameters())
        self.assertIn("project_task_user_rel", task.args[0])
        self.assertEqual(task.args[1][:4], (28, 9, 3, 28))
        self.assertEqual(insert.args[1], ("joint", *self.request.values()))
        self.cur.connection.commit.assert_not_called()

    def test_withdrawal_stops_before_looking_up_the_task(self):
        self.cur.fetchone.return_value = astuple(replace(self.permit, active=False, version=2))
        result = board.stage(self.cur, self.request)
        self.assertEqual(result["status"], "stop")
        self.assertIsNone(result["watch"])
        self.cur.execute.assert_called_once()

    def test_cross_database_hold_never_stages_a_payload(self):
        self.cur.fetchone.side_effect = [(1, None), (True, True, "empty")]
        answer = board.separate_control(self.cur, self.request, self.permit, hold=True)
        self.assertEqual(answer["reason"], "no_common_commit")
        for call in self.cur.execute.call_args_list:
            self.assertNotIn("INSERT", call.args[0])

    def test_unknown_commit_outcome_is_reconciled_without_a_write(self):
        for prior, reason in ((None, "unknown"), ((False,), "conflict"), ((True,), "confirmed")):
            self.cur.fetchone.return_value = prior
            self.assertEqual(board.reconcile(self.cur, self.request), reason)
            self.assertTrue(self.cur.execute.call_args.args[0].strip().startswith("SELECT"))

    def test_database_failures_cannot_be_reported_as_commits(self):
        self.cur.connection.autocommit = True
        with self.assertRaises(ValueError):
            board.stage(self.cur, self.request)
        self.cur.execute.assert_not_called()
        self.cur.connection.autocommit = False
        self.cur.execute.side_effect = [None, TimeoutError]
        self.cur.fetchone.return_value = astuple(self.permit)
        with self.assertRaises(TimeoutError):
            board.stage(self.cur, self.request)
        self.cur.connection.commit.assert_not_called()


class JointObservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.capture = run.load(run.CAPTURE)
        cls.view = run.verify(cls.capture)

    def test_improvement_is_one_changed_effect_in_eighteen(self):
        run.assets(self.capture, self.view)
        trials = self.view["trials"]
        self.assertEqual(len(trials), 18)
        self.assertEqual(sum(t["eligible"] for t in trials.values()), 8)
        changed = [k for k, t in trials.items() if t["effects"]["locked"] != t["effects"]["joint"]]
        self.assertEqual(changed, ["host_late"])
        self.assertEqual(
            trials["host_late"]["effects"],
            {"locked": "wrong", "query": "wrong", "hold": "stop", "joint": "stop"},
        )
        self.assertEqual(
            {k for k, t in trials.items() if t["effects"]["joint"] == "current"},
            {"stable", "paired", "deadline", "duplicate", "unknown"},
        )
        self.assertEqual(
            {k for k, t in trials.items() if t["effects"]["joint"] == "review"},
            {"late_deadline", "missing", "incomplete"},
        )
        self.assertEqual(self.view["counts"]["hold"]["review"], 8)

    def test_three_way_wait_and_retries_have_real_intermediate_observations(self):
        probes = self.view["probes"]
        self.assertEqual(len(probes), 14)
        self.assertEqual(sum(len(p["waits"]) for p in probes.values()), 15)
        self.assertEqual(len(probes["transfer_first"]["waits"]), 2)
        self.assertEqual(probes["transfer_first"]["effect"], "stop")
        self.assertEqual(probes["transfer_abort"]["effect"], "current")
        self.assertEqual(probes["timeout_abort"]["effect"], "current")
        self.assertEqual(probes["timeout_commit"]["effect"], "stop")
        self.assertEqual(probes["lost_ack"]["actions"][-1], {"receipt": "confirmed"})

    def test_similar_final_boards_can_have_opposite_verdicts(self):
        probes = self.view["probes"]
        for key, effect, version in (("transfer_abort", "current", 1), ("split_open", "wrong", 2)):
            points = probes[key]["observed"]
            self.assertEqual(points[-1]["permit"], [2, False])
            self.assertEqual(points[-1]["assignees"], ["A"])
            self.assertEqual(len(points[-1]["rows"]), 1)
            self.assertEqual(next(p["permit"][0] for p in points if p["rows"]), version)
            self.assertEqual(probes[key]["effect"], effect)

    def test_retrieval_is_not_counted_as_delivery(self):
        pull = self.view["pull"]
        self.assertEqual(len(pull), 7)
        self.assertEqual(self.view["inventory"]["pickup_columns"], ["handle"])
        self.assertEqual(
            {k for k, v in pull.items() if v["returned"]}, {"available", "after_decision"}
        )
        self.assertFalse(any(v["final"]["rows"] for v in pull.values()))
        self.assertEqual(pull["after_decision"]["at_check"], [1, True])
        self.assertEqual(pull["after_decision"]["final"]["permit"], [2, False])
        self.assertEqual(pull["wrong_reader"]["reads"], [])

    def test_mutated_evidence_must_not_pass_offline_verification(self):
        for index, mutate in enumerate(
            (
                lambda c: c["databases"]["project_gate"].update(can_change_permits=True),
                lambda c: c["trials"]["host_late"]["methods"]["query"][0]["committed"].clear(),
                lambda c: c["trials"]["host_late"]["methods"]["joint"][0]["decision"][
                    "permit"
                ].update(version=1),
                lambda c: c["trials"]["stable"]["methods"]["joint"][0]["committed"][0][
                    "fields"
                ].update(actor="A"),
                lambda c: c["trials"]["stable"]["hosts"]["posting_service"].update(active=1),
                lambda c: c["trials"]["silent"]["original"]["native"]["edits"].clear(),
                lambda c: c["trials"]["duplicate"]["methods"]["joint"].pop(),
                lambda c: c["probes"]["transfer_first"]["waits"][1].update(exact_blocker=False),
                lambda c: c["probes"]["split_open"]["observed"].pop(1),
                lambda c: c["probes"]["post_abort"]["actions"][0]["inside"].clear(),
                lambda c: c["probes"]["wrong_task"].update(task_matches=True),
                lambda c: c["probes"]["lost_ack"]["actions"][1].update(receipt="unknown"),
                lambda c: c["inventory"]["posts"].append(["joint", 900]),
                lambda c: c["inventory"]["pickup_columns"].append("state"),
                lambda c: c["pull"]["withdrawn"].update(returned={"state": "01_in_progress"}),
                lambda c: c["pull"]["after_decision"].update(returned=None),
            )
        ):
            candidate = deepcopy(self.capture)
            mutate(candidate["cases"])
            with self.subTest(mutation=index), self.assertRaises(ValueError):
                run.verify(candidate)


if __name__ == "__main__":
    unittest.main()
