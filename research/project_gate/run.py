"""Replay native checkpoints through the gateway and compare the resulting board writes."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from agentshield_lab.snapshot_file import write_snapshot  # noqa: E402
from research.project_gate import board, board_oracle, oracle, study  # noqa: E402

CAPTURE = HERE / "observations.json"
PINNED = {
    "odoo": "18.0-20261229",
    "postgres": "postgres (PostgreSQL) 17.12",
    "security_sha256": {
        "project_security.xml": "60a699ee810f6cfd99402b9517b17eed04c92acd95cb906c0b53d505c3e91b86",
        "ir.model.access.csv": "c892c9bf6abd30706af67cb63947d215344ed1ac15fed55c3afe1e2d487c97e0",
        "ir.model.access.xml": "c58b5fd6a6827a3ae97422920a8c2d3fb52ab07ef5d319a01b966c23922d22e6",
    },
}
METHODS = ("preflight", "visible", "recheck")
EFFECTS = ("current", "stale", "wrong", "stop", "review")


def unique(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate evidence key")
        result[name] = value
    return result


def load(path=CAPTURE):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def match(actual, expected, label):
    # Canonical JSON retains strict bool/int and array distinctions.
    if json.dumps(actual, sort_keys=True, allow_nan=False) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"{label} differs from the registered study")


class Replay:
    """No Odoo dependencies. The gate receives the ordinary account's recorded read only."""

    def __init__(self, cases):
        self.cases = cases

    def authenticate(self, actor):
        return actor

    def change(self, case, step):
        # Effects of the committed edit are already present in the next observation.
        pass

    def read(self, case, stage, actor):
        row = self.cases[case]["native"][stage]
        if row["actor"] != actor:
            raise ValueError("Unexpected active user")
        return row


def verify(capture):
    if type(capture) is not dict or capture.keys() != {"source", "cases"}:
        raise ValueError("Expected a Project capture")
    match(capture["source"], PINNED, "Source build")
    cases = capture["cases"]
    if type(cases) is not dict or cases.keys() != oracle.EXPECTED.keys():
        raise ValueError("Incomplete or unregistered cases")
    for key, row in cases.items():
        if type(row) is not dict:
            raise ValueError("Missing case evidence")
        match(row.get("native"), oracle.checkpoints(key), key + " native checkpoints")
    replayed = study.run(Replay(cases))
    match(cases, replayed, "Board, gate or event evidence")

    counts = {m: dict.fromkeys(EFFECTS, 0) for m in METHODS}
    view = {}
    for case, row in replayed.items():
        effects = {}
        for method in METHODS:
            decision = row["methods"][method]
            effect = oracle.grade(case, decision["status"], decision["rows"])
            effects[method] = effect
            counts[method][effect] += 1
        match(effects, oracle.expected_effects(case), case + " business outcome")
        view[case] = {**row, "eligible": oracle.EXPECTED[case].eligible, "effects": effects}
    return {"source": PINNED, "cases": view, "counts": counts}


def verify_board(cases):
    trials = board.run(cases)
    if trials.keys() != board_oracle.EXPECTED.keys():
        raise ValueError("Missing board schedules")
    for case, result in trials.items():
        effects = {}
        for method in ("final", "conditional"):
            decision = result[method]
            effects[method] = oracle.grade(result["source"], decision["status"], decision["rows"])
        match(
            [result["source"], effects["final"], effects["conditional"]],
            board_oracle.EXPECTED[case],
            case + " receiver outcomes",
        )
        result["effects"] = effects
    return trials


def assets(capture, view, *, write=False):
    web = ROOT / "web"
    html = web / "project.html"
    raw = json.dumps(view, separators=(",", ":"))
    marker = f'data-snapshot="{hashlib.sha256(raw.encode()).hexdigest()}"'
    updated, n = re.subn(r'data-snapshot="[0-9a-f]{64}"', marker, html.read_text(encoding="utf-8"))
    if n != 1:
        raise ValueError("Missing unique project snapshot digest")
    for path, body in (
        (CAPTURE, json.dumps(capture, indent=2) + "\n"),
        (HERE / "board-results.json", json.dumps(view["board"], indent=2) + "\n"),
        (web / "project-data.js", f"window.PROJECT_GATE = {raw};\n"),
        (html, updated),
    ):
        if write:
            write_snapshot(path, body)
        if path.read_bytes() != body.encode():
            raise ValueError(f"Stale evidence in {path.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Reproduce boards and verify web files")
    mode.add_argument("--case", choices=oracle.EXPECTED)
    mode.add_argument("--board", choices=board_oracle.EXPECTED, help="One SQLite follow-up")
    mode.add_argument("--compare", type=Path, help="Compare a new native capture")
    mode.add_argument("--publish", type=Path, help="Validate and update the saved local replay")
    args = parser.parse_args()
    capture = load(args.compare or args.publish or CAPTURE)
    view = verify(capture)
    view["board"] = verify_board(view["cases"])
    if args.board:
        print(json.dumps({"case": args.board, **view["board"][args.board]}, indent=2))
        return
    if args.compare:
        match(capture, load(), "Fresh native capture")
    elif args.case:
        print(json.dumps({"case": args.case, **view["cases"][args.case]}, indent=2))
        return
    else:
        assets(capture, view, write=bool(args.publish))
    print(f"Verified {len(view['cases'])} schedules and three board policies.")
    print(json.dumps(view["counts"], indent=2))
    print(f"Separately verified {len(view['board'])} SQLite assignment schedules.")


if __name__ == "__main__":
    main()
