"""Real local T-104 senders. Only the harness controls pause points and the clock."""

from __future__ import annotations

import multiprocessing
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import patch

from agentshield_lab.mainline import durable_outbox, ticket_recovery
from agentshield_lab.mainline.commit_guard import CommitGuard, GuardedReceiver
from agentshield_lab.mainline.conditional_stop import stop_if_pending
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.durable_outbox import DurableOutbox, connection
from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.sender_resolution import SenderResolution
from agentshield_lab.mainline.ticket_delivery import KEY, TicketDelivery
from agentshield_lab.mainline.ticket_recovery import recover_ticket_claim
from research.ticket_delivery.run import _recipient
from research.ticket_delivery.worker import read_reply, require

TIMES = {"before": -1, "at": 0, "after": 1}
INTERRUPTED = (
    *(f"{cut}_{when}" for cut in ("claim", "commit") for when in TIMES),
    "revoked_only",
    "stopped",
    "superseded",
    "batch",
    "race",
)
CASES = (*INTERRUPTED, "late_accept", "late_stopped", "late_ack")
PEER = "separate"


def session(folder, *, retain_approval=None):
    principal, task, grant = t104_contracts()
    store = GrantStore()
    store.issue(grant)
    return TicketDelivery(
        folder, principal, task, store, grant.grant_id, retain_approval=retain_approval
    )


def _worker(folder, committed, pipe):
    pep = session(folder, retain_approval=pipe.send)
    owner, name = (GuardedReceiver, "deliver") if committed else (DurableOutbox, "_claim")
    operation = getattr(owner, name)

    def interrupt(*args, **kwargs):
        operation(*args, **kwargs)
        os._exit(74)

    with patch.object(owner, name, interrupt):
        pep.call("submit_reply", read_reply(pep))


def interrupt(folder, *, committed):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    worker = ctx.Process(target=_worker, args=(folder, committed, child))
    worker.start()
    child.close()
    try:
        require(parent.poll(15), "Missing independent approval")
        approved = parent.recv()
        worker.join(15)
        require(worker.exitcode == 74, "Did not reach the selected interruption")
        return approved
    finally:
        parent.close()
        if worker.is_alive():
            worker.kill()
            worker.join()
        worker.close()


def row(queue, key=KEY):
    with queue._db(read_only=True) as db:
        return dict(db.execute("SELECT * FROM deliveries WHERE key=?", (key,)).fetchone())


def companion(queue):
    lease = row(queue)["lease"]
    queue.enqueue(idempotency_key=PEER, ticket_id="T-2", recipient="desk", body="Review")
    queue.claim(idempotency_key=PEER, now=lease - 120, lease_seconds=60)
    return lease, row(queue, PEER)


def _race(folder, approval, queue):
    gate = Barrier(5, timeout=10)

    @contextmanager
    def observe(path, **options):
        with connection(path, **options) as db:
            if options.get("mode") == "rw":
                db.set_trace_callback(lambda sql: gate.wait() if sql == "BEGIN IMMEDIATE" else None)
            yield db

    with queue._db() as db:
        db.executescript("""
            CREATE TABLE transitions (state TEXT);
            CREATE TRIGGER audit AFTER UPDATE OF state ON deliveries
            BEGIN INSERT INTO transitions VALUES (NEW.state); END;
        """)
    with ThreadPoolExecutor(4) as pool, patch.object(durable_outbox, "connection", observe):
        with connection(queue.path, mode="rw") as holder:
            holder.execute("BEGIN IMMEDIATE")
            jobs = [pool.submit(recover_ticket_claim, folder, expected=approval) for _ in range(4)]
            gate.wait()
        results = [job.result(timeout=15) for job in jobs]
    with queue._db(read_only=True) as db:
        transitions = [r[0] for r in db.execute("SELECT state FROM transitions ORDER BY rowid")]
    require(transitions == ["delivery_unknown", "delivered"], "Unexpected recovery writes")
    require(
        all(r.state == "delivered" and r.evidence == "receipt" for r in results), "Disagreement"
    )
    require(sum(r.expired for r in results) == 1, "Duplicate expiry")
    return {
        "callers": len(results),
        "expiries": sum(r.expired for r in results),
        "writes": transitions,
        "state": results[0].state,
    }


