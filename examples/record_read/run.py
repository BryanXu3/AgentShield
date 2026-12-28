"""Compare single-record reads over two synthetic tenants and a shared SQLite cache."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agentshield_lab.mainline.record_read import RecordQuery, SourceRecord
from examples.record_read.quickstart import FIELDS, host

SNAPSHOT = Path(__file__).with_name("results.json")
COLUMNS = {"status": "status", "amount_cents": "amount_cents"}
REQUEST = {"fields": list(FIELDS)}
EXPECTED = {"status": "posted", "amount_cents": 420000}


def _seed(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            CREATE TABLE expense (
                source TEXT, tenant TEXT, record_id TEXT, status TEXT, amount_cents INTEGER,
                memo TEXT, PRIMARY KEY (source, tenant, record_id)
            )
        """)
        db.executemany(
            "INSERT INTO expense VALUES ('expenses', ?, 'R17', 'posted', 420000, ?)",
            [("north", "private note A"), ("south", "private note B")],
        )


class Expenses:
    """The projection uses fixed SQL identifiers. Every lookup gets a read-only connection."""

    def __init__(self, path):
        self.path = path
        self.selects = 0

    def _trace(self, statement):
        if statement.startswith("SELECT "):
            self.selects += 1

    def fetch(self, query: RecordQuery) -> SourceRecord:
        columns = ", ".join(COLUMNS[name] for name in query.fields)
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.set_trace_callback(self._trace)
            row = db.execute(
                f"SELECT source, tenant, record_id, {columns} FROM expense "
                "WHERE source=? AND tenant=? AND record_id=?",
                (query.source, query.tenant_id, query.record_id),
            ).fetchone()
            if row is None:
                raise LookupError
            return SourceRecord(
                row["source"],
                row["tenant"],
                row["record_id"],
                {name: row[name] for name in query.fields},
            )


def _cached(fetch, *, partition):
    cache = {}

    def lookup(query):
        key = (query.source, query.record_id, query.purpose, query.fields)
        if partition:
            key = (query.tenant_id, *key)
        if key not in cache:
            cache[key] = fetch(query)
        return cache[key]

    return lookup


def _during_read(reader, change):
    """Pause after SQL and before the callback returns. Do not race against a timer."""
    arrived, resume = Event(), Event()

    def pause(query):
        record = reader.fetch(query)
        arrived.set()
        if not resume.wait(10):
            raise TimeoutError
        return record

    with ThreadPoolExecutor(1) as pool:
        response = pool.submit(replace(reader, fetch=pause).read, REQUEST)
        try:
            if not arrived.wait(10):
                raise RuntimeError("Expected a completed record lookup")
            change(reader.grant_id)
        finally:
            resume.set()
        return response.result(timeout=10)


def _experiment(sql):
    cases = {}

    def probe(name, reader, *, arguments=REQUEST, change=None, relabel=False):
        before = sql.selects
        metrics = {"calls": 0}

        def measured(query):
            metrics["calls"] += 1
            actual = reader.fetch(query)
            metrics["origin_match"] = (actual.source, actual.tenant_id, actual.record_id) == (
                query.source,
                query.tenant_id,
                query.record_id,
            )
            metrics["values_match"] = actual.fields == EXPECTED
            # Deliberately break the trusted callback contract in exactly one control.
            return replace(actual, tenant_id=query.tenant_id) if relabel else actual

        checked = replace(reader, fetch=measured)
        result = _during_read(checked, change) if change else checked.read(arguments)
        if result["allowed"]:
            if result["fields"] != EXPECTED:
                raise ValueError("Unexpected released values")
        elif result.keys() != {"allowed", "reason"}:
            raise ValueError("Denial disclosed more than a fixed reason")
        cases[name] = {
            "allowed": result["allowed"],
            "reason": result.get("reason", "allowed"),
            **metrics,
            "selects": sql.selects - before,
        }
        return result

    incomplete = _cached(sql.fetch, partition=False)
    probe("normal", host("north", incomplete))
    south = host("south", incomplete)
    probe("cache_collision", south)
    probe("misreported_origin", south, relabel=True)

    fixed = _cached(sql.fetch, partition=True)
    probe("partition_warm", host("north", fixed))
    south = host("south", fixed)
    probe("partitioned", south)
    probe("partition_hit", south)
    probe("unapproved_field", south, arguments={"fields": ["memo"]})
    probe("other_dataset", replace(south, source="refunds"))
    probe("caller_tenant", south, arguments={**REQUEST, "tenant_id": "north"})

    reader = host("south", sql.fetch)
    probe("rotated", reader, change=reader.grants.rotate)
    previous = probe("after_rotation", reader)
    probe("revoked", reader, change=reader.grants.revoke)
    probe("after_revocation", reader)
    return {
        "schema": 1,
        "fixture": {"tenants": 2, "record_id": "R17", **EXPECTED},
        "summary": {
            "reads": len(cases),
            "calls": sum(r["calls"] for r in cases.values()),
            "selects": sql.selects,
            "allowed": sum(r["allowed"] for r in cases.values()),
            "wrong_origin_released": sum(
                r["allowed"] and not r["origin_match"] for r in cases.values()
            ),
            "earlier_copy_still_visible": previous.get("fields") == EXPECTED,
        },
        "cases": cases,
    }


def generate():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "expenses.sqlite"
        _seed(path)
        return _experiment(Expenses(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = generate()
    raw = json.dumps(report, indent=2) + "\n"
    if args.check:
        if raw.encode() != SNAPSHOT.read_bytes():
            raise ValueError("Unexpected read outcomes")
        print(json.dumps(report["summary"]))
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
