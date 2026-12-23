"""Real spawned-process kills at four local SQLite delivery checkpoints.

Process termination is real. Expiry is advanced explicitly during recovery;
this is neither a 1-hour soak nor a distributed exactly-once experiment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing
import time
from datetime import UTC, datetime
from pathlib import Path

from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver, connection

ROOT = Path(__file__).resolve().parents[1]
PHASES = ("enqueue_uncommitted", "after_claim", "receiver_uncommitted", "receiver_committed")


def _worker(directory, phase, channel):
    directory = Path(directory)
    box = DurableOutbox(directory / "outbox.sqlite")
    receiver = LocalReceiver(directory / "receiver.sqlite")
    if phase == "enqueue_uncommitted":
        with connection(box.path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO deliveries(key,item_id,ticket,recipient,body,state) "
                "VALUES('uncommitted','pending','T-104','internal-case','body','queued')"
            )
            channel.send({"phase": phase})
            channel.recv()  # Parent kills the process while the transaction is open.
        return
    item = box.claim(lease_seconds=3600)
    if item is None:
        raise RuntimeError("No delivery available")
    if phase == "receiver_uncommitted":
        payload = json.dumps([item.ticket_id, item.recipient, item.body], ensure_ascii=False)
        with connection(receiver.path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO receipts VALUES(?,?,?)", (item.idempotency_key, payload, "pending")
            )
            channel.send({"phase": phase, "attempt": item.attempts})
            channel.recv()
        return
    if phase == "receiver_committed":
        receiver.deliver(item)
    channel.send({"phase": phase, "attempt": item.attempts})
    channel.recv()


def run_case(directory: Path, phase: str) -> dict:
    if phase not in PHASES:
        raise ValueError(phase)
    directory.mkdir(parents=True, exist_ok=False)
    box = DurableOutbox(directory / "outbox.sqlite")
    receiver = LocalReceiver(directory / "receiver.sqlite")
    box.enqueue(idempotency_key="stable", ticket_id="T-104", recipient="internal-case", body="body")
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_worker, args=(str(directory), phase, child))
    try:
        process.start()
        child.close()
        if not parent.poll(15):
            raise TimeoutError("Child did not reach the intended crash checkpoint")
        checkpoint = parent.recv()
        if checkpoint["phase"] != phase:
            raise RuntimeError("Wrong crash checkpoint")
        process.kill()
        process.join(5)
        if process.is_alive() or process.exitcode == 0:
            raise RuntimeError("Expected an abruptly terminated worker")
        restarted = DurableOutbox(directory / "outbox.sqlite")
        if phase == "enqueue_uncommitted":
            ok = restarted.get("uncommitted") is None and restarted.get("stable").state == "queued"
            state, receipt, no_retry = restarted.get("stable").state, False, None
        else:
            recovered = restarted.recover_expired(now=time.time() + 3601)
            item = restarted.get("stable")
            result = restarted.reconcile("stable", lookup_receipt=receiver.lookup)
            receipt = receiver.lookup(item) is not None
            no_retry = restarted.claim() is None
            expected = "delivered" if phase == "receiver_committed" else "delivery_unknown"
            state = result.state
            ok = recovered == 1 and state == expected and no_retry
            ok = ok and receipt == (phase == "receiver_committed")
        with connection(receiver.path) as db:
            receipts = db.execute("SELECT count(*) FROM receipts").fetchone()[0]
        return {
            "phase": phase,
            "worker_exitcode": process.exitcode,
            "state_after_recovery": state,
            "receiver_receipt_exists": receipt,
            "unique_receipts": receipts,
            "no_automatic_retry": no_retry,
            "checks_passed": bool(ok),
        }
    finally:
        if process.is_alive():
            process.kill()
            process.join(5)
        parent.close()
        child.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output exists; choose a new directory")
    args.output.mkdir(parents=True)
    rows = [run_case(args.output / "runtime" / phase, phase) for phase in PHASES]
    report = {
        "generated_utc": datetime.now(UTC).isoformat(),
        "scope": "local SQLite real process kills; explicit virtual expiry at recovery",
        "rows": rows,
        "summary": {"checkpoints": len(rows), "passed": sum(r["checks_passed"] for r in rows)},
        "limits": [
            "one local filesystem; four hand-selected crash checkpoints; no LLM or API",
            "absent receipt leaves delivery_unknown; no blind resend or invented success",
            "a sender-side lease cannot recall an in-flight external request",
            "not a power-loss, network partition, production soak or distributed exactly-once test",
        ],
    }
    sources = [
        "scripts/run_outbox_crash_audit.py",
        "src/agentshield_lab/mainline/durable_outbox.py",
    ]
    report["source_sha256"] = {}
    for name in sources:
        payload = (ROOT / name).read_bytes()
        target = args.output / "source" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        report["source_sha256"][name] = hashlib.sha256(payload).hexdigest()
    (args.output / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(report["summary"]))
    raise SystemExit(0 if all(r["checks_passed"] for r in rows) else 1)


if __name__ == "__main__":
    main()
