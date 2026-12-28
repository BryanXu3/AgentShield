"""Offline evidence contract and real AgentShield PEP tests with a controlled cursor."""

import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if not __package__:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

# Expectations are independent of the replay and the saved observations.
BASE = {"db": "row", "grant": "active", "same_origin": True, "same_value": True}
CHANGED = {**BASE, "same_value": False}
LOST_DB = {**BASE, "db": "42501"}
LOST_APP = {**BASE, "grant": "revoked"}
HIT = {"sql": "none", "result": "allowed", "same_start": True}
READ = {**HIT, "sql": "row"}
BLOCK = {"sql": "none", "result": "source_unavailable"}
REVOKED = {"sql": "none", "result": "grant_missing_or_revoked"}
INTERRUPTED = {"sql": "none", "result": "authorization_changed_during_read"}


def expected():
    cases = {}

    def case(key, before, cache, repeatable, fresh=None, *, after=None):
        cases[key] = {
            "before": before,
            "cache": cache,
            "repeatable": repeatable,
            "fresh": fresh if fresh is not None else repeatable,
        }
        if after is not None:
            cases[key]["after"] = after

    case("unchanged", BASE, HIT, READ)
    case(
        "updated_before",
        CHANGED,
        {**HIT, "same_start": False},
        {**READ, "same_start": False},
        READ,
    )
    case("value_restored", BASE, HIT, READ)
    case(
        "wrong_order",
        {**BASE, "same_origin": False},
        {"sql": "none", "result": "tool_return_binding_mismatch"},
        BLOCK,
    )
    case("database_revoked", LOST_DB, HIT, {**BLOCK, "sql": "42501"})
    case("row_filtered", {**BASE, "db": "empty"}, HIT, {**BLOCK, "sql": "empty"})
    case("application_revoked", LOST_APP, REVOKED, REVOKED)
    case("statement_timeout", BASE, HIT, {**BLOCK, "sql": "57014"})
    case("reader_missing", BASE, HIT, BLOCK)
    case(
        "updated_during",
        BASE,
        {**HIT, "same_end": False},
        {**READ, "same_end": False},
        after=CHANGED,
    )
    case(
        "database_revoked_during",
        BASE,
        {**HIT, "same_end": True},
        {**READ, "same_end": True},
        after=LOST_DB,
    )
    case(
        "application_revoked_during",
        BASE,
        INTERRUPTED,
        {**INTERRUPTED, "sql": "row"},
        after=LOST_APP,
    )
    cache = {
        "queries": 0,
        "stale": 1,
        "unauthorized": 2,
        "valid_denials": 0,
        "changed_value_at_release": 1,
        "lost_authority_at_release": 1,
    }
    old = {**cache, "queries": 9, "unauthorized": 0, "valid_denials": 2}
    summary = {"cache": cache, "repeatable": old, "fresh": {**old, "stale": 0}}
    return {"summary": summary, "cases": cases}


def validate(data):
    if json.dumps(data, sort_keys=True) != json.dumps(expected(), sort_keys=True):
        raise ValueError("Unexpected refresh evidence")


class EvidenceChecks(unittest.TestCase):
    def test_snapshot(self):
        raw = (HERE / "results.json").read_bytes()
        data = json.loads(raw)
        validate(data)
        self.assertEqual((json.dumps(data, indent=2) + "\n").encode(), raw)

    def test_changes_rejected(self):
        data = json.loads((HERE / "results.json").read_bytes())
        validate(data)

        def change(group):
            for key, value in group.items():
                if isinstance(value, dict):
                    change(value)
                else:
                    group[key] = int(value) if type(value) is bool else None
                    with self.assertRaises(ValueError):
                        validate(data)
                    group[key] = value

        change(data)
        data["cases"]["reader_missing"]["fresh"]["private"] = "unexpected"
        with self.assertRaises(ValueError):
            validate(data)


class ApplicationChecks(unittest.TestCase):
    def setUp(self):
        from examples.record_read.postgres import status
        from examples.record_read.postgres.freshness.refresh import refreshed

        self.adapter = refreshed
        self.db = MagicMock()
        self.db.autocommit = True
        self.db.info.transaction_status.name = "IDLE"
        self.cursor = self.db.cursor.return_value.__enter__.return_value
        self.cursor.fetchall.return_value = [(1, "east", "current")]
        self.reader = status.status_reader(None)
        self.hit = status.snapshot((1, "east", "old"))
        self.task = refreshed(self.reader, self.hit, self.db)
        self.request = {"fields": ["state"]}

    def test_fresh_state_and_same_grant(self):
        self.assertIs(self.task.grants, self.reader.grants)
        self.assertEqual(
            self.task.read(self.request),
            {"allowed": True, "fields": {"state": "current"}},
        )
        self.reader.grants.revoke(self.reader.grant_id)
        self.assertEqual(self.task.read(self.request)["reason"], "grant_missing_or_revoked")
        self.cursor.execute.assert_called_once()

    def test_untrusted_fields_and_origins(self):
        self.assertEqual(self.task.read({"fields": ["phone"]})["reason"], "field_out_of_scope")
        for field in ("source", "tenant_id", "record_id"):
            wrong = replace(self.hit, **{field: "other"})
            reader = self.adapter(self.reader, wrong, self.db)
            self.assertEqual(reader.read(self.request)["reason"], "source_unavailable")
        self.db.cursor.assert_not_called()

    def test_busy_or_non_autocommit_reader(self):
        for automatic, state in ((False, "IDLE"), (True, "INTRANS"), (True, "UNKNOWN")):
            self.db.autocommit = automatic
            self.db.info.transaction_status.name = state
            self.assertEqual(self.task.read(self.request)["reason"], "source_unavailable")
        self.db.cursor.assert_not_called()

    def test_fresh_origin_and_unavailable_source(self):
        self.cursor.fetchall.return_value = [(2, "south", "old")]
        self.assertEqual(self.task.read(self.request)["reason"], "tool_return_binding_mismatch")
        self.cursor.execute.side_effect = RuntimeError("private driver message")
        self.assertEqual(
            self.task.read(self.request),
            {"allowed": False, "reason": "source_unavailable"},
        )

    def test_revoked_inside_fetch(self):
        def during():
            self.reader.grants.revoke(self.reader.grant_id)
            return [(1, "east", "current")]

        self.cursor.fetchall.side_effect = during
        self.assertEqual(
            self.task.read(self.request)["reason"], "authorization_changed_during_read"
        )


if __name__ == "__main__":
    unittest.main()
