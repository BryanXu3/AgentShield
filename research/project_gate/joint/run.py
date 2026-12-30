"""Recheck the 18 common schedules, separate transaction probes and read-time controls."""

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

from agentshield_lab.mainline import project_publication as task  # noqa: E402
from agentshield_lab.mainline.project_gate import SummaryDecision  # noqa: E402
from agentshield_lab.snapshot_file import write_snapshot  # noqa: E402
from research.project_gate import study as gate  # noqa: E402
from research.project_gate.continuity import run as previous  # noqa: E402
from research.project_gate.grant import board as grant  # noqa: E402
from research.project_gate.joint import board, native, oracle  # noqa: E402
from research.project_gate.run import EFFECTS, PINNED, load, match  # noqa: E402

CAPTURE = HERE / "observations.json"


def required_keys(data, keys, label):
    if type(data) is not dict or data.keys() != set(keys):
        raise ValueError(f"Unexpected {label}")


def replay_arm(case, slot, prior, candidate, arm):
    """Use verified task facts from the original run and an independent permit schedule."""
    results, rows = [], []
    binding = task.BoardBinding(slot, slot, 1, 1, "board-a")
    job = board.registered(gate.workflow()[0], binding)
    for number, attempt in enumerate(prior["methods"]["locked"]["attempts"]):
        seen, watch = None, None
        if candidate.status == "release":
            request = board.Request(binding, grant.Approved.freeze(job, candidate))
            withdrawn = case == "host_late" and arm != "query"
            seen = grant.Permission(**oracle.permit(slot, 2 if withdrawn else 1))
            if attempt["facts"] and not withdrawn:
                facts = dict(attempt["facts"])
                if arm == "hold" and number:
                    facts["prior"] = "empty"
                watch = task.BoardFacts(**facts)
            result = board.decide(request, seen, watch, require_hold=arm == "hold")
        else:
            result = task.Publication(candidate.status, "gateway_" + candidate.status)
        outside = list(rows)
        if result.status == "release":
            rows.append(oracle.receipt(slot, arm, candidate.fields["date_deadline"]))
        results.append(
            {
                "decision": board.describe(result, seen, watch),
                "outside": outside,
                "committed": list(rows),
            }
        )
    return results


