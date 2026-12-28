"""Reproduce synthetic T-104 recovery cases. No live queue or caller clock is accepted."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from research.ticket_delivery.recovery.study import CASES, INTERRUPTED, run_case

SNAPSHOT = Path(__file__).with_name("results.json")


def generate():
    cases = {case: run_case(case) for case in CASES}
    return {
        "schema": 1,
        "summary": {
            "cases": len(cases),
            "process_exits": len(INTERRUPTED),
            "live_claims_preserved": sum(r.get("state") == "claimed" for r in cases.values()),
            "batch_other_changes": int(cases["batch"]["other_changed"]),
            "targeted_other_changes": sum(
                row["other_changed"] for case, row in cases.items() if case != "batch"
            ),
            "racing_supervisors": cases["race"]["callers"],
            "race_expiries": cases["race"]["expiries"],
        },
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--case", choices=CASES, help="run a single isolated case")
    mode.add_argument("--check", action="store_true", help="verify the committed evidence")
    args = parser.parse_args()
    if args.case:
        print(json.dumps(run_case(args.case), indent=2))
        return
    report = generate()
    raw = json.dumps(report, indent=2) + "\n"
    if args.check:
        if raw.encode() != SNAPSHOT.read_bytes():
            raise ValueError("Unexpected recovery outcomes")
        print(json.dumps(report["summary"]))
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
