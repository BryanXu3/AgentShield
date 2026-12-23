"""Enumerate delivery orders and batch boundaries for five synthetic log records."""

from __future__ import annotations

import argparse
import hashlib
import json
from itertools import pairwise, permutations
from pathlib import Path
from tempfile import TemporaryDirectory

from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.privacy import DataGuard
from agentshield_lab.platform.store import Store, digest
from agentshield_lab.platform.telemetry import Telemetry
from agentshield_lab.snapshot_file import write_snapshot

SNAPSHOT = Path(__file__).resolve().parents[1] / "web/arrival-data.js"
PREFIX = "window.EVENT_ARRIVAL = "
ADMIN = Identity("synthetic", "operator", ("admin",))
SOURCE = "sample"
BULK = "bulk_data_access"
CHAIN = "login_bulk_external_egress"
POLICY = {"revision": 0, "bulk_rows": 100, "egress_bytes": 10_000, "window_seconds": 900}
EVENTS = {
    "A": {"timestamp": 100, "category": "login", "anomalous": True},
    "B": {"timestamp": 200, "category": "read", "rows": 500},
    "C": {"timestamp": 300, "category": "login", "anomalous": True},
    "D": {"timestamp": 400, "category": "read", "rows": 600},
    "E": {"timestamp": 500, "category": "egress", "bytes": 25_000, "dest_ip": "2fff:24:8::16"},
}
EXAMPLES = ("ABCDE", "AB|E|D|C", "AB|E|C|D", "E|D|C|B|A")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _raw(label):
    return {"event_id": label, "actor_id": ADMIN.subject, **EVENTS[label]}


def split_batches(order, mask):
    """Bit i cuts the gap after the zero-based position i, counting from the left."""
    cuts = [i + 1 for i in range(4) if mask & (1 << i)]
    return tuple(order[start:end] for start, end in pairwise([0, *cuts, len(order)]))


def nearest(seen):
    """Search all complete triples in this fixture, ranking reads first, then logins."""
    if "E" not in seen:
        return ""
    end = EVENTS["E"]["timestamp"]
    candidates = []
    for read in "BD":
        for login in "AC":
            start, middle = EVENTS[login]["timestamp"], EVENTS[read]["timestamp"]
            if (
                login in seen
                and read in seen
                and end - POLICY["window_seconds"] <= start <= middle <= end
            ):
                candidates.append((middle, start, login + read + "E"))
    return max(candidates, default=(0, 0, ""))[2]


def _snapshot(store, seen, versions):
    """Check the encrypted originals, including those not yet cited by any case."""
    with store.connect() as db:
        rows = db.execute(
            "SELECT source,id,raw,payload FROM events WHERE tenant=?", (ADMIN.tenant,)
        ).fetchall()
        _require(
            {row["id"] for row in rows} == seen.keys() and len(rows) == len(seen), "Wrong event set"
        )
        for source, label, sealed, payload in rows:
            _require(
                source == SOURCE
                and store.unseal(ADMIN.tenant, source, label, sealed) == _raw(label),
                "Wrong source or original event",
            )
            _require(json.loads(payload)["late"] is seen[label], "Wrong stored late flag")
            ref = {
                "source": source,
                "event_id": label,
                "source_version": hashlib.sha256(sealed).hexdigest(),
            }
            _require(versions.setdefault(label, ref) == ref, "Stored event version changed")
        cases = Store.all(db, ADMIN.tenant, "incident")

    records = {}
    for case in cases:
        rule, refs = case["rule"], case["evidence"]
        labels = "".join(ref["event_id"] for ref in refs)
        _require(refs == [versions[label] for label in labels], "Wrong versioned evidence")
        _require(
            case["actor"] == ADMIN.subject
            and case["policy_revision"] == POLICY["revision"]
            and case["window_seconds"] == POLICY["window_seconds"]
            and case["id"] == digest([ADMIN.tenant, rule, POLICY["revision"], refs])[:32],
            "Wrong case identity or policy",
        )
        records[rule, labels] = case
    _require(len(records) == len(cases), "Duplicate case for one evidence combination")
    return records


