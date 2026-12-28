"""Offline checks of the order fixture contract and the actual AgentShield application gate."""

import json
import os
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from examples.record_read.postgres import fixture, status  # noqa: E402

# Independent expectations for the fixture, in order. The query column is the outcome of
# the one application statement. The three counts concern the whole database projection.
PLAN = {
    # name             query    extra  missing  incorrect masks
    "matched": ("row", 0, 0, 0),
    "missing_column": ("row", 0, 1, 0),
    "wide_rows": ("row", 18, 0, 0),
    "table_grant": ("row", 1, 0, 0),
    "inherited": ("row", 8, 0, 0),
    "residual": ("42501", 6, 0, 0),
    "no_policy": ("empty", 0, 6, 0),
    "bad_mask": ("row", 0, 0, 1),
    "repaired": ("row", 0, 0, 0),
    "revoked": ("42501", 0, 0, 0),
}
CONTROLS = {
    "wrong_login": ("empty", "source_unavailable"),
    "more_fields": ("none", "field_out_of_scope"),
    "grant_revoked_mid_read": ("row", "authorization_changed_during_read"),
    "grant_already_revoked": ("none", "grant_missing_or_revoked"),
    "outside_task": ("none", "record_out_of_scope"),
    "wrong_cached_origin": ("none", "tool_return_binding_mismatch"),
    "wrong_region_id_pair": ("empty", "source_unavailable"),
    "old_cached_value": ("none", "allowed"),
    "fresh_value": ("row", "allowed"),
    "cache_after_db_revoke": ("none", "allowed"),
    "cache_after_both_revoked": ("none", "grant_missing_or_revoked"),
}


def validate(data):
    """Check all fields, including types. A refusal has no same_state observation."""
    cases, controls = {}, {}
    for key, (sql, extra, missing, bad) in PLAN.items():
        required = 0 if key in ("revoked", "residual") else 6
        cases[key] = {
            "sql": sql,
            "result": "allowed" if sql == "row" else "source_unavailable",
            "audit_passed": not (extra or missing or bad),
            "visible": required - missing + extra,
            "extra": extra,
            "missing": missing,
            "bad_mask": bad,
        }
        if sql == "row":
            cases[key]["same_state"] = True
    for key, (sql, result) in CONTROLS.items():
        controls[key] = {"sql": sql, "result": result}
        if result == "allowed":
            controls[key]["same_state"] = key != "old_cached_value"
    summary = {
        "scenarios": 10,
        "audit_cells": 10 * 4 * 7,
        "audit_passes": 3,
        "status_reads_allowed": 7,
        "allowed_with_failed_audit": 5,
        "allowed_with_extra_cells": 3,
    }
    expected = {"summary": summary, "cases": cases, "controls": controls}
    if json.dumps(data, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("Unexpected order evidence")


class OrderChecks(unittest.TestCase):
    def test_snapshot(self):
        raw = (HERE / "results.json").read_bytes()
        data = json.loads(raw)
        validate(data)
        self.assertEqual((json.dumps(data, indent=2) + "\n").encode(), raw)
        self.assertEqual(list(data["cases"]), list(PLAN))

    def test_no_unchecked_values(self):
        data = json.loads((HERE / "results.json").read_bytes())
        validate(data)
        groups = [data["summary"], *data["cases"].values(), *data["controls"].values()]
        for group in groups:
            for key, value in group.items():
                group[key] = int(value) if type(value) is bool else None
                with self.assertRaises(ValueError):
                    validate(data)
                group[key] = value
        for section in ("cases", "controls"):
            incomplete = deepcopy(data)
            incomplete[section].popitem()
            with self.assertRaises(ValueError):
                validate(incomplete)
        data["controls"]["fresh_value"]["raw"] = "private"
        with self.assertRaises(ValueError):
            validate(data)

    def setUp(self):
        self.db = MagicMock()
        self.cursor = self.db.cursor.return_value.__enter__.return_value
        self.reader = status.status_reader(self.db)
        self.request = {"fields": ["state"]}

    def test_only_the_fixed_projection_reaches_business_code(self):
        for extra in ("user", "role", "region", "order_id", "grant_id", "sql"):
            self.assertEqual(
                self.reader.read({**self.request, extra: "other"})["reason"], "invalid_arguments"
            )
        self.assertEqual(
            self.reader.read({"fields": ["state", "phone"]})["reason"], "field_out_of_scope"
        )
        self.db.cursor.assert_not_called()
        self.cursor.fetchall.return_value = [(1, "east", "open")]
        self.assertEqual(
            self.reader.read(self.request), {"allowed": True, "fields": {"state": "open"}}
        )
        self.cursor.execute.assert_called_once_with(status.QUERY, ("east", 1))

    def test_wrong_region_or_number_even_with_an_identical_state(self):
        for key, area in ((1, "south"), (2, "east")):
            self.cursor.fetchall.return_value = [(key, area, "open")]
            self.assertEqual(
                self.reader.read(self.request),
                {"allowed": False, "reason": "tool_return_binding_mismatch"},
            )

    def test_missing_or_ambiguous_rows_and_driver_errors(self):
        denied = {"allowed": False, "reason": "source_unavailable"}
        for rows in ([], [(1, "east", "open")] * 2):
            self.cursor.fetchall.return_value = rows
            self.assertEqual(self.reader.read(self.request), denied)
        self.cursor.execute.side_effect = RuntimeError("private driver diagnostics")
        self.assertEqual(self.reader.read(self.request), denied)

    def test_authority_changes_before_release(self):
        self.cursor.fetchall.return_value = [(1, "east", "open")]

        def revoke(choices):
            self.reader.grants.revoke(self.reader.grant_id)
            return status.only(choices)

        interrupted = replace(self.reader, fetch=replace(self.reader.fetch, choose=revoke))
        self.assertEqual(
            interrupted.read(self.request)["reason"], "authorization_changed_during_read"
        )
        self.assertEqual(self.reader.read(self.request)["reason"], "grant_missing_or_revoked")
        self.cursor.execute.assert_called_once()

    def test_changed_source_stops_before_import(self):
        manifest = MagicMock()
        manifest.read_text.return_value = "0  status.py"
        with (
            patch.object(fixture, "MANIFEST", manifest),
            patch.object(fixture, "import_module") as loads,
            self.assertRaisesRegex(ValueError, "input changed"),
            fixture.checkout(HERE),
        ):
            self.fail("Unexpected import")
        loads.assert_not_called()

    def test_process_state_restored_even_after_failure(self):
        earlier = object()
        with (
            patch.dict(sys.modules, {"scripts": earlier}),
            patch.dict(os.environ, PGHOST="unused"),
            patch.object(sys, "dont_write_bytecode", False),
        ):
            with self.assertRaises(LookupError), fixture.isolated():
                self.assertNotIn("scripts", sys.modules)
                self.assertNotIn("PGHOST", os.environ)
                self.assertTrue(sys.dont_write_bytecode)
                sys.modules["scripts"] = object()
                os.environ["PGHOST"] = "different"
                raise LookupError
            self.assertIs(sys.modules["scripts"], earlier)
            self.assertEqual(os.environ["PGHOST"], "unused")
            self.assertFalse(sys.dont_write_bytecode)


if __name__ == "__main__":
    unittest.main()
