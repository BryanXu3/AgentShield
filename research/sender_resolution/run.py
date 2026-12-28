"""Reproduce sender resolution on synthetic, temporary SQLite files."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from research.commit_guard.oracle import compare
from research.commit_guard.recovery import CHANGES, CUTS
from research.sender_resolution.oracle import recovery_model, summarize, validate
from research.sender_resolution.study import run_control, run_crash, run_race, run_recovery

HOME = Path(__file__).resolve().parent
SNAPSHOT = HOME / "results.json"


def check_baselines(rows: list[dict]) -> None:
    original = json.loads((HOME.parent / "commit_guard/results.json").read_bytes())
    previous = json.loads((HOME.parent / "receipt_closure/results.json").read_bytes())
    for row, old, prior in zip(rows, original["recovery"], previous["recovery"], strict=True):
        for baseline in (old, prior):
            compare([row["cut"], row["change"]], [baseline["cut"], baseline["change"]])
        lookup = old["runs"]["lookup_only"]
        compare([row["lookup_only"], row["lookup_effects"]], [lookup["queue"], lookup["effects"]])
        compare(prior["baseline"], old["runs"]["commit_guard"])
        compare(
            [row["prior_retry"], row["prior_effects"], bool(row["prior_retries"])],
            [prior["queue"], prior["effects"], prior["baseline"]["replayed"]],
        )


def generate() -> dict:
    rows = [run_recovery(cut, change) for cut in CUTS for change in CHANGES]
    report = {
        "schema": 1,
        "summary": summarize(rows),
        "recovery": rows,
        "crashes": [
            run_crash(outcome, cut)
            for outcome in ("delivered", "not_delivered")
            for cut in ("before_commit", "after_commit")
        ],
        "contention": [run_race(e) for e in ("receipt", "revoked", "superseded", "pending")],
        "controls": [
            run_control(case)
            for case in (
                "missing_enrollment",
                "missing_binding",
                "changed_item",
                "wrong_proof",
                "wrong_receipt",
                "ordinary_reconcile",
            )
        ],
    }
    validate(report)
    check_baselines(rows)
    return report


def encode(report: dict) -> bytes:
    return (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()


def read_snapshot(path: Path) -> dict:
    raw = path.read_bytes()
    report = json.loads(raw)
    validate(report)
    check_baselines(report["recovery"])
    if raw != encode(report):
        raise ValueError("Expected canonical JSON without duplicate keys")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="compare fresh results byte for byte")
    mode.add_argument("--recount", action="store_true", help="validate saved observations")
    mode.add_argument("--write", action="store_true", help="replace this study's snapshot")
    mode.add_argument("--case", nargs=2, metavar=("CUT", "CHANGE"), help="run one recovery pair")
    args = parser.parse_args()
    if args.case:
        cut, change = args.case
        if cut not in CUTS or change not in CHANGES:
            parser.error(f"Select one of {CUTS} and one of {tuple(CHANGES)}")
        row = run_recovery(cut, change)
        compare(row, recovery_model(cut, change))
        print(encode(row).decode(), end="")
        return
    report = read_snapshot(SNAPSHOT) if args.recount else generate()
    if args.check:
        compare(read_snapshot(SNAPSHOT), report)
        if SNAPSHOT.read_bytes() != encode(report):
            raise ValueError("Fresh results differ from the stored snapshot")
    elif args.write:
        SNAPSHOT.write_bytes(encode(report))
    print(json.dumps(report["summary"], indent=2))
    if args.check:
        print("Verified 9 recovery pairs, 4 sender commit crashes, 4 races and 6 controls.")


if __name__ == "__main__":
    main()
