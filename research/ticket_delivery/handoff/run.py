"""Exercise a fresh private T-104 handoff. Accept synthetic cases only."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from agentshield_lab.mainline.durable_outbox import DurableOutbox
from agentshield_lab.mainline.ticket_delivery import KEY
from research.ticket_delivery.handoff.actor import EXIT_AT_CUT, expired_read
from research.ticket_delivery.run import _recipient, _sender
from research.ticket_delivery.worker import require

SNAPSHOT = Path(__file__).with_name("results.json")
CONTROLS = ("normal", "concurrent")
CASES = (
    "before_save",
    "during_save",
    "after_save",
    "after_enroll",
    "after_bind",
    "after_claim",
    "after_commit",
    "active",
    "source_expired",
    "superseded",
    "lost",
    "unsafe",
    "mismatch",
    *CONTROLS,
)


def _child(root, role):
    script = Path(__file__).resolve().with_name("actor.py")
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-S", str(script), role],
        cwd=root,
        capture_output=True,
        timeout=30,
    )
    cut = role not in (*CONTROLS, "recover")
    require(proc.returncode == (EXIT_AT_CUT if cut else 0), "Child missed expected exit")
    require(not proc.stderr and (not cut or not proc.stdout), "Unexpected child output")
    return {} if cut else json.loads(proc.stdout)


def _files(private):
    """Compare the private file set without publishing any contents or fingerprints."""
    snapshot = {}
    for path in private.iterdir():
        info = path.stat()
        with path.open("rb") as stream:
            snapshot[path.name] = (
                info.st_mode,
                info.st_mtime_ns,
                hashlib.file_digest(stream, "sha256").digest(),
            )
    return snapshot


def _check_attempt(before, after, ledger, first):
    initial = {row["key"]: row for row in before["deliveries"]}
    final = {row["key"]: row for row in after["deliveries"]}
    require(initial.keys() == final.keys() and initial["peer"] == final["peer"], "Peer changed")
    row = final[KEY]
    if not first["expired"]:
        require(before == after, "Unexpected queue update")
    else:
        require(initial[KEY]["state"] == "claimed" and row["owner"] is None, "Unexpected expiry")
    for name in ("key", "item_id", "ticket", "recipient", "body", "attempts", "guard_operation"):
        require(initial[KEY][name] == row[name], "Changed operation")
    if before["sender_bindings"]:
        (original,), (current,) = before["sender_bindings"], after["sender_bindings"]
        for name in ("key", "tenant", "grant_id", "version", "issuance"):
            require(original[name] == current[name], "Changed approval")
    if first["state"] != "review":
        require(first["state"] == row["state"], "Queue disagrees with recovery")
    if first["state"] == "delivered":
        (receipt,), (acceptance,) = ledger["guard_receipts"], ledger["closure_acceptance"]
        require(row["receipt"] == receipt["receipt"] == acceptance["receipt"], "Wrong receipt")
        require(
            acceptance["operation"] == ledger["closure_enrollment"][0]["operation"],
            "Wrong enrollment",
        )
    elif first["state"] == "not_delivered":
        (proof,), (binding,) = ledger["closure_proofs"], after["sender_bindings"]
        require(row["receipt"] is None and binding["proof_id"] == proof["proof_id"], "Wrong proof")
        require(
            proof["operation"] == ledger["closure_enrollment"][0]["operation"], "Wrong operation"
        )


def run_case(case):
    require(case in CASES, "Unknown case")
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve(strict=True)
        (root / "synthetic-study").touch()
        delivery, private = root / "delivery", root / "private"
        counts = _child(root, case)
        original = _sender(delivery)
        path = private / "approval.sqlite"
        if case == "lost":
            path.unlink()
        elif case == "unsafe":
            path.chmod(0o644)
        elif case == "mismatch":
            delivery.rename(root / "original")
            _child(root, "replacement")
            old, new = original["deliveries"][0], _sender(delivery)["deliveries"][0]
            require(
                old["key"] == new["key"]
                and old["body"] == new["body"]
                and old["item_id"] != new["item_id"],
                "Expected distinct submissions",
            )
        elif case == "source_expired":
            counts["new_read"] = expired_read()

        # A second expired row makes a broad restart visible in every case.
        queue = DurableOutbox(delivery / "queue.sqlite", create=False)
        queue.enqueue(idempotency_key="peer", ticket_id="T-2", recipient="desk", body="Review")
        peer = queue.claim(idempotency_key="peer", now=10, lease_seconds=10)
        require(peer.state == "claimed", "Missing peer")
        before, ledger, files = _sender(delivery), _recipient(delivery), _files(private)
        (authority,) = ledger["guard_authority"]
        require(authority["active"] == 1, "Expected active recipient permission")
        first = _child(root, "recover")
        after = _sender(delivery)
        _check_attempt(before, after, ledger, first)
        require(_recipient(delivery) == ledger and _files(private) == files, "Changed evidence")
        second = _child(root, "recover")
        require(second == {**first, "expired": False}, "Recovery changed its conclusion")
        require(_sender(delivery) == after, "Repeat recovery wrote queue")
        require(_recipient(delivery) == ledger and _files(private) == files, "Changed evidence")
        if case == "mismatch":
            require(_sender(root / "original") == original, "Changed original queue")

        effects = ledger["guard_inbox"]
        require(len(effects) == len(ledger["guard_receipts"]), "Effect count mismatch")
        original_rows = sum(
            row["issuance"] == binding["issuance"]
            for row in effects
            for binding in original["sender_bindings"]
        )
        return {
            "initial": queue_state(before),
            "enrolled": bool(ledger["closure_enrollment"]),
            "bound": bool(before["sender_bindings"]),
            **first,
            "effects": len(effects),
            "original_rows": original_rows,
            **counts,
        }


def queue_state(snapshot):
    return next(row["state"] for row in snapshot["deliveries"] if row["key"] == KEY)


def generate():
    cases = {case: run_case(case) for case in CASES}
    return {
        "schema": 1,
        "summary": {
            "cases": len(cases),
            "restarts": len(cases) * 2,
            "reviews": sum(row["state"] == "review" for row in cases.values()),
            "expiries": sum(row["expired"] for row in cases.values()),
            "recovered_receipts": sum(
                row["expired"] and row["evidence"] == "receipt" for row in cases.values()
            ),
            "writers": cases["concurrent"]["writers"],
            "writes": cases["concurrent"]["writes"],
        },
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--case", choices=CASES)
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.case:
        print(json.dumps(run_case(args.case), indent=2))
        return
    report = generate()
    raw = json.dumps(report, indent=2) + "\n"
    if args.check:
        require(raw.encode() == SNAPSHOT.read_bytes(), "Unexpected handoff results")
        print(json.dumps(report["summary"]))
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
