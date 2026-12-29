"""Independent finite truth table and static export. Standard library only."""

import argparse
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE.parents[1] / "web"
POLICIES = ("recheck", "arrival", "monotone", "barrier")
# One outcome per policy. + first committed insert at D, - refused at D,
# . withheld at P, = visible at V before the receipt lookup and duplicate arrival.
ORDERS = {
    "PDRFA": "++++",
    "PRDFA": "++++",
    "PRFDA": "+---",
    "PRFAD": "+---",
    "RPDFA": "....",
    "RPFDA": "....",
    "RPFAD": "....",
    "RFPDA": "....",
    "RFPAD": "....",
    "RFAPD": "....",
}
CONTROLS = {
    "steady": ("PD", "++++"),
    "partition": ("PRD", "++++"),
    "suspended": ("RPD", "...."),
    "old_grant": ("PRFAOD", "++--"),
    "reordered": ("PRFAGNLOD", "++--"),
    "regrant": ("PRFAGNJD", "+---"),
    "seal_before": ("PRBDFA", "++++"),
    "seal_after": ("PRCDFA", "+---"),
    "delivery_before": ("PUIRFAD", "+---"),
    "delivery_after": ("PVIRFAD", "===="),
    "duplicate": ("PDRFAT", "++++"),
    "untracked": ("PKD", "++++"),
    "wrong_ack": ("PRFZDA", "+---"),
}


def cursor(prefix, method):
    if method == "recheck":
        return 1
    notices = {"Q": 1, "C": 2, "F": 2, "N": 3, "L": 2, "O": 1}
    epochs = [notices[step] for step in prefix if step in notices]
    return epochs[-1] if method == "arrival" else max(epochs)


def sender(prefix, outcome):
    if "P" not in prefix:
        return "queued"
    if outcome == ".":
        return "withheld"
    if (outcome == "+" and "D" in prefix) or (outcome == "=" and "I" in prefix):
        return "delivered"
    if "U" in prefix or "V" in prefix:
        return "unknown"
    return "refused" if "D" in prefix else "in_flight"


def result(prefix, method, outcome):
    step = prefix[-1]
    if step in "FABCNLOZJ" and method == "recheck":
        return "unused"
    if step == "P":
        if outcome != ".":
            return "released"
        return "suspended" if method == "barrier" and "A" not in prefix else "no_access"
    if step in "OL":
        return "applied" if method == "arrival" else "stale"
    if step in "BCUV":
        return "lost"
    return {
        "Q": "queued",
        "R": "pending" if method == "barrier" else "revoked",
        "F": "duplicate" if "C" in prefix else "applied",
        "A": "confirmed",
        "J": "already_confirmed",
        "D": {"+": "inserted", "-": "refused", ".": "skipped", "=": "existing"}[outcome],
        "G": "regranted",
        "N": "applied",
        "I": "existing" if "V" in prefix else "empty",
        "T": "existing",
        "K": "bypass",
        "Z": "mismatch",
    }[step]


def point(prefix, method, outcome):
    epoch = 1 + int(("A" if method == "barrier" else "R") in prefix) + int("G" in prefix)
    revocation = "none"
    if "R" in prefix:
        revocation = "source_only" if method == "recheck" else "pending"
        if method != "recheck" and "A" in prefix:
            revocation = "confirmed"
    return {
        "step": prefix[-1],
        "result": result(prefix, method, outcome),
        "source": epoch,
        "access": "42501" if epoch == 2 or "K" in prefix else "row",
        "revocation": revocation,
        "sender": sender(prefix, outcome),
        "recipient": cursor(prefix, method),
        "rows": int("V" in prefix or ("D" in prefix and outcome == "+")),
    }


def case(key):
    path, outcomes = (key, ORDERS[key]) if key in ORDERS else CONTROLS[key]
    return {
        method: [point("Q" + path[:n], method, symbol) for n in range(len(path) + 1)]
        for method, symbol in zip(POLICIES, outcomes, strict=True)
    }


def check_case(key, runs):
    if canonical(runs) != canonical(case(key)):
        raise ValueError(f"Unexpected evidence in {key}")


def recount(data):
    """Only the ten paired orders. Count the first visible row, never a cached receipt."""
    totals = {}
    for method in POLICIES:
        trials = [runs[method] for runs in data["orders"].values()]
        writes = [next(pt for pt in run if pt["rows"]) for run in trials if run[-1]["rows"]]
        slots = [next(pt for pt in run if pt["step"] == "D") for run in trials]
        requests = [next(pt for pt in run if pt["step"] == "R") for run in trials]
        totals[method] = {
            "orders": len(trials),
            "visible": len(writes),
            "after_request": sum(pt["revocation"] != "none" for pt in writes),
            "after_revoke": sum(pt["access"] == "42501" for pt in writes),
            "after_confirmation": (
                None
                if method == "recheck"
                else sum(pt["revocation"] == "confirmed" for pt in writes)
            ),
            "readable_at_request": sum(pt["access"] == "row" for pt in requests),
            "delivery_slots_after_revoke": sum(pt["access"] == "42501" for pt in slots),
            "packets_after_revoke": sum(
                pt["access"] == "42501" and pt["result"] != "skipped" for pt in slots
            ),
        }
    return totals


def canonical(data):
    return (json.dumps(data, indent=2, allow_nan=False) + "\n").encode()


def validate(data):
    expected = {
        "postgres": "17.12",
        "orders": {key: case(key) for key in ORDERS},
        "controls": {key: case(key) for key in CONTROLS},
    }
    if canonical(data) != canonical(expected):
        raise ValueError("Order evidence differs from the independent truth table")
    return recount(data)


def read_snapshot():
    raw = (HERE / "results.json").read_bytes()
    data = json.loads(raw)
    if raw != canonical(data):
        raise ValueError("Non-canonical order evidence")
    validate(data)
    return data


def web_assets(data, write=False):
    validate(data)
    text = json.dumps(data, separators=(",", ":"))
    snapshot = WEB / "delivery-data.js"
    page = WEB / "delivery.html"
    body = f"window.ORDER_DELIVERY = {text};\n"
    sha = hashlib.sha256(text.encode()).hexdigest()
    html = page.read_text(encoding="utf-8")
    marker = f'data-snapshot="{sha}"'
    if write:
        html, n = re.subn(r'data-snapshot="[0-9a-f]{64}"', marker, html)
        if n != 1:
            raise ValueError("Missing unique snapshot marker")
        page.write_text(html, encoding="utf-8")
        snapshot.write_text(body, encoding="ascii")
    if snapshot.read_bytes() != body.encode() or html.count(marker) != 1:
        raise ValueError("Stale static order replay")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--write-web", action="store_true")
    args = parser.parse_args()
    snapshot = read_snapshot()
    web_assets(snapshot, args.write_web)
    print(json.dumps(recount(snapshot), indent=2))
