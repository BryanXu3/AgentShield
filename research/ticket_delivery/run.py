"""Run the local T-104 acceptance study. Each sender exits before evidence recovery."""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agentshield_lab.mainline.commit_guard import GuardedReceiver
from agentshield_lab.mainline.ticket_delivery import KEY, recover_delivery
from research.ticket_delivery.worker import CASES, DELAYED, require

SNAPSHOT = Path(__file__).with_name("results.json")


def _rows(path, *tables):
    # Only the fixed study table names below. Raw values never enter the report.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return {name: [dict(row) for row in db.execute(f"SELECT * FROM {name}")] for name in tables}


def _sender(folder):
    return _rows(folder / "queue.sqlite", "deliveries", "sender_bindings")


def _recipient(folder):
    return _rows(
        folder / "recipient.sqlite",
        "guard_authority",
        "closure_enrollment",
        "guard_inbox",
        "guard_receipts",
        "closure_acceptance",
        "closure_proofs",
    )


def _restart(folder: Path, report: dict) -> None:
    """Compare the original SQL rows with what a separate process can establish."""
    before = _sender(folder)
    ledger = _recipient(folder)
    effects = len(ledger["guard_inbox"])
    require(
        effects == len(ledger["guard_receipts"]) == len(ledger["closure_acceptance"]),
        "Inconsistent receipt counts",
    )
    if not before["deliveries"]:
        require(not before["sender_bindings"] and not any(ledger.values()), "Unexpected records")
        report.update(initial="absent", final="absent", attempts=0, effects=effects, proof="none")
        return

    (queued,), (binding,) = before["deliveries"], before["sender_bindings"]
    (enrollment,) = ledger["closure_enrollment"]
    require(queued["key"] == binding["key"] == KEY, "Unexpected queue key")
    require(
        all(binding[k] == enrollment[k] for k in ("tenant", "grant_id", "version")),
        "Sender and recipient disagree on the original grant",
    )
    report.update(initial=queued["state"], attempts=queued["attempts"], effects=effects)
    if queued["state"] == "canceled":
        require(not effects and not ledger["closure_proofs"], "Unsent claim has evidence")
        report.update(final=queued["state"], proof="none")
        return

    with patch.object(
        GuardedReceiver, "deliver", side_effect=AssertionError("Recovery sent")
    ) as send:
        evidence = recover_delivery(folder)
        final = _sender(folder)
        require(recover_delivery(folder) == evidence, "Different evidence on repeat")
        send.assert_not_called()
    require(_recipient(folder) == ledger, "Recovery changed the original recipient evidence")
    require(_sender(folder) == final, "Repeat recovery changed the queue")
    (row,), (saved,) = final["deliveries"], final["sender_bindings"]
    for field in ("key", "item_id", "ticket", "recipient", "body", "attempts", "guard_operation"):
        require(queued[field] == row[field], "Original sender attempt changed")
    for field in ("key", "tenant", "grant_id", "version", "issuance"):
        require(binding[field] == saved[field], "Original sender approval changed")

    report["final"] = row["state"]
    if evidence.receipt:
        (receipt,), (acceptance,) = ledger["guard_receipts"], ledger["closure_acceptance"]
        require(
            row["receipt"] == evidence.receipt == receipt["receipt"] == acceptance["receipt"]
            and enrollment["operation"] == acceptance["operation"]
            and not ledger["closure_proofs"],
            "Original receipt was not recovered",
        )
        report["proof"] = "receipt"
    elif evidence.proof:
        (proof,) = ledger["closure_proofs"]
        require(
            saved["proof_id"] == evidence.proof.proof_id == proof["proof_id"]
            and evidence.proof.operation == enrollment["operation"] == proof["operation"]
            and not effects,
            "Original retirement proof was not recovered",
        )
        report["proof"] = evidence.proof.reason
    else:
        require(
            evidence.status == "pending"
            and before == final
            and not effects
            and not ledger["closure_proofs"],
            "Unjustified conclusion on a pending operation",
        )
        report["proof"] = evidence.status


