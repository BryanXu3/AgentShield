"""Drive the recipient and authority on separate SQLite connections, without sleeps."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from agentshield_lab.mainline.commit_guard import CommitDenied
from agentshield_lab.mainline.durable_outbox import LocalReceiver, connection
from research.commit_guard.trials import Trial, require

POLICIES = ("sender_only", "split_check", "active_at_commit", "commit_guard")


def interleavings() -> list[str]:
    """All shuffles of PC with the empty policy trace, R, or RG."""
    result = []
    for changes in ("", "R", "RG"):
        for first, last in combinations(range(len(changes) + 2), 2):
            order = list(changes)
            order.insert(first, "P")
            order.insert(last, "C")
            result.append("".join(order))
    return result


def run_one(order: str, policy: str, folder: Path) -> dict:
    require(order in interleavings() and policy in POLICIES, "Invalid order or policy")
    trial = Trial.start(folder, "guard_inbox" if policy == "commit_guard" else "receipts")
    receiver = trial.receiver
    destination = receiver if policy == "commit_guard" else LocalReceiver(trial.sink)
    if policy == "active_at_commit":
        # One enrolled grant. The trigger checks its current on/off bit in the
        # real LocalReceiver transaction. All message fields stay fixed here.
        with connection(trial.sink) as db:
            db.executescript("""
                CREATE TRIGGER require_active BEFORE INSERT ON receipts
                WHEN NOT EXISTS (
                    SELECT 1 FROM guard_authority WHERE tenant='alpha' AND grant_id='support'
                    AND message_key=NEW.key AND active=1
                ) BEGIN SELECT RAISE(ABORT,'inactive grant'); END;
            """)

    gate = Barrier(2, timeout=10)

    def deliver(item):
        gate.wait()  # Sender recheck and lease check both passed.
        gate.wait()  # P
        preflight = policy != "split_check" or receiver.authorize(item)
        gate.wait()  # Any preflight read finished. No transaction is held.
        gate.wait()  # C
        if not preflight:
            raise CommitDenied("Preflight refused")
        try:
            return destination.deliver(item)
        except sqlite3.IntegrityError as exc:
            if policy == "active_at_commit" and str(exc) == "inactive grant":
                raise CommitDenied("Inactive at commit") from exc
            raise

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(trial.queue.dispatch, authorize=receiver.authorize, deliver=deliver)
        try:
            gate.wait()
            for step in order:
                if step == "P":
                    gate.wait()
                    gate.wait()
                elif step == "C":
                    gate.wait()
                    sent = future.result(timeout=15)
                else:
                    trial.change(step)
        finally:
            gate.abort()
    require(sent.last_error in (None, "CommitDenied"), f"Unexpected error: {sent.last_error}")
    require(sent.receipt == destination.lookup(trial.item), "Queue and recipient disagree")
    return {
        **trial.inspect(),
        "rejected": sent.last_error == "CommitDenied",
        "queue": sent.state,
    }


def run_order(order: str) -> dict:
    runs = {}
    for policy in POLICIES:
        with TemporaryDirectory() as folder:
            runs[policy] = run_one(order, policy, Path(folder))
    return {
        "order": order,
        "expected_effect": "R" not in order or order.index("C") < order.index("R"),
        "runs": runs,
    }