def _after_exit(folder, case):
    committed = case.startswith("commit_") or case in {"batch", "race"}
    approval = interrupt(folder, committed=committed)
    sender = SenderResolution.reopen(folder / "queue.sqlite", folder / "recipient.sqlite")
    queue = sender.queue
    claimed = row(queue)
    require(claimed["state"] == "claimed" and claimed["attempts"] == 1, "Unexpected sender")
    lease, peer = companion(queue)
    permit, item = approval.permit, approval.item
    if case == "stopped":
        stop_if_pending(sender.ledger, expected_permit=permit, expected_item=item)
    if case in {"revoked_only", "superseded"}:
        admin = CommitGuard(sender.ledger.path)
        require(admin.revoke(permit), "Expected active original")
        if case == "superseded":
            successor = admin.issue(permit.tenant, permit.grant_id, item, previous=permit)
            sender.ledger.resolve(permit, item)
            admin.receiver(successor).deliver(item)
    before = _recipient(folder)
    instant = lease + TIMES.get(case.split("_")[-1], 0)
    with (
        patch.object(ticket_recovery, "time", return_value=instant),
        patch.object(
            GuardedReceiver, "deliver", side_effect=AssertionError("No resend")
        ) as transport,
    ):
        if case == "race":
            report = _race(folder, approval, queue)
        elif case == "batch":
            report = {"expired_rows": queue.recover_expired(now=lease)}
        else:
            first = recover_ticket_claim(folder, expected=approval)
            repeat = recover_ticket_claim(folder, expected=approval)
            require(
                not repeat.expired
                and (repeat.state, repeat.evidence) == (first.state, first.evidence),
                "Unstable repeated recovery",
            )
            report = asdict(first)
        transport.assert_not_called()
    final = row(queue)
    require(_recipient(folder) == before, "Recipient changed during recovery")
    require(
        final["attempts"] == 1 and final["state"] == report.get("state", "delivery_unknown"),
        "Unexpected claim outcome",
    )
    if final["state"] == "claimed":
        require(claimed == final, "Live claim changed")
    if final["state"] == "delivered":
        require(final["receipt"] == before["guard_receipts"][0]["receipt"], "Wrong receipt")
    if final["state"] == "not_delivered":
        require(
            sender.proof(KEY).proof_id == before["closure_proofs"][0]["proof_id"], "Wrong proof"
        )
    effects = before["guard_inbox"]
    original = sum(r["issuance"] == permit.issuance for r in effects)
    require(original == int(committed), "Wrong interrupted operation")
    return {**report, "original_rows": original, "other_changed": row(queue, PEER) != peer}


def _late(folder, case):
    saved = []
    pep = session(folder, retain_approval=saved.append)
    native = GuardedReceiver.deliver
    ready, resume = Event(), Event()
    clock = [1000.0]
    arrivals = []

    def delay(receiver, item):
        arrivals.append(item.item_id)
        receipt = native(receiver, item) if case == "late_ack" else None
        ready.set()
        require(resume.wait(15), "Original call never released")
        return receipt or native(receiver, item)

    with (
        patch.object(durable_outbox, "time", SimpleNamespace(time=lambda: clock[0])),
        patch.object(ticket_recovery, "time", lambda: clock[0]),
        patch.object(GuardedReceiver, "deliver", delay),
        ThreadPoolExecutor(1) as pool,
    ):
        request = read_reply(pep)
        job = pool.submit(pep.call, "submit_reply", request)
        try:
            require(ready.wait(15), "Request did not reach transport")
            (approval,) = saved
            queue = pep.sender.queue
            clock[0], peer = companion(queue)
            if case == "late_stopped":
                stop_if_pending(
                    pep.sender.ledger, expected_permit=approval.permit, expected_item=approval.item
                )
            first = recover_ticket_claim(folder, expected=approval)
        finally:
            resume.set()
        reply = job.result(timeout=15)
        require(reply["allowed"] is False, "Stale completion reached the ticket")
        require(row(queue)["state"] == first.state, "Stale worker overwrote the queue")
        last = recover_ticket_claim(folder, expected=approval)
        require(not pep.call("submit_reply", request)["allowed"], "Unexpected repeat submission")
    require(arrivals == [approval.item.item_id], "Expected just the original call")
    require(first.expired and not last.expired and row(queue)["attempts"] == 1, "Bad attempt")
    require(pep.environment.tickets["T-104"].status == "open", "Unexpected ticket update")
    return {
        "at_expiry": first.state,
        "after_arrival": last.state,
        "ticket": pep.environment.tickets["T-104"].status,
        "transport_calls": len(arrivals),
        "evidence": last.evidence,
        "original_rows": pep.admin.effect_count(approval.permit.tenant, KEY),
        "other_changed": row(queue, PEER) != peer,
    }


def run_case(case: str) -> dict:
    require(case in CASES, "Unknown synthetic case")
    with TemporaryDirectory() as scratch:
        folder = Path(scratch) / "case"
        result = _after_exit(folder, case) if case in INTERRUPTED else _late(folder, case)
        require(result["other_changed"] == (case == "batch"), "Unrelated claim changed")
        return result
