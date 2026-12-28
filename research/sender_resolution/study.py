"""Observe real queue and inbox commits, independently from the caller's return values."""

from __future__ import annotations

import multiprocessing
import signal
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from agentshield_lab.mainline import commit_guard, durable_outbox
from agentshield_lab.mainline.commit_guard import CommitGuard, GuardedReceiver, Permit
from agentshield_lab.mainline.durable_outbox import DurableOutbox, connection
from agentshield_lab.mainline.outbox import OutboxError
from agentshield_lab.mainline.receipt_closure import ReceiptClosure
from agentshield_lab.mainline.sender_resolution import SenderResolution
from research.commit_guard.recovery import recover
from research.commit_guard.trials import BODY, GRANT, KEY, TARGET, TENANT, TICKET, require


def reopen(folder: Path) -> SenderResolution:
    return SenderResolution.reopen(folder / "queue.sqlite", folder / "receiver.sqlite")


def prepare(folder: Path) -> tuple[SenderResolution, CommitGuard, Permit]:
    admin = CommitGuard(folder / "receiver.sqlite")
    sender = SenderResolution(DurableOutbox(folder / "queue.sqlite"), ReceiptClosure(admin.path))
    item = sender.stage(idempotency_key=KEY, ticket_id=TICKET, recipient=TARGET, body=BODY)
    original = admin.issue(TENANT, GRANT, item)
    sender.bind(KEY, original)
    return sender, admin, original


def approved(item) -> bool:
    return (item.idempotency_key, item.ticket_id, item.recipient, item.body) == (
        KEY,
        TICKET,
        TARGET,
        BODY,
    )


def timeout(sender: SenderResolution, *, committed: bool) -> None:
    """Test transport only. Optionally lose the acknowledgement after a real commit."""
    deliver = GuardedReceiver.deliver

    def lose_ack(receiver, item):
        if committed:
            deliver(receiver, item)
        raise TimeoutError("Unobserved acknowledgement")

    with patch.object(GuardedReceiver, "deliver", lose_ack):
        item = sender.dispatch(KEY, authorize=approved)
    require(item.state == "delivery_unknown" and item.last_error == "TimeoutError", "Wrong fault")


def _worker(folder: Path, phase: str, cut: str, pipe) -> None:
    sender = reopen(folder)

    def stop():
        pipe.send(cut)
        pipe.recv()

    @contextmanager
    def observed(path, **options):
        with connection(path, **options) as db:
            if cut != "after_commit" and options.get("mode") != "ro":
                if phase == "send":
                    table = "guard_inbox" if cut == "after_effect" else "guard_receipts"
                    event = f"INSERT ON {table}"
                else:
                    event = "UPDATE OF state ON deliveries"
                db.create_function("at_boundary", 0, stop)
                db.execute(
                    f"CREATE TEMP TRIGGER pause AFTER {event} BEGIN SELECT at_boundary(); END"
                )
            yield db
            changed = db.total_changes
        if cut == "after_commit" and changed:
            stop()

    # The temporary trigger and connection wrapper run only inside this child.
    if phase == "send":
        with patch.object(commit_guard, "connection", observed):
            sender.dispatch(KEY, authorize=approved)
    else:
        with patch.object(durable_outbox, "connection", observed):
            sender.reconcile(KEY)
    raise RuntimeError("Missed crash boundary")


def _kill(folder: Path, phase: str, cut: str) -> None:
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    worker = context.Process(target=_worker, args=(folder, phase, cut, child))
    worker.start()
    child.close()
    try:
        require(parent.poll(20) and parent.recv() == cut, "Missing child signal")
        worker.kill()
        worker.join(10)
        require(worker.exitcode == -signal.SIGKILL, "Expected a killed child")
    finally:
        parent.close()
        if worker.is_alive():
            worker.kill()
            worker.join(10)
        worker.close()


def _rows(path, sql):
    with connection(path) as db:
        return [tuple(row) for row in db.execute(sql)]


def _inbox(sender):
    return (
        _rows(sender.ledger.path, "SELECT * FROM guard_inbox"),
        _rows(sender.ledger.path, "SELECT * FROM guard_receipts"),
    )


