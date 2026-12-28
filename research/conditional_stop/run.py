"""Race an explicit administrator stop with one delayed local inbox write."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from research.commit_guard.oracle import compare
from research.conditional_stop.faults import run_crash, run_race
from research.conditional_stop.oracle import order_model, summarize, validate
from research.conditional_stop.study import run_control, run_order, run_pending, run_regrant

SNAPSHOT = Path(__file__).resolve().with_name("results.json")


def generate() -> dict:
    data = {
        "pending": [run_pending(cut) for cut in ("after_effect", "before_commit")],
        "orders": [run_order(order) for order in ("SD", "DS")],
        "races": [run_race(first) for first in ("stop", "delivery")],
        "crashes": [run_crash(cut) for cut in ("after_revoke", "after_proof", "after_commit")],
        "regrants": [run_regrant(history) for history in ("stopped", "retired", "delivered")],
        "controls": [
            run_control(case)
            for case in (
                "wrong_permit",
                "wrong_body",
                "missing_enrollment",
                "damaged_witness",
                "abort_insert",
                "ignore_insert",
            )
        ],
    }
    report = {"schema": 1, "summary": summarize(data), **data}
    validate(report)
    return report


def encode(report: dict) -> bytes:
    return (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()


def read_snapshot(path: Path) -> dict:
    raw = path.read_bytes()
    report = json.loads(raw)
    validate(report)
    if raw != encode(report):
        raise ValueError("Expected canonical JSON without duplicate keys")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="run and compare saved observations")
    mode.add_argument("--recount", action="store_true", help="validate stored results")
    mode.add_argument("--write", action="store_true", help="replace only this study's snapshot")
    mode.add_argument("--order", choices=("SD", "DS"), help="compare policies for one order")
    args = parser.parse_args()
    if args.order:
        row = run_order(args.order)
        compare(row, order_model(args.order))
        print(encode(row).decode(), end="")
        return
    report = read_snapshot(SNAPSHOT) if args.recount else generate()
    if args.check:
        compare(read_snapshot(SNAPSHOT), report)
        if SNAPSHOT.read_bytes() != encode(report):
            raise ValueError("Fresh results differ from saved evidence")
    elif args.write:
        SNAPSHOT.write_bytes(encode(report))
    print(json.dumps(report["summary"], indent=2))
    if args.check:
        print(
            "Verified 2 pending cases, 2 orders, 2 races, "
            "3 admin crashes, 3 regrants and 6 controls."
        )


if __name__ == "__main__":
    main()
