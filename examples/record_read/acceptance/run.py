"""Run RowProbeKit against the real record reader with fresh per-path caches."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from examples.record_read.acceptance.workload import MODES, counters, plan, session
from examples.record_read.run import _seed

try:
    from rowprobekit import HistoryTrial, InputError, denied, ok, save_history, unavailable
except ImportError:
    print("Install the optional RowProbeKit wheel described in README.md", file=sys.stderr)
    raise SystemExit(2) from None

CHECK = Path(__file__).with_name("results.json")
CODES = {"pass": 0, "fail": 1, "review": 3}


def capture(path, trial, mode):
    counts = counters()

    def factory():
        read = session(path, mode, counts)

        def step(event):
            result, evidence, _ = read(event)
            if result["allowed"]:
                return ok(result["fields"], evidence)
            if result["reason"] in ("grant_unavailable", "source_unavailable"):
                return unavailable()
            return denied()

        return step

    return trial.capture(mode, factory), dict(counts)


def compare(modes=MODES):
    trial = HistoryTrial(plan())
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "fixture.sqlite3"
        _seed(path)
        before, cost = capture(path, trial, "direct")
        controls, reports = {}, {}
        for mode in modes:
            after, counts = capture(path, trial, mode)
            reports[mode] = both = trial.assess_both(before, after)
            paths = both["full"]["paths"]
            controls[mode] = {
                "reply": both["reply"]["verdict"],
                "full": both["full"]["verdict"],
                "cost": counts,
                "cold": [p["gate"] for p in paths if len(p["path"]) == 1],
                "affected": [
                    {"path": p["path"], "gate": p["gate"]} for p in paths if p["gate"] != "pass"
                ],
            }
        return {
            "schema": "record-acceptance/1",
            "synthetic": True,
            "plan_sha256": trial.digest,
            "paths": len(trial.paths),
            "reference_cost": cost,
            "variants": controls,
        }, reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument(
        "--out", type=Path, help="New directory for the redacted RowProbeKit receipt"
    )
    args = parser.parse_args()
    if (args.out and not args.mode) or (args.mode and args.check):
        parser.error("Use --check on its own or --mode with an optional --out")
    summary, receipts = compare([args.mode] if args.mode else MODES)
    if args.mode:
        result = summary["variants"][args.mode]
        if args.out:
            try:
                save_history(receipts[args.mode]["full"], args.out)
            except (InputError, OSError):
                print("Use a new local output directory", file=sys.stderr)
                return 2
        print(json.dumps(result, indent=2))
        return CODES[result["full"]]
    data = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    if args.check:
        if data.encode() != CHECK.read_bytes():
            raise SystemExit("Release observations differ from the recorded controls")
        print("Verified four expense controls against the uncached reference")
    else:
        print(data, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