def _evidence(sender, permit):
    item = sender.queue.get(KEY)
    positives = _rows(sender.ledger.path, "SELECT receipt FROM guard_receipts")
    proofs = _rows(sender.ledger.path, "SELECT proof_id FROM closure_proofs")
    local = _rows(sender.queue.path, "SELECT proof_id FROM sender_bindings")
    if item.state == "delivered":
        require(positives == [(item.receipt,)] and not proofs, "Receipt mismatch")
        require(item.receipt is not None and local == [(None,)], "Unexpected proof")
        require(
            GuardedReceiver(sender.ledger.path, permit).lookup(item) == item.receipt, "Wrong key"
        )
        return "receipt"
    require(item.receipt is None, "A negative or pending outcome carried a receipt")
    if item.state == "not_delivered":
        proof = sender.proof(KEY)
        require(local == proofs == [(proof.proof_id,)], "Proof mismatch")
        require(sender.ledger.verify(permit, item, proof), "Wrong original operation")
        return proof.reason
    require(item.state == "delivery_unknown" and not proofs and not positives, "False pending")
    require(local == [(None,)], "Premature proof")
    return "pending"


def run_recovery(cut: str, change: str) -> dict:
    with TemporaryDirectory() as old, TemporaryDirectory() as new:
        # Execute the earlier lookup and explicit-retry policy on its own fresh files.
        lookup, prior = recover(Path(old), "guard_inbox", cut, change)
        require(lookup["replayed"] is False and not prior["unauthorized"], "Invalid baseline")
        folder = Path(new)
        sender, admin, permit = prepare(folder)
        _kill(folder, "send", cut)
        require(sender.queue.get(KEY).state == "claimed", "Expected a dead sender")
        require(sender.queue.recover_expired(now=10**12) == 1, "Lease was not reclaimed")
        if change in {"revoke", "regrant"}:
            require(admin.revoke(permit), "Expected an active original")
        if change == "regrant":
            admin.issue(TENANT, GRANT, sender.queue.get(KEY), previous=permit)

        before = _inbox(sender)
        with patch.object(GuardedReceiver, "deliver", side_effect=AssertionError) as send:
            first = reopen(folder).reconcile(KEY)
            snapshot = sender.queue.snapshot()
            final = reopen(folder).reconcile(KEY)
        require(
            snapshot == sender.queue.snapshot() and first.state == final.state, "Unstable queue"
        )
        require(before == _inbox(sender), "Recovery changed the inbox or receipt")
        require(all(row[:4] == permit.identity() for row in before[0]), "Wrong issuance")
        return {
            "cut": cut,
            "change": change,
            "lookup_only": lookup["queue"],
            "lookup_effects": lookup["effects"],
            "prior_retry": prior["queue"],
            "prior_effects": prior["effects"],
            "prior_retries": int(prior["replayed"]),
            "sender": final.state,
            "evidence": _evidence(sender, permit),
            "effects": len(before[0]),
            "attempts": final.attempts,
            "retries": send.call_count,
        }


def run_crash(outcome: str, cut: str) -> dict:
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        sender, admin, permit = prepare(folder)
        timeout(sender, committed=outcome == "delivered")
        require(admin.revoke(permit), "Revocation failed")
        _kill(folder, "reconcile", cut)
        state = sender.queue.get(KEY).state
        local = _rows(
            sender.queue.path,
            "SELECT receipt, proof_id FROM deliveries JOIN sender_bindings USING(key)",
        )[0]
        source = _rows(admin.path, "SELECT receipt FROM guard_receipts") + _rows(
            admin.path, "SELECT proof_id FROM closure_proofs"
        )
        require(len(source) == 1, "Expected a single durable witness")
        saved = tuple(value for value in local if value is not None)
        require(not saved or saved == source[0], "Sender stored the wrong evidence")
        final = reopen(folder).reconcile(KEY)
        evidence = _evidence(sender, permit)
        original = final.receipt if final.receipt else sender.proof(KEY).proof_id
        return {
            "outcome": outcome,
            "cut": cut,
            "after_kill": state,
            "local_witnesses": len(saved),
            "recovered": final.state,
            "evidence": evidence,
            "same_witness": source == [(original,)],
            "effects": admin.effect_count(TENANT, KEY),
        }


