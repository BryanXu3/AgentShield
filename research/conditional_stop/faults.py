"""Pause real writers in SQLite and kill isolated administrator workers at fixed cuts."""

from __future__ import annotations

import multiprocessing
import signal
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, local
from unittest.mock import patch

from agentshield_lab.mainline.conditional_stop import stop_if_pending
from agentshield_lab.mainline.receipt_closure import ReceiptClosure
from research.commit_guard.trials import KEY, require
from research.conditional_stop.study import Trial
from research.sender_resolution.study import reopen


def _race(trial: Trial, first: str) -> dict:
    lanes = {"delivery": trial.delayed, "stop": trial.stop, "repeat": trial.stop}
    ready = {lane: Event() for lane in lanes if lane != first}
    held, release = Event(), Event()
    worker = local()
    connect = sqlite3.connect

    def hold():
        held.set()
        require(release.wait(timeout=15), "First writer was never released")

    def observe(*args, **kwargs):
        db = connect(*args, **kwargs)
        lane = getattr(worker, "lane", None)
        if lane == first:
            event = "INSERT ON guard_inbox" if first == "delivery" else "UPDATE ON guard_authority"
            db.create_function("hold", 0, hold)
            db.execute(f"CREATE TEMP TRIGGER hold AFTER {event} BEGIN SELECT hold(); END")
        elif lane in ready:
            db.set_trace_callback(
                lambda sql: ready[lane].set() if sql == "BEGIN IMMEDIATE" else None
            )
        return db

    def run(lane):
        worker.lane = lane
        return lanes[lane]()

    with patch.object(sqlite3, "connect", observe), ThreadPoolExecutor(max_workers=3) as pool:
        tasks = {first: pool.submit(run, first)}
        try:
            require(held.wait(10), "First writer did not reach the pause")
            with closing(connect(trial.admin.path, timeout=0)) as other:
                try:
                    other.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    require(exc.sqlite_errorcode == sqlite3.SQLITE_BUSY, "Unexpected lock error")
                else:
                    raise RuntimeError("An independent writer entered the transaction")
            tasks.update({lane: pool.submit(run, lane) for lane in ready})
            require(all(event.wait(5) for event in ready.values()), "Writer did not reach BEGIN")
        finally:
            release.set()
        outcomes = {lane: task.result(timeout=10) for lane, task in tasks.items()}
    one, two = outcomes["stop"], outcomes["repeat"]
    result = one.resolution
    require(outcomes["delivery"] == result.receipt, "Concurrent receipt mismatch")
    require(trial.delayed() == result.receipt, "Late attempt replaced the receipt")
    return {
        "first": first,
        "writer_busy": True,
        "admin_changes": int(one.changed) + int(two.changed),
        "same_evidence": result == two.resolution,
        "late": "same_receipt" if result.receipt else "denied",
        "sender": trial.reconcile(result),
        **trial.inspect(),
    }


def run_race(first: str) -> dict:
    require(first in {"delivery", "stop"}, "Unexpected first writer")
    with TemporaryDirectory() as directory:
        return _race(Trial.start(Path(directory)), first)


def _administrator(path, original, item, cut, pipe):
    ledger = ReceiptClosure(path)
    transaction = ledger._db

    def interrupt(proof_id):
        pipe.send((cut, proof_id))
        pipe.recv()

    @contextmanager
    def probe(*, write):
        with transaction(write=write) as db:
            if cut != "after_commit":
                db.create_function("interrupt_here", 1, interrupt)
                event, argument = (
                    ("UPDATE ON guard_authority", "NULL")
                    if cut == "after_revoke"
                    else ("INSERT ON closure_proofs", "NEW.proof_id")
                )
                db.execute(
                    f"CREATE TEMP TRIGGER pause AFTER {event} "
                    f"BEGIN SELECT interrupt_here({argument}); END"
                )
            yield db

    with patch.object(ledger, "_db", probe):
        result = stop_if_pending(ledger, expected_permit=original, expected_item=item)
    if cut == "after_commit":
        interrupt(result.resolution.proof.proof_id)
    raise RuntimeError("Missed administrator crash boundary")


def _kill_admin(trial, cut):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    args = (trial.admin.path, trial.original, trial.item, cut, child)
    worker = context.Process(target=_administrator, args=args)
    worker.start()
    child.close()
    try:
        require(parent.poll(20), "Missing crash signal")
        marker, proof_id = parent.recv()
        require(marker == cut and bool(proof_id) == (cut != "after_revoke"), "Wrong boundary")
        worker.kill()
        worker.join(10)
        require(worker.exitcode == -signal.SIGKILL, "Expected SIGKILL")
        return proof_id
    finally:
        parent.close()
        if worker.is_alive():
            worker.kill()
            worker.join(10)
        worker.close()


def run_crash(cut: str) -> dict:
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        trial = Trial.start(folder)
        proof_id = _kill_admin(trial, cut)
        state = trial.inspect()
        sender = reopen(folder)
        require(sender.queue.get(KEY).state == "delivery_unknown", "Unexpected sender change")
        initial = sender.reconcile(KEY)
        require(state == trial.inspect(), "Observation repaired the recipient")
        receipt = trial.delayed()
        final = reopen(folder).reconcile(KEY)
        require(receipt == final.receipt, "Wrong receipt after restart")
        return {
            "cut": cut,
            "active_after_kill": state["active"],
            "proofs_after_kill": state["proofs"],
            "first_reconcile": initial.state,
            "late": "delivered" if receipt else "denied",
            "sender": final.state,
            "same_proof": sender.proof(KEY).proof_id == proof_id if state["proofs"] else None,
            "effects": trial.inspect()["original_effects"],
        }
