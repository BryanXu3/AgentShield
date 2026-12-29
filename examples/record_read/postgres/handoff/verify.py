"""Offline contract, independent recount and host tests. No PostgreSQL client required."""

import argparse
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if not __package__:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
WEB = ROOT / "web/orders.html"
BEGIN = '<script type="application/json" id="handoff-evidence">\n'
END = "\n  </script>"
METHODS = ("direct", "refresh", "current", "versioned")

# Independent truth table. Columns are direct, refresh, current and versioned.
# '=' and '!' are committed rows matching or differing from the queue-time state.
# '-' is an explicit refusal, 'x' is a failed source read, '?' is an unresolved lock.
PLAN = {
    "steady": ("read check queue", "===="),
    "early_update": ("read update check queue", "!=--"),
    "late_update": ("read check update queue", "!!--"),
    "restored": ("read check update restore queue", "===-"),
    "early_revoke": ("read revoke check queue", "=x--"),
    "late_revoke": ("read check revoke queue", "==--"),
    "regrant": ("read check revoke regrant queue", "===-"),
    "queue_first": ("read check queue revoke", "===="),
    "busy": ("read check lock queue", "==??"),
    "untracked": ("read check bypass queue", "===="),
}
RESULTS = {
    "=": "queued",
    "!": "queued",
    "-": "withheld",
    "?": "unresolved",
    "x": "source_unavailable",
}


def expected():
    cases = {}
    for key, (steps, outcomes) in PLAN.items():
        timeline = []
        state = {"revision": 1, "epoch": 1, "active": True, "access": "row", "same_value": True}
        for step in steps.split():
            if step in {"update", "restore"}:
                state.update(revision=state["revision"] + 1, same_value=step == "restore")
            elif step in {"revoke", "regrant"}:
                enabled = step == "regrant"
                state.update(epoch=state["epoch"] + 1, active=enabled)
                state.update(access="row" if enabled else "42501")
            elif step == "bypass":
                state.update(access="42501")
            timeline.append({"step": step, **state})
        runs = {}
        for method, symbol in zip(METHODS, outcomes, strict=True):
            result = {"result": RESULTS[symbol], "rows": int(symbol in "=!")}
            if symbol in "=!":
                result["same_value"] = symbol == "="
            if method == "refresh":
                result["recheck"] = "source_unavailable" if symbol == "x" else "row"
            if symbol == "?":
                result["queue_wait"] = "55P03"
            if key == "queue_first" and method in {"current", "versioned"}:
                result["change_wait"] = "55P03"
            runs[method] = result
        cases[key] = {"timeline": timeline, "runs": runs}
    return {"postgres": "17.12", "cases": cases}


def recount(data):
    counts = {}
    for method in METHODS:
        totals = dict(queued=0, stale=0, no_access=0, superseded=0)
        for key, case in data["cases"].items():
            if key in {"busy", "untracked"}:
                continue
            run = case["runs"][method]
            if not run["rows"]:
                continue
            observations = {s["step"]: s for s in case["timeline"]}
            source = observations["check" if method == "refresh" else "read"]
            queue = observations["queue"]
            totals["queued"] += run["rows"]
            if not run["same_value"]:
                totals["stale"] += 1
            elif queue["access"] != "row":
                totals["no_access"] += 1
            elif any(source[name] != queue[name] for name in ("revision", "epoch")):
                totals["superseded"] += 1
        counts[method] = totals
    return counts


def validate(data):
    if json.dumps(data, sort_keys=True) != json.dumps(expected(), sort_keys=True):
        raise ValueError("Unexpected queue evidence")
    return recount(data)


def read_snapshot():
    raw = (HERE / "results.json").read_bytes()
    data = json.loads(raw)
    validate(data)
    if raw != (json.dumps(data, indent=2) + "\n").encode():
        raise ValueError("Non-canonical snapshot")
    return data


def embedded(data):
    # Inert JSON keeps file://, the product static allowlist and the Pages build identical.
    validate(data)
    body = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    return BEGIN + body + END


