"""Replay the published crash schedule and interleave a finality query with a late arrival."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from agentshield_lab.mainline.commit_guard import CommitDenied
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.receipt_closure import ReceiptClosure, Resolution
from research.commit_guard.recovery import CHANGES, _kill_at
from research.commit_guard.trials import KEY, Trial, require


def prepare(folder: Path) -> Trial:
    trial = Trial.start(folder, "guard_inbox")
    trial.persist_permit()
    ReceiptClosure(trial.sink).enroll(trial.permit, trial.item)
    return trial


def proof_count(trial: Trial) -> int:
    with connection(trial.sink) as db:
        return db.execute("SELECT COUNT(*) FROM closure_proofs").fetchone()[0]


def check_result(trial: Trial, resolution: Resolution) -> bool:
    item, permit = trial.item, trial.permit
    receipt = trial.receiver.lookup(item)
    if resolution.status == "delivered":
        return receipt is not None and receipt == resolution.receipt and resolution.proof is None
    if resolution.receipt is not None or receipt is not None:
        return False
    if resolution.status == "pending":
        return resolution.proof is None and trial.receiver.authorize(item)
    return (
        resolution.status == "closed"
        and not trial.receiver.authorize(item)
        and ReceiptClosure(trial.sink).verify(permit, item, resolution.proof)
    )


def query(trial: Trial) -> Resolution:
    """Compare all published queue fields and committed effects across a resolution."""
    queue, before = trial.queue.snapshot(), trial.inspect()
    result = ReceiptClosure(trial.sink).resolve(trial.permit, trial.item)
    reopened = ReceiptClosure(trial.sink).resolve(trial.permit, trial.item)
    require(result == reopened and check_result(trial, result), "Unstable or invalid evidence")
    require(trial.queue.snapshot() == queue, "Resolution altered the queue")
    require(trial.inspect() == before, "Resolution altered the inbox")
    require(proof_count(trial) == int(result.status == "closed"), "Wrong proof count")
    return result


def _recover(folder: Path, cut: str, change: str) -> dict:
    prepare(folder)
    # Use the original SIGKILL probe. Neither check nor update the published files.
    _kill_at(folder, "guard_inbox", cut)
    trial = Trial.reopen(folder, "guard_inbox")
    queue = trial.queue
    require(queue.get(KEY).state == "claimed", "Expected a dead sender")
    require(queue.recover_expired(now=10**12) == 1, "The lease was not reclaimed")
    for step in CHANGES[change]:
        trial.change(step)
    trial = Trial.reopen(folder, "guard_inbox")

    # Reproduce the previous sender policy up to its original stopping point.
    item = queue.reconcile(KEY, lookup_receipt=trial.receiver.lookup)
    replayed = item.state == "delivery_unknown"
    rejected = False
    if replayed:
        try:
            trial.receiver.deliver(item)
        except CommitDenied:
            rejected = True
        item = queue.reconcile(KEY, lookup_receipt=trial.receiver.lookup)
    before = trial.inspect()
    baseline = {**before, "queue": item.state, "replayed": replayed, "rejected": rejected}
    require(item.receipt == trial.receiver.lookup(item), "Sender has a different receipt")

    result = query(trial)
    # Inject a delayed original request to challenge either terminal claim.
    try:
        repeated = trial.receiver.deliver(item)
    except CommitDenied:
        late = "denied"
    else:
        require(repeated == result.receipt, "Late request returned a different receipt")
        late = "same_receipt"
    require(trial.inspect() == before, "A late request added an effect")
    require(query(Trial.reopen(folder, "guard_inbox")) == result, "Terminal evidence changed")
    return {
        "cut": cut,
        "change": change,
        "baseline": baseline,
        "queue": queue.get(KEY).state,
        "effects": before["effects"],
        "receipts": before["receipts"],
        "status": result.status,
        "reason": result.proof.reason if result.proof else "receipt",
        "proof_rows": proof_count(trial),
        "verified": check_result(trial, result),
        "late_replay": late,
        "queue_unchanged": queue.get(KEY).state == item.state,
    }


def run_recovery(cut: str, change: str) -> dict:
    with TemporaryDirectory() as directory:
        return _recover(Path(directory), cut, change)


def interleavings() -> list[str]:
    """All orders of Q and D with no change, R, or R followed by G."""
    result = []
    for changes in ("", "R", "RG"):
        result.extend(
            sorted(
                "".join(order)
                for order in permutations("QD" + changes)
                if "G" not in order or order.index("R") < order.index("G")
            )
        )
    return result


def _order(trial: Trial, order: str) -> dict:
    gate = Barrier(2, timeout=10)

    def delayed(item):
        gate.wait()  # The sender and lease checks passed.
        gate.wait()  # D releases the in-flight request.
        return trial.receiver.deliver(item)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            trial.queue.dispatch, authorize=trial.receiver.authorize, deliver=delayed
        )
        try:
            gate.wait()
            for step in order:
                if step == "D":
                    gate.wait()
                    sent = future.result(timeout=15)
                elif step == "Q":
                    present = trial.receiver.lookup(trial.item) is not None
                    active = trial.receiver.authorize(trial.item)
                    first = query(trial)
                else:
                    trial.change(step)
        finally:
            gate.abort()
    require(sent.last_error in (None, "CommitDenied"), "Unexpected delivery error")
    final = query(trial)
    if first.status != "pending":
        require(first == final, "A terminal outcome changed")
    state = trial.inspect()
    return {
        "order": order,
        "lookup_only": "delivered" if present else "unknown",
        "absence_means_closed": "delivered" if present else "closed",
        "active_at_query": active,
        "first": first.status,
        "final": final.status,
        "effects": state["effects"],
        "unauthorized": state["unauthorized"],
        "verified": check_result(trial, final),
        "naive_false_closed": not present and state["effects"] > 0,
        "false_closed": first.status == "closed" and state["effects"] > 0,
    }


def run_order(order: str) -> dict:
    require(order in interleavings(), "Invalid order")
    with TemporaryDirectory() as directory:
        return _order(prepare(Path(directory)), order)
