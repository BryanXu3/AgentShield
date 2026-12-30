"""Verify saved grant observations and browser data, or compare a new PostgreSQL capture."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from agentshield_lab.snapshot_file import write_snapshot  # noqa: E402
from research.project_gate.grant import board, fixture, oracle  # noqa: E402
from research.project_gate.run import load, match  # noqa: E402

CAPTURE = HERE / "observations.json"


def verify(capture):
    job = fixture.approved()
    match(asdict(job), oracle.JOB, "Frozen gateway decision")
    header = {
        "postgres": "17.12",
        "isolation": "read committed",
        "instrument": fixture.instrument(),
        "approval": asdict(job),
    }
    if type(capture) is not dict or capture.keys() != {*header, "trials", "probes"}:
        raise ValueError("Unexpected study structure")
    match({k: capture[k] for k in header}, header, "Server, inputs and capture instrumentation")
    match(capture["probes"], oracle.expected_probes(), "Grant conflicts and visibility")
    trials = capture["trials"]
    if type(trials) is not dict or trials.keys() != oracle.EXPECTED.keys():
        raise ValueError("Unexpected schedules")
    counts = {method: dict.fromkeys(oracle.EFFECTS, 0) for method in oracle.METHODS}
    view = {}
    for key, plan in oracle.EXPECTED.items():
        arms = trials[key]
        if type(arms) is not dict or arms.keys() != set(oracle.METHODS):
            raise ValueError("Unexpected set of policies")
        effects = {}
        for method, predicted in zip(oracle.METHODS, plan.effects, strict=True):
            result = arms[method]
            observed = getattr(plan, method)
            match(result["attempt"]["seen"], observed, f"{key} {method} grant")
            seen = board.Permission(**observed) if observed else None
            decision = board.decide(job, seen)
            inserted = decision.status == "release"
            expected = {
                "changes": [{"phase": phase, "grant": g} for phase, g in plan.transitions],
                "attempt": {"seen": observed, **asdict(decision)},
                "outside": oracle.sample(plan.authority),
                "committed": oracle.sample(plan.authority, inserted),
                "final": oracle.sample(oracle.V2 if key == "after" else plan.authority, inserted),
            }
            match(result, expected, f"{key} {method} replay and board")
            effect = oracle.grade(plan.required, result)
            match(effect, predicted, f"{key} {method} effect")
            effects[method] = effect
            counts[method][effect] += 1
        view[key] = {"required": plan.required, "methods": arms, "effects": effects}
    probes = capture["probes"]
    return {
        "approval": asdict(job),
        "trials": view,
        "counts": counts,
        "probes": probes,
        "probe_effects": {name: oracle.grade_probe(probe) for name, probe in probes.items()},
    }


def assets(capture, view, *, write=False):
    web = ROOT / "web"
    page = web / "grant.html"
    raw = json.dumps(view, separators=(",", ":"))
    marker = f'data-snapshot="{hashlib.sha256(raw.encode()).hexdigest()}"'
    updated, changes = re.subn(
        r'data-snapshot="[0-9a-f]{64}"', marker, page.read_text(encoding="utf-8")
    )
    if changes != 1:
        raise ValueError("Missing unique snapshot digest")
    for path, content in (
        (CAPTURE, json.dumps(capture, indent=2) + "\n"),
        (web / "grant-data.js", f"window.GRANT_STUDY = {raw};\n"),
        (page, updated),
    ):
        if write:
            write_snapshot(path, content)
        if path.read_bytes() != content.encode():
            raise ValueError(f"Stale evidence in {path.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Check offline decisions and snapshots")
    mode.add_argument("--case", choices=oracle.EXPECTED)
    mode.add_argument("--probe", choices=oracle.expected_probes())
    mode.add_argument("--compare", type=Path, help="Compare a fresh capture with the archive")
    mode.add_argument("--publish", type=Path, help="Regenerate local assets after review")
    args = parser.parse_args()
    capture = load(args.compare or args.publish or CAPTURE)
    view = verify(capture)
    if args.case:
        print(json.dumps({"case": args.case, **view["trials"][args.case]}, indent=2))
        return
    if args.probe:
        print(json.dumps({"probe": args.probe, **view["probes"][args.probe]}, indent=2))
        return
    if args.compare:
        match(capture, load(CAPTURE), "New PostgreSQL observations")
    assets(capture, view, write=bool(args.publish))
    print(f"Verified {len(view['trials'])} schedules per policy and {len(view['probes'])} probes.")
    print(json.dumps(view["counts"], indent=2))


if __name__ == "__main__":
    main()
