"""Verify a co-located Project board capture or inspect one checked schedule offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from agentshield_lab.snapshot_file import write_snapshot  # noqa: E402
from research.project_gate.continuity import native, oracle, study  # noqa: E402
from research.project_gate.run import EFFECTS, PINNED, load, match  # noqa: E402

CAPTURE = HERE / "observations.json"
METHODS = ("point", "feed", "locked")


def verify_watch(key, expected, trial):
    """Require native watch observations independently of the recorded disposition."""
    rows = trial["methods"]["locked"]["attempts"]
    if type(rows) is not list or len(rows) != (2 if key == "duplicate" else 1):
        raise ValueError("Missing or extra publication attempt")
    reference = oracle.observations(expected)
    latest = reference["observer"]
    for number, attempt in enumerate(rows):
        facts = None
        if expected.revision is not None:
            facts = {
                "revision": expected.revision,
                "ended": expected.ended,
                "in_scope": (
                    "A" in latest["assignees"]
                    and latest["project"] == "lab"
                    and latest["state"] != "1_canceled"
                ),
                "same_projection": all(
                    latest[name] == reference["dispatch"][name]
                    for name in ("state", "date_deadline")
                ),
                "prior": "same" if number else "empty",
            }
        match(attempt["facts"], facts, key + " locked facts")


def verify_locks(locks):
    common = {
        "watch_after_rollback": [1, None],
        "blocked_sqlstate": "55P03",
        "after": oracle.observed(assignees="B"),
    }
    expected = {
        "edit_first": {
            **common,
            "decision": {"status": "stop", "reason": "removed"},
            "rows": [],
        },
        "board_first": {
            **common,
            "decision": {"status": "release", "reason": "current_and_continuous"},
            "rows": [{"state": oracle.OPEN, "date_deadline": oracle.DUE}],
        },
    }
    match(locks, expected, "Lock ordering and rollback observations")


def verify(capture):
    if type(capture) is not dict or capture.keys() != {"source", "instrument", "cases"}:
        raise ValueError("Unexpected capture shape")
    match(capture["source"], PINNED, "Odoo and PostgreSQL builds")
    match(capture["instrument"], native.instrument(), "Capture instrumentation")
    if type(capture["cases"]) is not dict or capture["cases"].keys() != {"trials", "locks"}:
        raise ValueError("Unexpected study evidence")
    trials, locks = capture["cases"]["trials"], capture["cases"]["locks"]
    verify_locks(locks)
    if type(trials) is not dict or trials.keys() != oracle.EXPECTED.keys():
        raise ValueError("Incomplete trial roster")
    for key, expected in oracle.EXPECTED.items():
        row = trials[key]
        match(row["native"], oracle.observations(expected), key + " ordinary task reads")
        match(row["late"], expected.late, key + " timing")
        verify_watch(key, expected, row)
    replay = study.run(study.Replay(trials))
    match(trials, replay, "Gateway, feed, decisions or actual board rows")
    counts = {method: dict.fromkeys(EFFECTS, 0) for method in METHODS}
    for key, row in replay.items():
        expected = oracle.EXPECTED[key]
        effects = {}
        for method in METHODS:
            effect = oracle.grade(expected, row["methods"][method])
            match(effect, getattr(expected, method), key + " " + method)
            effects[method] = effect
            counts[method][effect] += 1
        row.update(eligible=expected.eligible, effects=effects)
    return {"trials": replay, "counts": counts, "locks": locks}


def assets(capture, view, *, write=False):
    web = ROOT / "web"
    html = web / "continuity.html"
    raw = json.dumps(view, separators=(",", ":"))
    marker = f'data-snapshot="{hashlib.sha256(raw.encode()).hexdigest()}"'
    updated, number = re.subn(
        r'data-snapshot="[0-9a-f]{64}"', marker, html.read_text(encoding="utf-8")
    )
    if number != 1:
        raise ValueError("Missing unique continuity digest")
    for path, body in (
        (CAPTURE, json.dumps(capture, indent=2) + "\n"),
        (web / "continuity-data.js", f"window.CONTINUITY = {raw};\n"),
        (html, updated),
    ):
        if write:
            write_snapshot(path, body)
        if path.read_bytes() != body.encode():
            raise ValueError(f"Stale evidence in {path.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check", action="store_true", help="Recompute decisions and check web assets"
    )
    mode.add_argument("--case", choices=oracle.EXPECTED)
    mode.add_argument("--locks", action="store_true")
    mode.add_argument("--compare", type=Path, help="Compare a fresh native result with the archive")
    mode.add_argument("--publish", type=Path, help="Validate and update the local replay")
    args = parser.parse_args()
    capture = load(args.compare or args.publish or CAPTURE)
    view = verify(capture)
    if args.case:
        print(json.dumps({"case": args.case, **view["trials"][args.case]}, indent=2))
        return
    if args.locks:
        print(json.dumps(view["locks"], indent=2))
        return
    if args.compare:
        match(capture, load(CAPTURE), "Fresh native observations")
    else:
        assets(capture, view, write=bool(args.publish))
    print(f"Verified {len(view['trials'])} Project requests and two separate lock probes.")
    print(json.dumps(view["counts"], indent=2))


if __name__ == "__main__":
    main()