def validate(case: str, report: dict) -> None:
    """Check expected outcomes independent of the stored snapshot."""

    def expect(**fields):
        for key, value in fields.items():
            observed = report.get(key)
            require(
                type(observed) is type(value) and observed == value, f"{case}: unexpected {key}"
            )

    read_denials = {
        "wrong_task": "grant_task_mismatch",
        "denied_read": "field_out_of_scope",
        "wrong_binding": "tool_return_binding_mismatch",
    }
    reply_denials = {
        "wrong_recipient": "recipient_out_of_scope",
        "unsupported_reply": "refund_unproven",
        "stale_reads": "evidence_grant_changed",
    }
    if case in read_denials or case in reply_denials:
        expect(
            sent=0,
            attempts=0,
            rechecks=0,
            ticket="open",
            effects=0,
            initial="absent",
            final="absent",
            proof="none",
        )
        if case in read_denials:
            expect(
                reads=0 if case == "wrong_task" else 1,
                read_denial=read_denials[case],
                reply="not_called",
            )
        else:
            expect(reads=3, reply=reply_denials[case])
        return

    expect(reads=6 if case == "refreshed" else 3, attempts=1)
    if case in {"normal", "refreshed"}:
        expect(
            reply="replied",
            ticket="replied",
            sent=1,
            rechecks=2,
            original_active=True,
            initial="delivered",
            final="delivered",
            proof="receipt",
            effects=1,
        )
        return

    expect(reply="business_rejected:PermissionError", ticket="open")
    if case in {"revoked_at_claim", "rotated_at_claim"}:
        expect(
            sent=0,
            rechecks=1,
            last_check="authorization_changed",
            original_active=True,
            initial="canceled",
            final="canceled",
            proof="none",
            effects=0,
        )
        return

    expect(sent=1, rechecks=2, initial="delivery_unknown")
    if case in DELAYED:
        expect(before_action="delivery_unknown")
    if case in {"pep_only", "propagated"}:
        expect(new_read="grant_missing_or_revoked")
    if case in {"stop_first", "delivery_first"}:
        expect(stop_changed=case == "stop_first")
    if case == "pending":
        expect(
            late="held", final="delivery_unknown", proof="pending", effects=0, original_active=True
        )
    elif case in {"propagated", "reissued", "stop_first"}:
        expect(
            late="denied",
            final="not_delivered",
            effects=0,
            original_active=False,
            proof="superseded" if case == "reissued" else "revoked",
        )
        if case == "reissued":
            expect(successor_active=True)
    else:
        expect(final="delivered", proof="receipt", effects=1, original_active=True)
        if case != "lost_ack":
            expect(late="accepted")


def run_case(case: str) -> dict:
    require(case in CASES, "Invalid case")
    with TemporaryDirectory() as scratch:
        folder = (Path(scratch) / "case").absolute()
        worker = Path(__file__).with_name("worker.py").resolve()
        completed = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(worker), str(folder), case],
            check=True,
            capture_output=True,
            timeout=30,
        )
        report = json.loads(completed.stdout)
        _restart(folder, report)
        validate(case, report)
        return report


def generate() -> dict:
    cases = {case: run_case(case) for case in CASES}
    return summarize(cases)


def summarize(cases: dict) -> dict:
    unknown = [r for r in cases.values() if r["initial"] == "delivery_unknown"]
    summary = {
        "cases": len(cases),
        "blocked_before_send": sum(r["sent"] == 0 for r in cases.values()),
        "unknown_on_exit": len(unknown),
        "recovered_receipts": sum(r["final"] == "delivered" for r in unknown),
        "recovered_closures": sum(r["final"] == "not_delivered" for r in unknown),
        "still_unknown": sum(r["final"] == "delivery_unknown" for r in unknown),
        "effects": sum(r["effects"] for r in cases.values()),
    }
    return {"schema": 1, "summary": summary, "cases": cases}


def encode(report: dict) -> bytes:
    return (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--case", choices=CASES, help="run one synthetic case")
    mode.add_argument("--check", action="store_true", help="rerun and compare the snapshot")
    mode.add_argument("--write", action="store_true", help="replace the study snapshot")
    mode.add_argument("--json", action="store_true", help="print the full regenerated report")
    args = parser.parse_args()
    if args.case:
        print(encode(run_case(args.case)).decode(), end="")
        return
    report = generate()
    if args.check:
        require(SNAPSHOT.read_bytes() == encode(report), "Different results.json")
    if args.write:
        SNAPSHOT.write_bytes(encode(report))
    print(encode(report if args.json else report["summary"]).decode(), end="")


if __name__ == "__main__":
    main()
