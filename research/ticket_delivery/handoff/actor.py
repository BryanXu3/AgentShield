"""Internal child process for the synthetic handoff study."""

from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from time import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from agentshield_lab.mainline import approval_store, durable_outbox, pep
from agentshield_lab.mainline.approval_store import ApprovalStore, ApprovalStoreError, handoff_paths
from agentshield_lab.mainline.business import BusinessEnvironment
from agentshield_lab.mainline.commit_guard import GuardedReceiver
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.outbox import OutboxError
from agentshield_lab.mainline.pep import GrantStore, PolicyEnforcementPoint
from agentshield_lab.mainline.ticket_delivery import TicketDelivery
from research.ticket_delivery.inspection.interrupt import CUTS, EXIT_AT_CUT
from research.ticket_delivery.worker import read_reply, require

EXPIRES = datetime(2001, 1, 2, tzinfo=UTC)


@contextmanager
def _interrupt_update(path, **options):
    with connection(path, **options) as db:
        yield db
        require(db.in_transaction and db.total_changes == 1, "Expected one uncommitted save")
        os._exit(EXIT_AT_CUT)


def _race(store, approval, path):
    gate = Barrier(5, timeout=10)
    changes = []

    @contextmanager
    def observe(path, **options):
        with connection(path, **options) as db:
            db.set_trace_callback(lambda sql: gate.wait() if sql == "BEGIN IMMEDIATE" else None)
            yield db
            count = db.total_changes
        changes.append(count)

    with ThreadPoolExecutor(4) as pool, patch.object(approval_store, "connection", observe):
        with connection(path, mode="rw") as lock:
            lock.execute("BEGIN IMMEDIATE")
            jobs = [pool.submit(store.retain, approval) for _ in range(4)]
            gate.wait()
        for job in jobs:
            job.result(timeout=15)
    require(sorted(changes) == [0, 0, 0, 1], "Expected just one committed save")
    return {"writers": len(changes), "writes": sum(changes)}


def send(root, case):
    private, delivery = handoff_paths(root)
    if case == "replacement":
        private = root / "replacement"
    historical = case == "source_expired"
    principal, task, grant = t104_contracts(expires_at=EXPIRES if historical else None)
    grants = GrantStore()
    grants.issue(grant)
    store = ApprovalStore.create(private, delivery=delivery, source_grant=grant)
    counts = {}

    def retain(approval):
        if case == "before_save":
            os._exit(EXIT_AT_CUT)
        if case == "during_save":
            with patch.object(approval_store, "connection", _interrupt_update):
                store.retain(approval)
        elif case == "concurrent":
            counts.update(_race(store, approval, private / "approval.sqlite"))
        else:
            store.retain(approval)
        if case == "after_save":
            os._exit(EXIT_AT_CUT)

    sender = TicketDelivery(
        delivery, principal, task, grants, grant.grant_id, retain_approval=retain
    )
    cut = case if case in CUTS else "after_claim" if case == "superseded" else "after_commit"
    owner, name = CUTS[cut]
    operation = getattr(owner, name)

    def interrupt(*args, **kwargs):
        operation(*args, **kwargs)
        if case == "superseded":
            # Separate administrator action before exit. The reader has no such authority.
            permit, item = sender.approval.permit, sender.approval.item
            require(sender.admin.revoke(permit), "Original permission inactive")
            successor = sender.admin.issue(permit.tenant, permit.grant_id, item, previous=permit)
            sender.sender.ledger.resolve(permit, item)
            sender.admin.receiver(successor).deliver(item)
        os._exit(EXIT_AT_CUT)

    normal = case in ("normal", "concurrent")
    start = time() + 3600 if case == "active" else 1000.0
    clock = SimpleNamespace(now=lambda tz: datetime(2001, 1, 1, tzinfo=tz))
    with (
        patch.object(pep, "datetime", clock) if historical else nullcontext(),
        patch.object(durable_outbox, "time", SimpleNamespace(time=lambda: start)),
        nullcontext() if normal else patch.object(owner, name, interrupt),
    ):
        reply = sender.call("submit_reply", read_reply(sender))
    require(
        normal and reply["allowed"] and sender.approval == store.load(), "Unexpected submission"
    )
    return counts


def recover(root):
    with patch.object(GuardedReceiver, "deliver", side_effect=AssertionError("Unexpected send")):
        try:
            private, delivery = handoff_paths(root)
            store = ApprovalStore.reopen(private, delivery=delivery)
            return {"approval": "retained", **asdict(store.recover())}
        except ApprovalStoreError as error:
            reason = str(error)
        except OutboxError:
            reason = "retained"
    return {"approval": reason, "state": "review", "expired": False, "evidence": "unchecked"}


def expired_read():
    """Independent control. Recovery receives no source grant."""
    principal, task, grant = t104_contracts(expires_at=EXPIRES)
    grants = GrantStore()
    grants.issue(grant)
    control = PolicyEnforcementPoint(BusinessEnvironment(), principal, task, grants, grant.grant_id)
    reply = control.call("get_ticket", {"ticket_id": task.ticket_ref})
    require(not reply["allowed"] and reply["reason"] == "grant_expired", "Expected stale grant")
    return reply["reason"]


if __name__ == "__main__":
    (role,) = sys.argv[1:]
    require(Path("synthetic-study").is_file(), "Synthetic study directory required")
    result = recover(Path.cwd()) if role == "recover" else send(Path.cwd(), role)
    print(json.dumps(result))