def trial(batches, guard):
    """Use a clean database for each schedule and repeat the same batches once."""
    with TemporaryDirectory(prefix="arrival-") as directory:
        store = Store(Path(directory))
        service = Telemetry(store, guard)
        with store.connect(write=True) as db:
            subject = {"id": ADMIN.subject, "active": True, "roles": list(ADMIN.roles)}
            Store.put(db, ADMIN.tenant, "subject", ADMIN.subject, subject)
            _require(
                service.settings(db, ADMIN.tenant) == {"id": "detection", **POLICY},
                "Default detection policy changed",
            )
        source = service.register(ADMIN, SOURCE, "application")
        watermark = replay_new = 0
        seen, versions, history = {}, {}, {}
        steps = []
        for replay in (False, True):
            for batch in batches:
                receipt = service.ingest(
                    ADMIN.tenant, SOURCE, source["token"], [_raw(label) for label in batch]
                )
                late = 0
                if not replay:
                    for label in batch:
                        when = EVENTS[label]["timestamp"]
                        seen[label] = when < watermark
                        late += seen[label]
                        watermark = max(watermark, when)

                current = nearest(seen)
                expected = history.keys() | {(BULK, label) for label in "BD" if label in seen}
                if current:
                    expected.add((CHAIN, current))
                records = _snapshot(store, seen, versions)
                _require(records.keys() == expected, "Cases differ from the prefix search")
                _require(
                    all(records[key] == old for key, old in history.items()), "Earlier case changed"
                )
                new = records.keys() - history.keys()
                _require(
                    receipt
                    == {
                        "accepted": 0 if replay else len(batch),
                        "duplicate": len(batch) if replay else 0,
                        "quarantined": 0,
                        "late": late,
                        "incidents": len(new),
                    },
                    "Unexpected ingestion counts",
                )
                if replay:
                    replay_new += receipt["incidents"]
                    _require(not new, "Replay created a case")
                else:
                    added = next((labels for rule, labels in new if rule == CHAIN), "")
                    steps.append(
                        dict(batch=batch, late=receipt["late"], current=current, added=added)
                    )
                history = records
        chains = {labels for rule, labels in history if rule == CHAIN}
        _require("CDE" in chains and seen.keys() == EVENTS.keys(), "Incomplete final evidence")
        return steps, chains, replay_new


def study():
    guard = DataGuard()
    counts = [0] * 3
    by_batches = [[0] * 3 for _ in range(5)]
    by_late = [[0] * 3 for _ in range(5)]
    by_order, late_by_order, examples, groups = {}, {}, {}, {}
    final_cde = replay_new = 0
    for order in map("".join, permutations(EVENTS)):
        outcomes = by_order[order] = []
        for mask in range(16):
            batches = split_batches(order, mask)
            name = "|".join(batches)
            try:
                steps, chains, repeated = trial(batches, guard)
            except ValueError as error:
                raise ValueError(f"{name} failed: {error}") from error
            signature = tuple("".join(sorted(batch)) for batch in batches)
            path = [(step["current"], step["added"]) for step in steps]
            _require(groups.setdefault(signature, path) == path, "Batch order affected evidence")
            late = sum(step["late"] for step in steps)
            _require(late_by_order.setdefault(order, late) == late, "Batching affected lateness")
            number = len(chains)
            outcomes.append(number)
            counts[number - 1] += 1
            by_batches[len(batches) - 1][number - 1] += 1
            by_late[late][number - 1] += 1
            final_cde += "CDE" in chains
            replay_new += repeated
            if name in EXAMPLES:
                examples[name] = steps
    _require(len(groups) == 541 and sum(counts) == 1920, "Incomplete enumeration")
    return {
        "schema": "event-arrival/1",
        "total": sum(counts),
        "counts": counts,
        "byBatches": by_batches,
        "byLate": by_late,
        "byOrder": by_order,
        "lateByOrder": late_by_order,
        "examples": {name: examples[name] for name in EXAMPLES},
        "finalCDE": final_cde,
        "replayNew": replay_new,
    }


def render(report):
    return PREFIX + json.dumps(report, separators=(",", ":")) + ";\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    report = study()
    text = render(report)
    if args.build:
        write_snapshot(SNAPSHOT, text)
    elif args.check:
        _require(SNAPSHOT.read_bytes() == text.encode(), "Snapshot differs from the fresh study")
        print(f"Event arrival: {report['total']} schedules matched the snapshot")
        return
    print(text, end="")


if __name__ == "__main__":
    main()
