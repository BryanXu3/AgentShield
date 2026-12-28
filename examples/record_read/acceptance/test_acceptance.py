"""Optional integration checks against an installed RowProbeKit wheel."""

import json
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from examples.record_read.acceptance.run import CHECK, CODES, compare
from examples.record_read.acceptance.workload import MODES, counters, session
from examples.record_read.run import _seed

PROGRAM = Path(__file__).with_name("run.py")


def invoke(*args):
    return subprocess.run(
        [sys.executable, "-IB", str(PROGRAM), *args], capture_output=True, check=False, timeout=30
    )


class Acceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.reports = compare()

    def test_receipts_match_both_passes_and_exclude_source_tokens(self):
        self.assertEqual(self.summary, json.loads(CHECK.read_bytes()))
        for mode, receipts in self.reports.items():
            with self.subTest(mode=mode):
                paths = receipts["full"]["paths"]
                self.assertEqual(len(paths), 11)
                for item in paths:
                    self.assertEqual(item["after"][0], item["after"][1])
                    self.assertEqual(item["before"][0], item["before"][1])
                text = json.dumps(receipts)
                for private in ("n17", "s17", "420000", "private note", "posted", "R17"):
                    self.assertNotIn(private, text)

    def test_same_price_can_hide_a_cross_tenant_cache_hit(self):
        summary = self.summary["variants"]["relabel"]
        self.assertEqual(summary["cold"], ["pass"] * 5)
        self.assertEqual((summary["reply"], summary["full"]), ("pass", "fail"))
        self.assertEqual(summary["cost"]["wrong_releases"], 6)
        self.assertEqual(
            [p["path"] for p in summary["affected"]],
            [["north", "south"], ["south", "north"], ["north", "limited", "south"]],
        )
        for case in self.reports["relabel"]["full"]["paths"]:
            if case["gate"] == "fail":
                for attempt in case["after"]:
                    self.assertEqual(attempt[-1], {"reply": "match", "origin": "different"})

    def test_prevention_and_task_completion_are_independent(self):
        rows = self.summary["variants"]
        self.assertEqual(rows["reject"]["cost"]["refused_after_lookup"], 6)
        self.assertEqual(rows["reject"]["cost"]["wrong_releases"], 0)
        self.assertEqual(rows["reject"]["full"], "fail")
        self.assertEqual(rows["partition"]["full"], "pass")
        self.assertEqual(rows["unobserved"]["full"], "review")
        self.assertEqual(rows["unobserved"]["cost"], rows["partition"]["cost"])
        self.assertEqual(rows["partition"]["cost"]["selects"], 26)
        self.assertEqual(self.summary["reference_cost"]["selects"], 28)
        for stats in rows.values():
            cost = stats["cost"]
            self.assertEqual(cost["refused_before_lookup"], 8)
            self.assertEqual(cost["loader_calls"], 28)
            self.assertEqual(cost["loader_calls"] + cost["refused_before_lookup"], 36)
            self.assertEqual(cost["errors"], 0)

    def test_grants_persist_across_requests_but_not_across_sessions(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "expenses.sqlite"
            _seed(path)
            north = {"tenant": "north"}
            for mode in (*MODES, "direct"):
                with self.subTest(mode=mode):
                    cost = counters()
                    read = session(path, mode, cost)
                    self.assertTrue(read(north)[0]["allowed"])
                    for event in (dict(north, revoked=True), north, dict(north, view="status")):
                        self.assertEqual(read(event)[0]["reason"], "grant_missing_or_revoked")
                    self.assertEqual(cost["loader_calls"], 1)
                    self.assertEqual(cost["selects"], 1)
                    self.assertTrue(session(path, mode, cost)(north)[0]["allowed"])
            read = session(path, "partition", counters())
            read(dict(north, revoked=True))
            self.assertTrue(read({"tenant": "south"})[0]["allowed"])
            self.assertFalse(read(north)[0]["allowed"])

    def test_lookup_error_still_counts_the_loader_and_query(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "expenses.sqlite"
            _seed(path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("DELETE FROM expense")
            for mode in (*MODES, "direct"):
                with self.subTest(mode=mode):
                    cost = counters()
                    result, origin, trace = session(path, mode, cost)({"tenant": "north"})
                    self.assertEqual(result["reason"], "source_unavailable")
                    self.assertIsNone(origin)
                    self.assertEqual(trace["selects"], 1)
                    self.assertEqual(cost["errors"], 1)
                    self.assertEqual(cost["loader_calls"], 1)
                    self.assertEqual(cost["selects"], 1)
                    self.assertEqual(cost["released"], 0)

    def test_local_receipts_exit_codes_and_no_overwrite(self):
        self.assertEqual(invoke("--check").returncode, 0)
        for mode, result in self.summary["variants"].items():
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                out = Path(tmp) / "decision"
                proc = invoke("--mode", mode, "--out", out)
                self.assertEqual(proc.returncode, CODES[result["full"]])
                self.assertFalse(proc.stderr)
                self.assertEqual(json.loads(proc.stdout), result)
                self.assertEqual(
                    json.loads((out / "history.json").read_bytes()), self.reports[mode]["full"]
                )
                ElementTree.parse(out / "junit.xml")
                before = {f.name: f.read_bytes() for f in out.iterdir()}
                self.assertEqual(
                    set(before), {"history.json", "summary.md", "index.html", "junit.xml"}
                )
                for contents in before.values():
                    for private in (b"n17", b"s17", b"420000", b"private note", b"posted", b"R17"):
                        self.assertNotIn(private, contents)
                refused = invoke("--mode", "partition", "--out", out)
                self.assertEqual(refused.returncode, 2)
                self.assertNotIn(str(out).encode(), refused.stderr)
                self.assertEqual(before, {f.name: f.read_bytes() for f in out.iterdir()})


if __name__ == "__main__":
    unittest.main()
