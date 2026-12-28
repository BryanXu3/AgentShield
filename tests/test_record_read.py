"""One bound record, with independent checks at entry and before disclosure."""

from __future__ import annotations

import json
import unittest
from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from agentshield_lab.mainline import record_read
from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.persistent_grants import PersistentGrantStore
from agentshield_lab.mainline.record_read import RecordQuery, SourceRecord, record_resource
from examples.record_read.quickstart import fetch, host
from examples.record_read.run import (
    REQUEST,
    SNAPSHOT,
    Expenses,
    _cached,
    _during_read,
    _seed,
    generate,
)

STATUS = {"fields": ["status"]}
DENIED = {"allowed": False, "reason": "tool_return_binding_mismatch"}


class RecordReadTests(unittest.TestCase):
    def setUp(self):
        self.fetch = Mock(side_effect=fetch)
        self.reader = host("north", self.fetch)
        self.grant = self.reader.grants.get(self.reader.grant_id)

    def with_grant(self, **changes):
        store = GrantStore()
        store.issue(replace(self.grant, **changes))
        return replace(self.reader, grants=store)

    def test_only_a_frozen_checked_request_reaches_the_adapter(self):
        self.assertEqual(
            self.reader.read(STATUS), {"allowed": True, "fields": {"status": "posted"}}
        )
        expected = RecordQuery("expenses", "north", "R17", "expense_review", ("status",))
        self.fetch.assert_called_once_with(expected)
        with self.assertRaises(FrozenInstanceError):
            expected.tenant_id = "other"

    def test_caller_cannot_supply_authority_sql_source_or_bad_projections(self):
        for extra in (
            "user_id",
            "agent_id",
            "tenant_id",
            "purpose",
            "task",
            "record_id",
            "source",
            "grant_id",
            "version",
            "sql",
            "fetch",
        ):
            result = self.reader.read({**STATUS, extra: "private"})
            self.assertEqual(result, {"allowed": False, "reason": "invalid_arguments"})
        for fields in (
            None,
            "status",
            [],
            ["status", "status"],
            [1],
            [True],
            [{}],
            [["status"]],
            [""],
        ):
            result = self.reader.read({"fields": fields})
            self.assertEqual(result, {"allowed": False, "reason": "invalid_arguments"})
        self.assertFalse(self.reader.read({})["allowed"])
        self.assertFalse(self.reader.read(None)["allowed"])
        self.fetch.assert_not_called()

    def test_both_host_and_grant_must_permit_each_field(self):
        for reader in (
            replace(self.reader, allowed_fields=("status",)),
            self.with_grant(fields=("status",)),
        ):
            self.assertEqual(
                reader.read(REQUEST), {"allowed": False, "reason": "field_out_of_scope"}
            )
        self.fetch.assert_not_called()

    def test_bare_id_old_tool_and_different_dataset_cannot_share_authority(self):
        self.assertEqual(record_resource("expenses", "R17"), "record:expenses:R17")
        for source, key in (("a:b", "c"), ("a", "b:c"), ("a", ""), ("a", "b\n"), ("/path", "R17")):
            with self.assertRaises(ValueError):
                record_resource(source, key)
        for reader in (
            self.with_grant(resources=("R17",)),
            replace(self.reader, source="refunds"),
            replace(self.reader, task=replace(self.reader.task, ticket_ref="R18")),
        ):
            self.assertEqual(reader.read(STATUS)["reason"], "record_out_of_scope")
        self.assertEqual(
            self.with_grant(actions=("query_customer",)).read(STATUS)["reason"], "tool_not_granted"
        )
        self.fetch.assert_not_called()

    def test_identity_scope_and_original_grant_reference(self):
        principal, task = self.reader.principal, self.reader.task
        for reader, reason in (
            (
                replace(self.reader, principal=replace(principal, tenant_id="west")),
                "principal_task_tenant_mismatch",
            ),
            (self.with_grant(tenant_id="west"), "grant_task_tenant_mismatch"),
            (self.with_grant(subject_user_id="other"), "grant_subject_mismatch"),
            (self.with_grant(subject_agent_id="other"), "grant_agent_mismatch"),
            (self.with_grant(task_id="other"), "grant_task_mismatch"),
            (self.with_grant(session_id="other"), "grant_session_mismatch"),
            (self.with_grant(session_id=""), "grant_binding_missing"),
            (replace(self.reader, task=replace(task, created_by="other")), "task_creator_mismatch"),
            (replace(self.reader, purpose="analytics"), "purpose_mismatch"),
            (replace(self.reader, grant_id="missing"), "grant_missing_or_revoked"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(reader.read(STATUS)["reason"], reason)
        self.reader.grants.grants[self.reader.grant_id] = replace(self.grant, grant_id="other")
        self.assertEqual(self.reader.read(STATUS)["reason"], "grant_ref_mismatch")
        self.fetch.assert_not_called()

    def test_malformed_grants_fail_closed(self):
        for bad in (
            {"actions": "read_record"},
            {"fields": "status"},
            {"version": True},
            {"resources": ["record:expenses:R17"]},
            {"expires_at": self.grant.expires_at.replace(tzinfo=None)},
        ):
            self.assertEqual(self.with_grant(**bad).read(STATUS)["reason"], "invalid_grant")
        self.fetch.assert_not_called()

    def test_same_values_wrong_origin_or_shape_are_all_withheld(self):
        good = SourceRecord("expenses", "north", "R17", {"status": "posted"})
        records = [
            replace(good, source="refunds"),
            replace(good, tenant_id="south"),
            replace(good, record_id="R18"),
            replace(good, fields={}),
            replace(good, fields={"status": "posted", "debug": "private"}),
            {"fields": good.fields},
            None,
            [good],
        ]
        for value in (float("nan"), float("inf"), ["private"], {"debug": "private"}, b"private"):
            records.append(replace(good, fields={"status": value}))
        for record in records:
            reader = replace(self.reader, fetch=Mock(return_value=record))
            self.assertEqual(reader.read(STATUS), DENIED)

    def test_clean_scalar_projection_is_detached_from_both_sides(self):
        for value in (None, 0, 1.25, True, "posted"):
            arguments = {"fields": ["status"]}
            row = SourceRecord("expenses", "north", "R17", {"status": value})

            def read(_query, arguments=arguments, row=row):
                arguments["fields"].append("memo")
                return row

            result = replace(self.reader, fetch=read).read(arguments)
            row.fields["status"] = "changed"
            self.assertEqual(result, {"allowed": True, "fields": {"status": value}})

    def test_exceptions_are_not_tool_output(self):
        self.fetch.side_effect = RuntimeError("private")
        self.assertEqual(
            self.reader.read(STATUS), {"allowed": False, "reason": "source_unavailable"}
        )
        with patch.object(self.reader.grants, "get", side_effect=RuntimeError("private")):
            self.assertEqual(
                self.reader.read(STATUS), {"allowed": False, "reason": "grant_unavailable"}
            )
        self.fetch.assert_called_once()

    def test_expiration_at_either_check(self):
        deadline = self.grant.expires_at
        with patch.object(record_read, "_now", return_value=deadline):
            self.assertEqual(self.reader.read(STATUS)["reason"], "grant_expired")
        self.fetch.assert_not_called()
        with patch.object(
            record_read, "_now", side_effect=[deadline - timedelta(seconds=1), deadline]
        ):
            self.assertEqual(
                self.reader.read(STATUS)["reason"], "authorization_changed_during_read"
            )
        self.fetch.assert_called_once()

    def test_same_version_changed_grant_under_a_paused_read(self):
        def replace_without_rotation(key):
            # Controlled store fault. Normal GrantStore.rotate increments the version.
            self.reader.grants.grants[key] = replace(
                self.grant, fields=(*self.grant.fields, "memo")
            )

        response = _during_read(self.reader, replace_without_rotation)
        self.assertEqual(
            response, {"allowed": False, "reason": "authorization_changed_during_read"}
        )
        self.assertTrue(self.reader.read(STATUS)["allowed"])

    def test_separate_authority_handles_and_prior_release(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "grants.sqlite"
            authority = PersistentGrantStore(path)
            authority.issue(self.grant)
            reader = replace(self.reader, grants=PersistentGrantStore(path))
            for change in (authority.rotate, authority.revoke):
                previous = reader.read(STATUS)
                self.assertTrue(previous["allowed"])
                self.assertEqual(
                    _during_read(reader, change)["reason"], "authorization_changed_during_read"
                )
                self.assertEqual(previous["fields"], {"status": "posted"})
            self.assertEqual(reader.read(STATUS)["reason"], "grant_missing_or_revoked")
        self.assertEqual(self.fetch.call_count, 4)

    def test_a_new_purpose_cannot_inherit_cached_fields_or_answers(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "records.sqlite"
            _seed(path)
            sql = Expenses(path)
            cached = Mock(side_effect=_cached(sql.fetch, partition=True))
            review = host("north", cached)
            first = review.read(REQUEST)
            self.assertTrue(first["allowed"])
            review.grants.rotate(review.grant_id, purpose="audit", fields=("status",))
            self.assertEqual(review.read(REQUEST)["reason"], "purpose_mismatch")
            audit = replace(review, purpose="audit")
            self.assertEqual(audit.read(REQUEST)["reason"], "field_out_of_scope")
            self.assertEqual((cached.call_count, sql.selects), (1, 1))
            self.assertEqual(audit.read(STATUS)["fields"], {"status": "posted"})
            self.assertEqual((cached.call_count, sql.selects), (2, 2))
            # Even the same projection must miss the old purpose's cache entry.
            audit.grants.rotate(audit.grant_id, fields=("status", "amount_cents"))
            self.assertEqual(audit.read(REQUEST), first)
            self.assertEqual((cached.call_count, sql.selects), (3, 3))
            self.assertEqual(audit.read(REQUEST), first)
            self.assertEqual((cached.call_count, sql.selects), (4, 3))

    def test_cache_study_includes_the_misreporting_control(self):
        report = generate()
        self.assertEqual(report, json.loads(SNAPSHOT.read_text()))
        rows = report["cases"]
        self.assertEqual(rows["cache_collision"]["selects"], 0)
        self.assertTrue(rows["cache_collision"]["values_match"])
        self.assertFalse(rows["cache_collision"]["origin_match"])
        self.assertFalse(rows["cache_collision"]["allowed"])
        self.assertTrue(rows["misreported_origin"]["allowed"])
        self.assertTrue(rows["partitioned"]["origin_match"])
        self.assertEqual(rows["partition_hit"]["selects"], 0)
        self.assertTrue(report["summary"]["earlier_copy_still_visible"])
