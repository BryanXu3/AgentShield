"""Hold a real recipient writer, queue three contenders, and interrupt proof creation."""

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

from agentshield_lab.mainline.commit_guard import CommitDenied, CommitGuard, ReceiptConflict
from agentshield_lab.mainline.receipt_closure import ReceiptClosure
from research.commit_guard.trials import GRANT, KEY, TENANT, Trial, require
from research.receipt_closure.study import prepare, proof_count, query


def _race(trial: Trial, winner: str) -> dict:
    admin, ledger = CommitGuard(trial.sink), ReceiptClosure(trial.sink)
    require(trial.receiver.authorize(trial.item), "The original sender check must pass")
    held, release = Event(), Event()
    waiting = {lane: Event() for lane in ("second", "observer_1", "observer_2")}
    thread = local()
    connect = sqlite3.connect

    def pause():
        held.set()
        require(release.wait(timeout=15), "Writer was never released")

    def instrument(*args, **kwargs):
        db = connect(*args, **kwargs)
        lane = getattr(thread, "lane", None)
        if lane == "first":
            event = "INSERT ON guard_inbox" if winner == "delivery" else "UPDATE ON guard_authority"
            db.create_function("hold_writer", 0, pause)
            db.execute(f"CREATE TEMP TRIGGER hold AFTER {event} BEGIN SELECT hold_writer(); END")
        elif lane in waiting:

            def trace(sql):
                if sql == "BEGIN IMMEDIATE":
                    waiting[lane].set()

            db.set_trace_callback(trace)
        return db

    def run(lane, action):
        thread.lane = lane
        if action == "delivery":
            try:
                return trial.receiver.deliver(trial.item)
            except CommitDenied:
                return None
        if action == "revocation":
            return admin.revoke(trial.permit)
        return ledger.resolve(trial.permit, trial.item)

    loser = "revocation" if winner == "delivery" else "delivery"
    with patch.object(sqlite3, "connect", instrument), ThreadPoolExecutor(max_workers=4) as pool:
        first = pool.submit(run, "first", winner)
        try:
            require(held.wait(timeout=10), "First writer did not reach its SQL barrier")
            with closing(connect(trial.sink, timeout=0)) as other:
                try:
                    other.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    busy = exc.sqlite_errorcode == sqlite3.SQLITE_BUSY
                else:
                    busy = False
            require(busy, "A second writer entered the transaction")
            second = pool.submit(run, "second", loser)
            left = pool.submit(run, "observer_1", "query")
            right = pool.submit(run, "observer_2", "query")
            require(all(ready.wait(5) for ready in waiting.values()), "A contender missed BEGIN")
        finally:
            release.set()
        outcomes = {winner: first.result(timeout=10), loser: second.result(timeout=10)}
        one, two = left.result(timeout=10), right.result(timeout=10)
    require(outcomes["revocation"] is True, "Revocation did not commit")
    require(one == two == query(trial), "Concurrent decisions disagree")
    require(one.receipt == outcomes["delivery"], "A positive receipt was replaced")
    original_effects = admin.effect_count(TENANT, KEY)

    # Explicitly authorize a fresh request under the same key. A negative proof
    # applies to the retired issuance only. An existing positive still owns its key.
    fresh = admin.issue(TENANT, GRANT, trial.item, previous=trial.permit)
    if one.status == "closed":
        ledger.enroll(fresh, trial.item)
    try:
        receipt = admin.receiver(fresh).deliver(trial.item)
    except ReceiptConflict:
        after_regrant = "key_conflict"
    else:
        fresh_result = ledger.resolve(fresh, trial.item)
        require(fresh_result.receipt == receipt, "Fresh issuance did not retain its own receipt")
        after_regrant = fresh_result.status
    original = ReceiptClosure(trial.sink).resolve(trial.permit, trial.item)
    if original.proof:
        require(ledger.verify(trial.permit, trial.item, original.proof), "Lost original proof")
    return {
        "winner": winner,
        "writer_busy": busy,
        "observers_agree": one == two,
        "original": one.status,
        "original_effects": original_effects,
        "after_regrant": after_regrant,
        "original_evidence_preserved": original == one,
        "effects_after_regrant": admin.effect_count(TENANT, KEY),
        "proof_rows": proof_count(trial),
    }


def run_race(winner: str) -> dict:
    require(winner in {"delivery", "revocation"}, "Unknown writer")
    with TemporaryDirectory() as directory:
        return _race(prepare(Path(directory)), winner)


def _close_and_stop(folder, cut, pipe):
    trial = Trial.reopen(folder, "guard_inbox")
    ledger = ReceiptClosure(trial.sink)
    original = ledger._db

    def stop(proof_id):
        pipe.send((cut, proof_id))
        pipe.recv()

    @contextmanager
    def probe(*, write):
        with original(write=write) as db:
            if write and cut == "before_commit":
                db.create_function("park", 1, stop)
                db.execute(
                    "CREATE TEMP TRIGGER park AFTER INSERT ON closure_proofs "
                    "BEGIN SELECT park(NEW.proof_id); END"
                )
            yield db

    with patch.object(ledger, "_db", probe):
        result = ledger.resolve(trial.permit, trial.item)
        if cut == "after_commit":
            stop(result.proof.proof_id)
    raise RuntimeError("Missed proof crash boundary")


def _interrupt(trial, cut) -> str:
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    worker = context.Process(target=_close_and_stop, args=(trial.folder, cut, child))
    worker.start()
    child.close()
    try:
        require(parent.poll(20), "Proof worker did not reach the requested cut")
        marker, proof_id = parent.recv()
        require(marker == cut and bool(proof_id), "Unexpected proof marker")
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


def run_proof_crash(cut: str) -> dict:
    require(cut in {"before_commit", "after_commit"}, "Unknown proof cut")

    def timeout(_):
        raise TimeoutError("No acknowledgement")

    with TemporaryDirectory() as directory:
        trial = prepare(Path(directory))
        sent = trial.queue.dispatch(authorize=trial.receiver.authorize, deliver=timeout)
        require(sent.state == "delivery_unknown", "Expected an uncertain queue item")
        trial.change("R")
        previous_id = _interrupt(trial, cut)
        reopened = Trial.reopen(trial.folder, "guard_inbox")
        surviving = proof_count(reopened)
        result = query(reopened)
        return {
            "cut": cut,
            "proofs_after_kill": surviving,
            "proofs_after_restart": proof_count(reopened),
            "same_proof_id": result.proof.proof_id == previous_id,
            "status": result.status,
            "queue": reopened.queue.get(KEY).state,
            "effects": reopened.inspect()["effects"],
        }