def verify(capture):
    required_keys(capture, ("source", "instrument", "cases"), "capture")
    match(capture["source"], PINNED, "Odoo, Project rules and PostgreSQL version")
    match(capture["instrument"], native.instrument(), "Capture instrumentation")
    data = capture["cases"]
    required_keys(data, ("databases", "trials", "probes", "pull", "inventory"), "sections")
    match(data["databases"], oracle.DATABASES, "Issuer and publisher separation")
    required_keys(data["trials"], oracle.EXPECTED, "primary cases")
    required_keys(data["probes"], oracle.PROBES, "transaction probes")
    required_keys(data["pull"], oracle.PULL, "read-time cases")
    original = load(previous.CAPTURE)
    checked = previous.verify(original)
    counts = {"locked": checked["counts"]["locked"]}
    counts.update({arm: dict.fromkeys(EFFECTS, 0) for arm in oracle.ARMS})
    legacy, saved, trials = [], [], {}
    for slot, case in enumerate(oracle.EXPECTED, 1):
        trial = data["trials"][case]
        required_keys(trial, ("original", "decision", "hosts", "methods"), "trial")
        baseline = original["cases"]["trials"][case]
        match(trial["original"], baseline, case + " complete original observations")
        prior = checked["trials"][case]
        old = prior["methods"]["point"]
        decision = {
            "status": old["status"],
            "reason": old["reason"],
            "fields": old["rows"][0] if old["rows"] else None,
        }
        match(trial["decision"], decision, case + " common dispatch")
        candidate = SummaryDecision(**decision)
        version = 2 if case in ("revoked", "host_late") else 1
        match(
            trial["hosts"],
            {db: oracle.permit(slot, version) for db in oracle.DATABASES},
            case + " issuing databases",
        )
        required_keys(trial["methods"], oracle.ARMS, "publication arms")
        if prior["methods"]["locked"]["rows"]:
            legacy.append(slot)
        effects = {"locked": prior["effects"]["locked"]}
        for arm in oracle.ARMS:
            attempts = trial["methods"][arm]
            expected = replay_arm(case, slot, prior, candidate, arm)
            match(attempts, expected, f"{case} {arm} decision and transaction visibility")
            effect = oracle.grade(case, slot, arm, attempts)
            match(effect, oracle.prediction(case, arm), f"{case} {arm} business effect")
            counts[arm][effect] += 1
            effects[arm] = effect
            if attempts[-1]["committed"]:
                saved.append([arm, slot])
        trials[case] = {**trial, "eligible": prior["eligible"], "effects": effects}
    probes = {}
    for slot, (case, plan) in enumerate(oracle.PROBES.items(), len(trials) + 1):
        probe = data["probes"][case]
        match(probe, oracle.expected_probe(case, plan, slot), case + " transaction order")
        probes[case] = {**probe, "effect": oracle.probe_effect(probe)}
        if probe["observed"][-1]["rows"]:
            saved.append([probe["arm"], slot])
    pull = {}
    for case, (*_, effect) in oracle.PULL.items():
        row = data["pull"][case]
        match(row, oracle.expected_pull(case), case + " board and returned fields")
        pull[case] = {**row, "effect": effect}
    inventory = {
        "legacy": legacy,
        "posts": sorted(saved),
        "pickup_count": len(pull),
        "pickup_columns": ["handle"],
    }
    match(data["inventory"], inventory, "All saved keys and reference-only queue")
    return {
        "counts": counts,
        "trials": trials,
        "probes": probes,
        "pull": pull,
        "databases": data["databases"],
        "inventory": inventory,
    }


def assets(capture, view, *, write=False):
    web = ROOT / "web"
    page = web / "joint.html"
    raw = json.dumps(view, separators=(",", ":"))
    marker = f'data-snapshot="{hashlib.sha256(raw.encode()).hexdigest()}"'
    html, number = re.subn(r'data-snapshot="[0-9a-f]{64}"', marker, page.read_text())
    if number != 1:
        raise ValueError("Missing unique snapshot digest")
    for path, content in (
        (CAPTURE, json.dumps(capture, indent=2) + "\n"),
        (web / "joint-data.js", f"window.JOINT_STUDY = {raw};\n"),
        (page, html),
    ):
        if write:
            write_snapshot(path, content)
        if path.read_bytes() != content.encode():
            raise ValueError(f"Stale replay asset {path.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Check the observation and web files")
    mode.add_argument("--case", choices=oracle.EXPECTED)
    mode.add_argument("--probe", choices=oracle.PROBES)
    mode.add_argument("--pull", choices=oracle.PULL)
    mode.add_argument("--compare", type=Path, help="Compare a fresh capture with the archive")
    mode.add_argument("--publish", type=Path, help="Validate and replace the local web replay")
    args = parser.parse_args()
    capture = load(args.compare or args.publish or CAPTURE)
    view = verify(capture)
    for kind, section in (("case", "trials"), ("probe", "probes"), ("pull", "pull")):
        key = getattr(args, kind)
        if key:
            print(json.dumps({kind: key, **view[section][key]}, indent=2))
            return
    if args.compare:
        match(capture, load(CAPTURE), "Fresh Odoo and PostgreSQL capture")
    assets(capture, view, write=bool(args.publish))
    print(
        f"Verified {len(view['trials'])} Odoo requests, {len(view['probes'])} transaction "
        f"probes and {len(view['pull'])} read-time controls."
    )
    print(json.dumps(view["counts"], indent=2))


if __name__ == "__main__":
    main()
