"""Run the recipient commit experiment using Python's standard library only."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from research.commit_guard.contention import run_contention
from research.commit_guard.oracle import compare, order_model, summarize, validate
from research.commit_guard.orders import interleavings, run_order
from research.commit_guard.recovery import CHANGES, CUTS, run_recovery

SNAPSHOT = Path(__file__).with_name("results.json")


def generate() -> dict:
    orders = [run_order(order) for order in interleavings()]
    recovery = [run_recovery(cut, change) for cut in CUTS for change in CHANGES]
    report = {
        "schema": 1,
        "summary": summarize(orders, recovery),
        "orders": orders,
        "recovery": recovery,
        "contention": run_contention(),
    }
    validate(report)
    return report


def encode(report: dict) -> bytes:
    return (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()


def read_snapshot(path: Path) -> dict:
    raw = path.read_bytes()
    stored = json.loads(raw)
    validate(stored)
    if raw != encode(stored):
        raise ValueError("Expected canonical JSON without duplicate keys")
    return stored


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true", help="run all trials and compare the snapshot"
    )
    mode.add_argument("--write", action="store_true", help="regenerate the checked-in snapshot")
    mode.add_argument(
        "--recount", action="store_true", help="check saved evidence without rerunning"
    )
    mode.add_argument("--order", choices=interleavings(), help="run all policies for one order")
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
            raise ValueError("Fresh snapshot differs from results.json")
    elif args.write:
        SNAPSHOT.write_bytes(encode(report))
    print(json.dumps(report["summary"], indent=2))
    if args.check:
        print("Verified 10 orders, 9 recovery scenarios (18 killed workers) and one retry race.")


if __name__ == "__main__":
    main()