def update_web():
    html = WEB.read_text(encoding="utf-8")
    prefix, rest = html.split(BEGIN)
    _, suffix = rest.split(END, 1)
    WEB.write_text(prefix + embedded(read_snapshot()) + suffix, encoding="utf-8")


class EvidenceTests(unittest.TestCase):
    def test_counts(self):
        counts = validate(read_snapshot())
        self.assertEqual(
            [tuple(counts[m].values()) for m in METHODS],
            [(8, 2, 2, 2), (7, 1, 1, 2), (4, 0, 0, 2), (2, 0, 0, 0)],
        )

    def test_web(self):
        html = WEB.read_text(encoding="utf-8")
        self.assertEqual(html.count(BEGIN), 1)
        self.assertIn(embedded(read_snapshot()), html)

    def test_every_observation(self):
        data = read_snapshot()

        def change(group):
            for key in range(len(group)) if isinstance(group, list) else group:
                value = group[key]
                if isinstance(value, dict | list):
                    change(value)
                    continue
                group[key] = int(value) if type(value) is bool else None
                with self.assertRaises(ValueError):
                    validate(data)
                group[key] = value

        change(data)
        data["cases"]["busy"]["runs"]["versioned"]["extra"] = False
        with self.assertRaises(ValueError):
            validate(data)
        del data["cases"]["busy"]
        with self.assertRaises(ValueError):
            validate(data)


class HostTests(unittest.TestCase):
    def setUp(self):
        from examples.record_read.postgres import status
        from examples.record_read.postgres.handoff import admission

        self.host = admission
        self.db = MagicMock()
        self.db.autocommit = True
        self.db.info.transaction_status.name = "IDLE"
        self.reader = status.status_reader(None)

    def test_single_bound_capture(self):
        row = (1, "east", "a", 7, 8)
        cursor = self.db.execute.return_value
        cursor.fetchall.return_value = [row]
        hit, versions = self.host.capture(self.reader, self.db)
        self.assertEqual(hit.fields, {"state": "a"})
        self.assertEqual(versions, (7, 8))
        self.db.execute.assert_called_once_with(self.host.TAGGED, ("east", 1))
        for wrong in ([], [row, row], [(2, "south", *row[2:])]):
            cursor.fetchall.return_value = wrong
            with self.assertRaises(ValueError):
                self.host.capture(self.reader, self.db)
        self.reader.grants.revoke(self.reader.grant_id)
        self.db.execute.reset_mock()
        with self.assertRaises(ValueError):
            self.host.capture(self.reader, self.db)
        self.db.execute.assert_not_called()

    def test_both_versions_required(self):
        for revision, epoch, active, state in (
            (2, 1, True, "a"),
            (1, 3, True, "a"),
            (1, 1, False, "a"),
            (1, 1, True, "b"),
        ):
            first, second = MagicMock(), MagicMock()
            first.fetchall.return_value = [(revision, epoch, active)]
            second.fetchall.return_value = [(state,)]
            self.db.execute.side_effect = [first, second]
            self.assertEqual(self.host.admit(self.db, "versioned", "a", (1, 1)), "withheld")

    def test_busy_writer_and_unknown_methods(self):
        self.db.info.transaction_status.name = "INTRANS"
        with self.assertRaises(ValueError):
            self.host.admit(self.db, "versioned", "a", (1, 1))
        self.db.info.transaction_status.name = "IDLE"
        with self.assertRaises(ValueError):
            self.host.admit(self.db, "other", "a", (1, 1))
        self.db.transaction.assert_not_called()

    def test_failed_commit_is_not_success(self):
        self.db.execute.return_value.rowcount = 1
        self.db.transaction.return_value.__exit__.side_effect = RuntimeError("commit failed")
        with self.assertRaises(RuntimeError):
            self.host.admit(self.db, "direct", "a", (1, 1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--write-web", action="store_true")
    if parser.parse_args().write_web:
        update_web()
    unittest.main(argv=[sys.argv[0]])
