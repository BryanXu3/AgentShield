"""Read a stopped T-104 fixture with --inspect, or run the isolated interruption study."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.ticket_inspection import inspect_ticket
from research.ticket_delivery.inspection.interrupt import CUTS, EXIT_AT_CUT

SNAPSHOT = Path(__file__).with_name("results.json")
CASES = (
    *CUTS,
    "normal",
    "revoked_at_claim",
    "pending",
    "lost_ack",
    "closed",
    "reissued",
    "missing_file",
    "same_key_other_operation",
)


def make_fixture(folder: Path, case: str) -> None:
    writer = Path(__file__).with_name("interrupt.py")
    actor = "normal" if case in {"missing_file", "same_key_other_operation"} else case
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(writer), str(folder), actor],
        timeout=30,
        capture_output=True,
    )
    if result.returncode != (EXIT_AT_CUT if case in CUTS else 0):
        raise RuntimeError("Unexpected fixture exit")
    if case == "missing_file":
        (folder / "recipient.sqlite").unlink()
    if case == "same_key_other_operation":
        other = folder.with_name("different")
        make_fixture(other, "normal")
        shutil.copyfile(other / "recipient.sqlite", folder / "recipient.sqlite")


def snapshot(folder):
    return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.iterdir()}


def run_case(case: str) -> dict:
    with TemporaryDirectory() as scratch:
        folder = Path(scratch) / "original"
        make_fixture(folder, case)
        before = snapshot(folder)
        grant = t104_contracts()[2]
        report = inspect_ticket(folder, source_grant=grant)
        if report != inspect_ticket(folder, source_grant=grant) or before != snapshot(folder):
            raise ValueError("Inspection changed the snapshot or returned unstable codes")
        return asdict(report)


def generate() -> dict:
    return summarize({case: run_case(case) for case in CASES})


def summarize(cases: dict) -> dict:
    return {
        "schema": 1,
        "summary": {
            "cases": len(cases),
            "interruptions": len(CUTS),
            "live_permit_reviews": sum(r["advice"] == "review_live_permit" for r in cases.values()),
            "manual_reviews": sum(r["stage"] == "review" for r in cases.values()),
            "unchanged": len(cases),
        },
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inspect", type=Path, help="only read this stopped, trusted fixture")
    mode.add_argument("--case", choices=CASES, help="create and inspect one synthetic example")
    mode.add_argument("--check", action="store_true", help="rerun all examples and check bytes")
    parser.add_argument("--original-directory", type=Path, help="original path of a relocated copy")
    parser.add_argument("--source-version", type=int, help="trusted T-104 source grant version")
    args = parser.parse_args()
    if args.inspect is not None:
        grant = t104_contracts()[2]
        if args.source_version is not None:
            grant = replace(grant, version=args.source_version)
        result = inspect_ticket(
            args.inspect, source_grant=grant, original_directory=args.original_directory
        )
        print(json.dumps(asdict(result)))
        if result.stage == "review":
            raise SystemExit(2)
        return
    if args.original_directory is not None or args.source_version is not None:
        parser.error("Source context requires --inspect")
    if args.case:
        print(json.dumps(run_case(args.case)))
        return
    report = generate()
    raw = json.dumps(report, indent=2) + "\n"
    if args.check:
        if raw.encode() != SNAPSHOT.read_bytes():
            raise ValueError("Unexpected inspection outcomes")
        print(json.dumps(report["summary"]))
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
