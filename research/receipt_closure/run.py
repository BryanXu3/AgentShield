"""Reproduce recipient closure with temporary databases and Python's standard library."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from research.commit_guard.oracle import compare
from research.commit_guard.oracle import validate as validate_original
from research.commit_guard.recovery import CHANGES, CUTS
from research.receipt_closure.contention import run_proof_crash, run_race
from research.receipt_closure.oracle import order_model, summarize, validate
from research.receipt_closure.study import interleavings, run_order, run_recovery

SNAPSHOT = Path(__file__).resolve().with_name("results.json")
PREVIOUS = SNAPSHOT.parent.parent / "commit_guard/results.json"


def compare_original(report: dict) -> None:
    previous = json.loads(PREVIOUS.read_bytes())
    validate_original(previous)
    for row, old in zip(report["recovery"], previous["recovery"], strict=True):
        compare([row["cut"], row["change"]], [old["cut"], old["change"]])
        compare(row["baseline"], old["runs"]["commit_guard"])


def generate() -> dict:
    recovery = [run_recovery(cut, change) for cut in CUTS for change in CHANGES]
    orders = [run_order(order) for order in interleavings()]
    report = {
        "schema": 1,
        "summary": summarize(recovery, orders),
        "recovery": recovery,
        "orders": orders,
        "contention": [run_race(winner) for winner in ("delivery", "revocation")],
        "proof_crashes": [run_proof_crash(cut) for cut in ("before_commit", "after_commit")],
    }
    validate(report)
    compare_original(report)
    return report


def encode(report: dict) -> bytes:
    return (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()


def read_snapshot(path: Path) -> dict:
    raw = path.read_bytes()
    report = json.loads(raw)
    validate(report)
    compare_original(report)
    if raw != encode(report):
        raise ValueError("Expected canonical JSON without duplicate keys")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="rerun and compare all evidence")
    mode.add_argument("--recount", action="store_true", help="recompute from stored evidence")
    mode.add_argument("--write", action="store_true", help="replace only this study's snapshot")
    mode.add_argument("--order", choices=interleavings(), help="execute one delayed delivery order")
    args = parser.parse_args()
    if args.order:
        result = run_order(args.order)
        compare(result, order_model(args.order))
        print(encode(result).decode(), end="")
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
        print("Verified 9 recovery cases, 20 event orders, 2 writer races and 2 proof crashes.")


if __name__ == "__main__":
    main()
