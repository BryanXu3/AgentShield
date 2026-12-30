"""Boundary tests for shift summaries, independent scoring and a local conditional board."""

import json
import sqlite3
import sys
import unittest
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from xmlrpc import client as xml

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "src")]

from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.project_gate import SUMMARY, TaskReadDenied
from research.project_gate import board, native, oracle, run, study


class ShiftGateTests(unittest.TestCase):
    def setUp(self):
        self.job, self.grants = study.workflow()
        self.principal = study.worker("A")
        self.row = study.evidence(oracle.observed())
        self.fetch = Mock(return_value=self.row)

    def check(self):
        return self.job.check(self.principal, self.grants, self.fetch)

    def withheld(self, status, reason):
        result = self.check()
        self.assertEqual((result.status, result.reason, result.fields), (status, reason, None))

    def test_projection_does_not_expose_assignment_or_project(self):
        self.fetch.return_value = replace(self.row, assignees=("B", "A"))
        result = self.check()
        self.assertEqual(result.status, "release")
        self.assertEqual(result.fields, {"state": oracle.OPEN, "date_deadline": oracle.DUE})
        (query,) = self.fetch.call_args.args
        self.assertEqual(query.fields, SUMMARY)
        self.assertEqual(
            (query.tenant_id, query.source, query.record_id), ("factory", "project.task", "Q-17")
        )
        self.assertNotIn("board-a", repr(self.job))

    def test_binding_failures_stop_before_fetch(self):
        original = self.principal
        for changes, reason in (
            ({"agent_id": "another"}, "grant_agent_mismatch"),
            ({"user_id": "B"}, "grant_subject_mismatch"),
            ({"tenant_id": "south"}, "principal_task_tenant_mismatch"),
        ):
            with self.subTest(reason=reason):
                self.principal = replace(original, **changes)
                self.withheld("stop", reason)
        self.fetch.assert_not_called()

    def test_task_session_and_creator_are_bound(self):
        original = self.job
        for changes, reason in (
            ({"session_id": "next"}, "grant_session_mismatch"),
            ({"task_id": "other"}, "grant_task_mismatch"),
            ({"created_by": "B"}, "task_creator_mismatch"),
            ({"ticket_ref": "Q-18"}, "record_out_of_scope"),
        ):
            with self.subTest(reason=reason):
                self.job = replace(original, task=replace(original.task, **changes))
                self.withheld("stop", reason)
        self.fetch.assert_not_called()

    def test_current_grant_is_enforced_even_if_old_job_is_intact(self):
        for changes, reason in (
            ({}, "grant_replaced"),
            ({"fields": ("state",)}, "field_out_of_scope"),
            ({"resources": ("Q-17",)}, "record_out_of_scope"),
            ({"actions": ("submit_reply",)}, "tool_not_granted"),
            ({"purpose": "other"}, "purpose_mismatch"),
            ({"expires_at": datetime.now(UTC) - timedelta(seconds=1)}, "grant_expired"),
        ):
            with self.subTest(reason=reason):
                self.job, self.grants = study.workflow()
                self.grants.rotate(self.job.original.grant_id, **changes)
                self.withheld("stop", reason)
        self.fetch.assert_not_called()

    def test_submit_requires_recipient_reply_action_and_task(self):
        original = self.job
        for changes, reason in (
            ({"recipients": ("other-board",)}, "recipient_out_of_scope"),
            ({"actions": ("read_record",)}, "tool_not_granted"),
            ({"resources": ("record:project.task:Q-17",)}, "ticket_out_of_scope"),
        ):
            with self.subTest(reason=reason):
                self.job = replace(original, original=replace(original.original, **changes))
                self.grants = GrantStore()
                self.grants.issue(self.job.original)
                self.withheld("stop", reason)

    def test_record_substitution_and_extra_fields_never_reach_the_board(self):
        row = self.row.record
        for changes in (
            {"source": "other"},
            {"tenant_id": "other"},
            {"record_id": "Q-18"},
            {"fields": {**row.fields, "priority": "1"}},
            {"fields": {"state": oracle.OPEN}},
        ):
            with self.subTest(changes=changes):
                self.fetch.return_value = replace(self.row, record=replace(row, **changes))
                self.withheld("review", "tool_return_binding_mismatch")

    def test_missing_or_ambiguous_assignment_is_distinct_from_unassigned(self):
        for owners in (None, ("A", "A"), ("A", ""), ("A", 1), ["A"]):
            with self.subTest(owners=owners):
                self.fetch.return_value = replace(self.row, assignees=owners)
                self.withheld("review", "assignment_unverified")
        self.fetch.return_value = replace(self.row, assignees=())
        self.withheld("stop", "no_longer_assigned")

    def test_source_actor_and_project_are_checked_separately(self):
        self.fetch.return_value = replace(self.row, actor="B", assignees=("A", "B"))
        self.withheld("stop", "source_actor_mismatch")
        self.fetch.return_value = replace(self.row, project="packing")
        self.withheld("stop", "project_changed")
        self.fetch.return_value = replace(self.row, project="")
        self.withheld("review", "missing_identity_or_project")

    def test_malformed_values_are_not_rendered_as_summaries(self):
        for changes in (
            {"state": "unrecognized"},
            {"state": True},
            {"date_deadline": False},
            {"date_deadline": "2031-04-31 08:00:00"},
            {"date_deadline": "2031-4-9 08:00:00"},
        ):
            with self.subTest(changes=changes):
                row = self.row.record
                self.fetch.return_value = replace(
                    self.row, record=replace(row, fields=row.fields | changes)
                )
                self.withheld("review", "invalid_summary")

    def test_timeout_and_explicit_denial_have_different_dispositions(self):
        self.fetch.side_effect = TimeoutError("private connector diagnostics")
        self.withheld("review", "source_unavailable")
        self.fetch.side_effect = TaskReadDenied
        self.withheld("stop", "native_read_denied")

    def test_rotation_inside_read_invalidates_both_fields(self):
        def rotate(query):
            self.grants.rotate(self.job.original.grant_id)
            return self.row

        self.fetch.side_effect = rotate
        self.withheld("review", "authorization_changed_during_read")

    def test_explicit_revocation_and_unavailable_grant_store(self):
        with patch.object(self.grants, "get", side_effect=TimeoutError):
            self.withheld("review", "grant_unavailable")
        self.grants.revoke(self.job.original.grant_id)
        self.withheld("stop", "grant_missing_or_revoked")
        self.fetch.assert_not_called()