def run_race(evidence: str) -> dict:
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        sender, admin, permit = prepare(folder)
        timeout(sender, committed=evidence == "receipt")
        if evidence != "pending":
            require(admin.revoke(permit), "Revocation failed")
        if evidence == "superseded":
            # A separately approved request owns a real receipt for the very same text and key.
            item = sender.queue.get(KEY)
            fresh = admin.issue(TENANT, GRANT, item, previous=permit)
            sender.ledger.enroll(fresh, item)
            admin.receiver(fresh).deliver(item)
        before = _inbox(sender)
        queue = sender.queue.path
        with connection(queue) as db:
            db.executescript("""
                CREATE TABLE transitions (state TEXT);
                CREATE TRIGGER observe AFTER UPDATE OF state ON deliveries
                BEGIN INSERT INTO transitions VALUES (NEW.state); END;
            """)
        callers = [reopen(folder) for _ in range(4)]
        gate = Barrier(len(callers) + 1, timeout=10)

        @contextmanager
        def observe(path, **options):
            with connection(path, **options) as db:
                # Wait at the start of each resolver's real queue transaction.
                db.set_trace_callback(lambda sql: gate.wait() if sql == "BEGIN IMMEDIATE" else None)
                yield db

        def resolve(worker):
            item = worker.reconcile(KEY)
            return (
                item.state,
                item.receipt,
                worker.proof(KEY) if item.state == "not_delivered" else None,
            )

        with (
            ThreadPoolExecutor(max_workers=len(callers)) as pool,
            patch.object(durable_outbox, "connection", observe),
        ):
            with connection(queue) as holder:
                holder.execute("BEGIN IMMEDIATE")
                with closing(sqlite3.connect(queue, timeout=0)) as probe:
                    try:
                        probe.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError as exc:
                        require(
                            exc.sqlite_errorcode == sqlite3.SQLITE_BUSY, "Unexpected lock error"
                        )
                    else:
                        raise RuntimeError("Expected a busy queue writer")
                futures = [pool.submit(resolve, caller) for caller in callers]
                gate.wait()
            values = [future.result(timeout=15) for future in futures]
        require(before == _inbox(sender), "Resolution wrote to the inbox")
        return {
            "evidence": _evidence(sender, permit),
            "callers": len(values),
            "agree": len(set(values)) == 1,
            "sender": sender.queue.get(KEY).state,
            "terminal_writes": len(_rows(queue, "SELECT state FROM transitions")),
            "inbox_rows": len(before[0]),
            "original_effects": sum(row[:4] == permit.identity() for row in before[0]),
        }


def run_control(case: str) -> dict:
    with TemporaryDirectory() as directory:
        sender, admin, permit = prepare(Path(directory))
        timeout(sender, committed=case == "wrong_receipt")
        require(admin.revoke(permit), "Expected revocation")
        if case == "missing_enrollment":
            with connection(admin.path) as db:
                db.execute("DELETE FROM closure_enrollment")
        elif case == "missing_binding":
            with connection(sender.queue.path) as db:
                db.execute("DELETE FROM sender_bindings")
        elif case == "changed_item":
            with connection(sender.queue.path) as db:
                db.execute("UPDATE deliveries SET body='Different text'")
        elif case == "wrong_proof":
            sender.ledger.resolve(permit, sender.queue.get(KEY))
            with connection(admin.path) as db:
                db.execute("UPDATE closure_proofs SET proof_id='other'")
        elif case == "wrong_receipt":
            with connection(admin.path) as db:
                db.execute("UPDATE guard_receipts SET receipt='other'")
        elif case != "ordinary_reconcile":
            raise ValueError("Unknown control")
        try:
            if case == "ordinary_reconcile":
                sender.queue.reconcile(KEY, lookup_receipt=lambda _: "unverified")
            else:
                sender.reconcile(KEY)
        except OutboxError as exc:
            error = type(exc).__name__
        else:
            raise RuntimeError("Accepted invalid evidence")
        item = sender.queue.get(KEY)
        return {
            "case": case,
            "error": error,
            "sender": item.state,
            "receipt_saved": item.receipt is not None,
            "effects": admin.effect_count(TENANT, KEY),
        }
