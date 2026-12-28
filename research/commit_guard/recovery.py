"""Kill real senders at deterministic SQL and transport boundaries, then reopen both files."""

from __future__ import annotations

import multiprocessing
import signal
from collections.abc import Callable
from contextlib import contextmanager
from multiprocessing.connection import Connection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agentshield_lab.mainline import commit_guard, durable_outbox
from agentshield_lab.mainline.commit_guard import CommitDenied
from agentshield_lab.mainline.durable_outbox import LocalReceiver, connection
from agentshield_lab.mainline.outbox import OutboxItem
from research.commit_guard.trials import KEY, Trial, require

CUTS = ("after_effect", "before_commit", "after_commit")
CHANGES = {"steady": "", "revoke": "R", "regrant": "RG"}


class SplitWriter:
    """This comparison sink appends first and stores the receipt in a later transaction."""

    def __init__(self, trial: Trial, after_effect: Callable[[], None] | None = None):
        self.trial = trial
        self.local = LocalReceiver(trial.sink)
        self.after_effect = after_effect

    def lookup(self, item: OutboxItem) -> str | None:
        return self.local.lookup(item)

    def deliver(self, item: OutboxItem) -> str:
        with connection(self.trial.sink) as db:
            db.execute("BEGIN IMMEDIATE")
            # The writer lock keeps authority stable even for these separate reads.
            if old := self.lookup(item):
                return old
            if not self.trial.receiver.authorize(item):
                raise CommitDenied("No current permit for this message")
            db.execute(
                "INSERT INTO split_inbox VALUES (?,?,?,?,?)",
                (item.idempotency_key, item.item_id, item.ticket_id, item.recipient, item.body),
            )
        if self.after_effect:
            self.after_effect()
        return self.local.deliver(item)


def _sender(folder: Path, table: str, cut: str, pipe: Connection) -> None:
    trial = Trial.reopen(folder, table)

    def stop() -> None:
        pipe.send(cut)
        pipe.recv()  # Parent verifies the marker, then kills only this child.

    guarded = trial.table == "guard_inbox"
    destination = (
        trial.receiver if guarded else SplitWriter(trial, stop if cut == "after_effect" else None)
    )

    @contextmanager
    def observed_connection(path, **options):
        with connection(path, **options) as db:
            probe_insert = cut == "before_commit" or (cut == "after_effect" and guarded)
            if Path(path) == trial.sink and probe_insert and options.get("mode") != "ro":
                observed_table = "guard_receipts" if guarded else "receipts"
                if cut == "after_effect" and guarded:
                    observed_table = "guard_inbox"
                # A connection-local test probe. The application SQL is unchanged.
                db.create_function("pause_here", 0, stop)
                db.execute(
                    f"CREATE TEMP TRIGGER pause AFTER INSERT ON {observed_table} "
                    "BEGIN SELECT pause_here(); END"
                )
            yield db

    def transport(item):
        receipt = destination.deliver(item)
        if cut == "after_commit":
            stop()
        return receipt

    module = commit_guard if guarded else durable_outbox
    with patch.object(module, "connection", observed_connection):
        result = trial.queue.dispatch(authorize=trial.receiver.authorize, deliver=transport)
    raise RuntimeError(f"Missed crash boundary: {result.last_error}")


def _kill_at(folder: Path, table: str, cut: str) -> None:
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    worker = context.Process(target=_sender, args=(folder, table, cut, child))
    worker.start()
    child.close()
    try:
        require(parent.poll(20) and parent.recv() == cut, f"Worker did not reach {cut}")
        worker.kill()
        worker.join(10)
        require(worker.exitcode == -signal.SIGKILL, "Worker did not exit by SIGKILL")
    finally:
        parent.close()
        if worker.is_alive():
            worker.kill()
            worker.join(10)
        worker.close()


def recover(folder: Path, table: str, cut: str, change: str) -> tuple[dict, dict]:
    Trial.start(folder, table).persist_permit()
    _kill_at(folder, table, cut)
    trial = Trial.reopen(folder, table)
    # No real-time delay or racing the worker's lease. Advance only the outbox
    # recovery clock after the child is known dead.
    queue = trial.queue
    require(queue.get(KEY).state == "claimed", "The sender finalized before the kill")
    require(queue.recover_expired(now=10**12) == 1, "The abandoned lease was not recovered")
    before = trial.inspect()
    for step in CHANGES[change]:
        trial.change(step)
    trial = Trial.reopen(folder, table)
    sink = trial.receiver if trial.table == "guard_inbox" else SplitWriter(trial)
    item = queue.reconcile(KEY, lookup_receipt=sink.lookup)
    require(trial.inspect() == before, "Lookup changed a committed effect")
    lookup_only = {
        **before,
        "queue": item.state,
        "replayed": False,
        "rejected": False,
    }
    replayed = item.state == "delivery_unknown"
    rejected = False
    if replayed:
        # This is a deliberate retry of the *original* operation, never a new
        # queue claim or a send inside lookup. It requires a cooperating sink.
        try:
            sink.deliver(item)
        except CommitDenied:
            rejected = True
        item = queue.reconcile(KEY, lookup_receipt=sink.lookup)
    require(item.receipt == sink.lookup(item), "Reconciliation returned another receipt")
    return lookup_only, {
        **trial.inspect(),
        "queue": item.state,
        "replayed": replayed,
        "rejected": rejected,
    }


def run_recovery(cut: str, change: str) -> dict:
    require(cut in CUTS and change in CHANGES, "Unknown recovery trial")
    with TemporaryDirectory() as folder:
        lookup_only, guarded = recover(Path(folder), "guard_inbox", cut, change)
    with TemporaryDirectory() as folder:
        split_before, split = recover(Path(folder), "split_inbox", cut, change)
    return {
        "cut": cut,
        "change": change,
        "before_retry": {
            "split_writes": {k: split_before[k] for k in ("effects", "receipts")},
            "commit_guard": {k: lookup_only[k] for k in ("effects", "receipts")},
        },
        "runs": {"lookup_only": lookup_only, "split_writes": split, "commit_guard": guarded},
    }