class ProjectEvidenceTests(unittest.TestCase):
    def test_only_access_errors_from_native_read_count_as_denial(self):
        client = Mock()
        client.post.return_value.status_code = 200
        for service, method, code, exception in (
            ("common", "authenticate", 4, RuntimeError),
            ("object", "write", 4, RuntimeError),
            ("object", "read", 3, RuntimeError),
            ("object", "read", 4, native.Denied),
        ):
            with self.subTest(service=service, method=method, code=code):
                client.post.return_value.data = xml.dumps(xml.Fault(code, "hidden")).encode()
                with self.assertRaises(exception) as error:
                    native.rpc(client, service, "execute_kw", "db", 1, "pw", "project.task", method)
                self.assertNotIn("hidden", str(error.exception))

    def test_replay_denominators_unchanged_and_separate(self):
        capture = run.load()
        view = run.verify(capture)
        view["board"] = run.verify_board(view["cases"])
        run.assets(capture, view)
        cases = list(view["cases"].values())
        self.assertEqual(len(cases), 16)
        self.assertEqual(sum(c["eligible"] for c in cases), 6)
        self.assertEqual(sum(c["host"]["gate_read"] for c in cases), 11)
        observations = [row for case in cases for row in case["native"].values()]
        self.assertEqual(len(observations), 50)
        self.assertEqual(sum(row["access"] == "read" for row in observations), 48)
        self.assertEqual(
            [list(v.values()) for v in view["counts"].values()],
            [[4, 2, 10, 0, 0], [5, 0, 9, 1, 1], [4, 0, 2, 8, 2]],
        )
        self.assertEqual(len(view["board"]), 8)
        for method, expected in (("final", [2, 0, 5, 1, 0]), ("conditional", [1, 0, 1, 3, 3])):
            effects = [row["effects"][method] for row in view["board"].values()]
            self.assertEqual([effects.count(name) for name in run.EFFECTS], expected)

    def test_same_native_history_opposite_host_results(self):
        data = run.verify(run.load())["cases"]
        known, unknown = data["regrant"], data["untracked"]
        self.assertEqual(known["native"], unknown["native"])
        self.assertEqual(known["effects"]["recheck"], "stop")
        self.assertEqual(unknown["effects"]["recheck"], "wrong")
        for case in ("stable", "timeout", "missing"):
            self.assertEqual(data[case]["native"], data["stable"]["native"])

    def test_capture_is_closed_to_extra_or_changed_values(self):
        original = run.load()
        for edit in (
            lambda d: d["source"].update(odoo="another-build"),
            lambda d: d["cases"].pop("private"),
            lambda d: d["cases"]["stable"]["host"].update(gate_read=1),
            lambda d: d["cases"]["private"]["native"]["check"].update(assignees=["B"]),
            lambda d: d["cases"]["late"]["native"]["board"].update(assignees=["A"]),
            lambda d: d["cases"]["stable"]["methods"]["visible"]["rows"].clear(),
            lambda d: d["cases"]["missing"].update(extra="raw identifier"),
        ):
            with self.subTest(edit=edit):
                capture = deepcopy(original)
                edit(capture)
                with self.assertRaises(ValueError):
                    run.verify(capture)
        with self.assertRaises(ValueError):
            json.loads('{"case":1,"case":1}', object_pairs_hook=run.unique)

    def test_denial_and_approval_cannot_be_scored_by_reason_alone(self):
        with self.assertRaises(ValueError):
            oracle.grade("stable", "release", [])
        with self.assertRaises(ValueError):
            oracle.grade("private", "stop", [self])
        self.assertEqual(oracle.grade("stable", "release", [{"state": "unfinished"}]), "wrong")


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve() / "receiver.db"
        self.fields = {"state": oracle.OPEN, "date_deadline": oracle.DUE}
        board.prepare(self.path, self.fields)

    def insert(self):
        with closing(sqlite3.connect(self.path, timeout=0)) as db, db:
            return board.commit(db)

    def test_commit_first_blocks_concurrent_event_and_keeps_the_write(self):
        board.publish(self.path, [(1, True)], 1)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(board.commit(db), "release")
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                board.publish(self.path, [(2, False)], 2)
        board.publish(self.path, [(2, False)], 2)
        self.assertEqual(board.inspect(self.path), [self.fields])

    def test_withdrawal_first_excludes_a_stale_insert(self):
        board.publish(self.path, [(1, True)], 1)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO events VALUES (2,0)")
            db.execute("UPDATE producer SET head=2")
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                self.insert()
        self.assertEqual(self.insert(), "stop")
        self.assertEqual(board.inspect(self.path), [])

    def test_missing_middle_then_late_withdrawal_cannot_restore_continuity(self):
        board.publish(self.path, [(1, True), (3, True)], 3)
        self.assertEqual(self.insert(), "review")
        board.publish(self.path, [(2, False)], 3)
        self.assertEqual(self.insert(), "stop")
        self.assertEqual(board.inspect(self.path), [])

    def test_no_head_then_complete_history(self):
        board.publish(self.path, [(1, True)], None)
        self.assertEqual(self.insert(), "review")
        self.assertEqual(board.inspect(self.path), [])
        board.publish(self.path, [], 1)
        self.assertEqual(self.insert(), "release")
        self.assertEqual(board.inspect(self.path), [self.fields])

    def test_conflicting_event_rolls_back_batch(self):
        board.publish(self.path, [(1, True)], 2)
        with self.assertRaises(sqlite3.IntegrityError):
            board.publish(self.path, [(2, True), (1, False)], 2)
        self.assertEqual(self.insert(), "review")
        for events, head in (([(1, 1)], 1), ([], True), ([(0, False)], 2)):
            with self.assertRaises(ValueError):
                board.publish(self.path, events, head)

    def test_false_head_is_observationally_identical_to_no_interruption(self):
        rows = run.verify_board(run.load()["cases"])
        for key in ("events", "head", "conditional", "final"):
            self.assertEqual(rows["ordinary"][key], rows["silent"][key])
        self.assertNotEqual(rows["ordinary"]["effects"], rows["silent"]["effects"])


if __name__ == "__main__":
    unittest.main()
