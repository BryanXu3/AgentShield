"""Race two legitimate retries and four single-field changes at one inbox key."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from agentshield_lab.mainline.commit_guard import CommitDenied, CommitGuard, ReceiptConflict
from research.commit_guard.trials import GRANT, KEY, TENANT, Trial, require


def run_contention() -> dict:
    with TemporaryDirectory() as folder:
        trial = Trial.start(Path(folder), "guard_inbox")
        queue, receiver = trial.queue, trial.receiver

        def timeout(_):
            raise TimeoutError("No reply from the transport")

        item = queue.dispatch(authorize=receiver.authorize, deliver=timeout)
        require(item.state == "delivery_unknown", "Expected an ambiguous delivery")
        changes = [
            replace(item, body="A different decision"),
            replace(item, ticket_id="T-105"),
            replace(item, recipient="other-case"),
            replace(item, item_id="another-queue-item"),
        ]
        attempts = [item, replace(item), *changes]
        gate = Barrier(len(attempts), timeout=10)

        def submit(request):
            gate.wait()
            try:
                return trial.receiver.deliver(request)
            except (CommitDenied, ReceiptConflict):
                # A changed request can be first (no permission) or arrive after
                # the real write (key conflict). Both must leave no new effect.
                return None

        with ThreadPoolExecutor(max_workers=len(attempts)) as pool:
            first, second, *bad = pool.map(submit, attempts)

        queue_item = queue.reconcile(KEY, lookup_receipt=receiver.lookup)
        conflicts = 0
        for request in changes:
            try:
                receiver.lookup(request)
            except ReceiptConflict:
                conflicts += 1
        trial.change("R")
        admin = CommitGuard(trial.sink)
        fresh = admin.issue(TENANT, GRANT, trial.item, previous=trial.permit)
        historical = receiver.deliver(item)
        try:
            admin.receiver(fresh).deliver(item)
        except ReceiptConflict:
            successor_conflict = True
        else:
            successor_conflict = False
        return {
            **trial.inspect(),
            "queue": queue_item.state,
            "valid_retries": 2,
            "same_receipt": bool(first) and first == second == queue_item.receipt == historical,
            "changed_requests": len(bad),
            "changed_rejected": bad.count(None),
            "lookup_conflicts": conflicts,
            "successor_conflict": successor_conflict,
        }
