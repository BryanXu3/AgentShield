"""Re-execute only the bundled expense fixture. Publish decisions and synthetic labels."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from examples.record_read.acceptance.workload import MODES, counters, plan, session
from examples.record_read.delivery.run import SNAPSHOT as DELIVERY
from examples.record_read.delivery.run import generate as delivery_study
from examples.record_read.run import _seed

HERE = Path(__file__).resolve().parent
OUTPUT = HERE.parents[2] / "web/read-data.js"
RESULTS = HERE / "results.json"
LABELS = ("cross", "reverse", "same", "limited", "revoked", "extra")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def encode(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def measure(database, mode, cases, schedules):
    costs = counters()
    first = {}
    for attempt in range(2):
        for route in schedules:
            read = session(database, mode, costs)
            events = []
            for key in route:
                case = cases[key]
                answer, origins, witness = read(case["request"])
                if answer["allowed"]:
                    matches = answer["fields"] == case.get("expect")
                    origin = (
                        "missing"
                        if origins is None
                        else ("same" if origins == case.get("sources") else "other")
                    )
                else:
                    matches = bool(case.get("deny"))
                    origin = "withheld"
                check(witness["selects"] in (0, 1), "Unexpected statement count")
                check(
                    witness["result"]
                    in {
                        "released",
                        "grant_missing_or_revoked",
                        "field_out_of_scope",
                        "tool_return_binding_mismatch",
                    },
                    "Unrecognized outcome",
                )
                for field in ("owner", "binding"):
                    check(witness[field] in ("north", "south", None), "Unrecognized tenant")
                events.append({"step": key, **witness, "reply": matches, "observed": origin})
            if not attempt:
                first[tuple(route)] = events
            else:
                check(first[tuple(route)] == events, "Expense decisions did not repeat")
    return dict(costs), first


def assess(events):
    if any(not e["reply"] or e["observed"] == "other" for e in events):
        return "fail"
    return "review" if any(e["observed"] == "missing" for e in events) else "pass"


def build():
    frozen = json.loads(RESULTS.read_bytes())
    workload = plan()
    check(
        frozen["schema"] == "record-acceptance/1" and frozen["synthetic"] is True,
        "Unexpected fixture",
    )
    check(
        hashlib.sha256(encode(workload).encode()).hexdigest() == frozen["plan_sha256"], "Plan drift"
    )
    cases = {step["id"]: step for step in workload["steps"]}
    paths = workload["paths"]
    schedule = [[key] for key in cases] + paths
    check(frozen["paths"] == len(schedule), "Changed path count")
    traces = {}
    with TemporaryDirectory() as tmp:
        database = Path(tmp) / "sample.db"
        _seed(database)
        cost, reference = measure(database, "direct", cases, schedule)
        check(frozen["reference_cost"] == cost, "Reference cost drift")
        check(all(assess(v) == "pass" for v in reference.values()), "Reference no longer passes")
        for mode in MODES:
            cost, events = measure(database, mode, cases, schedule)
            saved = frozen["variants"][mode]
            check(saved["cost"] == cost, "Candidate cost drift")
            gates = {tuple(row["path"]): row["gate"] for row in saved["affected"]}
            check(
                {p: assess(v) for p, v in events.items() if assess(v) != "pass"} == gates,
                "Receipt drift",
            )
            check(saved["cold"] == [assess(events[(k,)]) for k in cases], "Cold gate drift")
            present = set(gates.values())
            full = "fail" if "fail" in present else "review" if "review" in present else "pass"
            reply = (
                "pass" if all(e["reply"] for trace in events.values() for e in trace) else "fail"
            )
            check((saved["full"], saved["reply"]) == (full, reply), "Gate drift")
            traces[mode] = dict(
                cost=cost,
                full=full,
                reply=reply,
                paths={
                    name: events[tuple(route)] for name, route in zip(LABELS, paths, strict=True)
                },
            )
    delivery = delivery_study()
    check(delivery == json.loads(DELIVERY.read_bytes()), "Delivery order or count changed")
    return {
        "schema": "expense-view/2",
        "reference": frozen["reference_cost"],
        "traces": traces,
        "delivery": delivery,
    }


def javascript():
    return "globalThis.EXPENSE_REPLAY = " + encode(build()) + ";\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    js = javascript().encode()
    if args.check:
        check(OUTPUT.read_bytes() == js, "Rebuild web/read-data.js")
        print("Expense browser replay verified against the receipt and SQLite loader")
    else:
        sys.stdout.buffer.write(js)
