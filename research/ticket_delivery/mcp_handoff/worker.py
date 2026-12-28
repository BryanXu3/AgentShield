"""Internal fixture process for the stdio study. No input paths or live services."""

from __future__ import annotations

import asyncio
import fcntl
import os
import sys
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from mcp.server.stdio import stdio_server

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from agentshield_lab.mainline import durable_outbox
from agentshield_lab.mainline.approval_store import ApprovalStore, handoff_paths
from agentshield_lab.mainline.commit_guard import GuardedReceiver
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.outbox import OutboxError
from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.ticket_delivery import TicketDelivery
from research.ticket_delivery.inspection.interrupt import CUTS, EXIT_AT_CUT
from research.ticket_delivery.mcp_handoff.gateway import status_server, submission_server
from research.ticket_delivery.worker import require

DISCONNECTS = ("after_claim", "after_commit", "before_response")
CASES = (
    "normal",
    "wrong_subject",
    "over_scope",
    "extra_arguments",
    "refresh_mismatch",
    "reply_mismatch",
    "revoked",
    "lost_approval",
    *DISCONNECTS,
)


def _exit():
    Path("interrupted").touch(exist_ok=False)
    os._exit(EXIT_AT_CUT)


def _sender(case, stack):
    principal, task, grant = t104_contracts()
    if case == "wrong_subject":
        principal = replace(principal, user_id="different")
    grants = GrantStore()
    grants.issue(grant)
    private, delivery = handoff_paths(Path.cwd())
    store = ApprovalStore.create(private, delivery=delivery, source_grant=grant)
    pep = TicketDelivery(
        delivery, principal, task, grants, grant.grant_id, retain_approval=store.retain
    )
    if case in ("after_claim", "after_commit"):
        owner, method = CUTS[case]
        native = getattr(owner, method)

        def finish_then_exit(*args, **kwargs):
            native(*args, **kwargs)
            _exit()

        stack.enter_context(patch.object(owner, method, finish_then_exit))
        stack.enter_context(
            patch.object(durable_outbox, "time", SimpleNamespace(time=lambda: 1000.0))
        )
    if case in ("refresh_mismatch", "reply_mismatch"):
        refresh = case == "refresh_mismatch"
        method = "query_customer" if refresh else "submit_reply"
        execute = getattr(pep.environment, method)
        calls = 0

        def change_result(*args, **kwargs):
            nonlocal calls
            calls += 1
            record = execute(*args, **kwargs)
            if calls == (2 if refresh else 1):
                record = {**record, ("customer_ref" if refresh else "ticket_id"): "different"}
            return record

        stack.enter_context(patch.object(pep.environment, method, change_result))

    server = submission_server(pep)

    async def after_result(ctx, call_next):
        result = await call_next(ctx)
        if (
            ctx.method == "tools/call"
            and ctx.params["name"] == "submit_reply"
            and result["structuredContent"]["code"] == "replied"
        ):
            if case == "before_response":
                _exit()
            if case == "revoked":
                grants.revoke(grant.grant_id)
        return result

    server.middleware.append(after_result)
    return server


def _observer():
    try:
        private, delivery = handoff_paths(Path.cwd())
        result = ApprovalStore.reopen(private, delivery=delivery).recover()
    except OutboxError:
        result = None
    return status_server(result)


def _instrument(stack):
    # Record only counts. A second deliver would otherwise be hidden by inbox deduplication.
    original = GuardedReceiver.deliver

    def record(receiver, item):
        with Path("events").open("ab") as trace:
            trace.write(b"D")
        return original(receiver, item)

    stack.enter_context(patch.object(GuardedReceiver, "deliver", record))


async def _count(ctx, call_next):
    token = {"initialize": b"I", "tools/list": b"L", "tools/call": b"C"}.get(ctx.method)
    if token:
        with Path("events").open("ab") as trace:
            trace.write(token)
    return await call_next(ctx)


async def serve(server):
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    (role,) = sys.argv[1:]
    with Path("synthetic-study").open() as marker, ExitStack() as stack:
        fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
        case = marker.read()
        require(case in CASES and role in ("sender", "observer"), "Unexpected fixture")
        _instrument(stack)
        server = _sender(case, stack) if role == "sender" else _observer()
        server.middleware.append(_count)
        asyncio.run(serve(server))
        Path(role + "-closed").touch(exist_ok=False)
