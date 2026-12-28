"""Observe which synthetic record was actually selected in a shared application cache."""

from __future__ import annotations

import argparse
import json
import sys
from copy import copy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from agentshield_lab.mainline.record_selection import RecordSelection
from examples.record_read.quickstart import host
from examples.record_read.run import EXPECTED, REQUEST, Expenses, _seed

SNAPSHOT = Path(__file__).with_name("results.json")


def _matches(row, query):
    return (row.source, row.tenant_id, row.record_id) == (
        query.source,
        query.tenant_id,
        query.record_id,
    )


class ExpenseSession:
    """One trusted fixture cache. Both tenants have separate host-approved reads."""

    def __init__(self, path):
        self.sql = Expenses(path)
        self._rows = {}
        self.peer = host("north", self._load)

    def _load(self, query):
        row = self.sql.fetch(query)
        self._rows[query] = row
        return row

    def one(self, query):
        return (self._rows[query] if query in self._rows else self._load(query),)

    def unpartitioned(self, query):
        # Controlled cache fault. Ignore only tenant, keep the original labels.
        return tuple(
            row
            for key, row in self._rows.items()
            if replace(key, tenant_id=query.tenant_id) == query
        )

    def fresh_pair(self, query):
        # Only the trusted harness schedules the independent companion read.
        peer = self.peer.read({"fields": list(query.fields)})
        if not peer["allowed"]:
            raise LookupError
        other = self._rows[replace(query, tenant_id=self.peer.task.tenant_id)]
        return other, self._load(query)


def _baseline(reader, session):
    """Repeat the earlier faulty adapter on a real warm cache, before installing selection."""
    observed = {}

    def relabel(query):
        (actual,) = session.unpartitioned(query)
        observed["origin_match"] = _matches(actual, query)
        observed["values_match"] = actual.fields == EXPECTED
        return replace(actual, tenant_id=query.tenant_id)

    result = replace(reader, fetch=relabel).read(REQUEST)
    return {**observed, "allowed": result["allowed"]}


def _first(choices):
    return choices[0]


def _last(choices):
    return choices[-1]


def _fail(_):
    raise RuntimeError("synthetic application failure")


def compare(session):
    if not session.peer.read(REQUEST)["allowed"]:
        raise RuntimeError("Missing authorized warmup")
    warmup = session.sql.selects
    reader = host("south", RecordSelection(session.one, _first))
    baseline = _baseline(reader, session)
    cases = {}

    def probe(name, load, choose, *, arguments=REQUEST, revoke=False):
        start = session.sql.selects
        report = {"loaded": 0, "matches": 0, "selected": "none"}
        values_match = True

        def loaded(query):
            nonlocal values_match
            rows = tuple(load(query))
            report["loaded"] = len(rows)
            report["matches"] = sum(_matches(row, query) for row in rows)
            values_match = all(row.fields == EXPECTED for row in rows)
            return rows

        select = RecordSelection(loaded, choose)

        def observed(query):
            # Trusted observation of the resolved row, independent of the chooser.
            row = select(query)
            report["selected"] = "requested" if _matches(row, query) else "other"
            if revoke:
                reader.grants.revoke(reader.grant_id)
            return row

        result = replace(reader, fetch=observed).read(arguments)
        if not values_match:
            raise ValueError("Unexpected fixture values")
        if result["allowed"]:
            if result["fields"] != EXPECTED:
                raise ValueError("Unexpected released values")
        elif result.keys() != {"allowed", "reason"}:
            raise ValueError("Unexpected denial output")
        cases[name] = {
            "selects": session.sql.selects - start,
            **report,
            "allowed": result["allowed"],
            "reason": result.get("reason", "allowed"),
        }

    # Only the companion row is warm. Every first comparison sees the same entry.
    probe("cache_collision", session.unpartitioned, _first)
    probe("copied_choice", session.unpartitioned, lambda choices: copy(choices[0]))
    prior = []

    def remember(choices):
        prior.append(choices[0])
        return choices[0]

    probe("partitioned", session.one, remember)
    probe("prior_choice", session.one, lambda _: prior[0])
    probe("cache_hit", session.one, _first)
    probe("pair_wrong", session.fresh_pair, _first)
    probe("pair_right", session.fresh_pair, _last)
    probe("cached_pair_wrong", session.unpartitioned, _first)
    probe("cached_pair_right", session.unpartitioned, _last)
    probe("no_choice", session.unpartitioned, lambda _: None)
    probe("no_candidates", lambda _: (), _fail)
    probe("load_error", _fail, _first)
    probe("selector_error", session.one, _fail)
    probe("unapproved_field", session.one, _first, arguments={"fields": ["memo"]})
    probe("revoked", session.one, _first, revoke=True)
    return {
        "schema": 1,
        "fixture": {"tenants": 2, "record_id": "R17", **EXPECTED},
        "legacy_relabel": baseline,
        "summary": {
            "cases": len(cases),
            "warmup_selects": warmup,
            "selects": session.sql.selects,
            "allowed": sum(r["allowed"] for r in cases.values()),
            "wrong_releases": sum(
                r["allowed"] and r["selected"] != "requested" for r in cases.values()
            ),
            "both_loaded": sum(r["loaded"] == 2 for r in cases.values()),
        },
        "cases": cases,
    }


def generate():
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "expenses.sqlite"
        _seed(path)
        return compare(ExpenseSession(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = generate()
    raw = json.dumps(report, indent=2) + "\n"
    if args.check:
        if raw.encode() != SNAPSHOT.read_bytes():
            raise ValueError("Unexpected selection results")
        print(json.dumps(report["summary"]))
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
