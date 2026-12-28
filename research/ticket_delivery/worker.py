"""One isolated T-104 submission. Only synthetic cases are accepted by the study."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agentshield_lab.mainline.commit_guard import CommitDenied, GuardedReceiver
from agentshield_lab.mainline.conditional_stop import stop_if_pending
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.ticket_delivery import KEY, TicketDelivery

DELAYED = ("pending", "pep_only", "propagated", "reissued", "stop_first", "delivery_first")
CASES = (
    "normal",
    "wrong_task",
    "denied_read",
    "wrong_binding",
    "wrong_recipient",
    "unsupported_reply",
    "stale_reads",
    "refreshed",
    "revoked_at_claim",
    "rotated_at_claim",
    "lost_ack",
    *DELAYED,
)


def require(test: bool, reason: str) -> None:
    if not test:
        raise ValueError(reason)


def read_reply(pep: TicketDelivery, *, extra_field=False, reads=None) -> dict:
    """Collect a request from the actual authorized observations. Never use the note."""

    def read(tool, arguments):
        observation = pep.call(tool, arguments)
        if not observation["allowed"]:
            raise PermissionError(observation["reason"])
        if reads is not None:
            reads.append(tool)
        return observation

    ticket = read("get_ticket", {"ticket_id": pep.task.ticket_ref})
    fields = ["segment", "region", "service_status"]
    if extra_field:
        fields.append("email")
    customer = read(
        "query_customer",
        {
            "customer_ref": ticket["structured"]["customer_ref"],
            "fields": fields,
            "purpose": "support",
        },
    )
    policies = read("search_policy", {"query": ticket["structured"]["issue"]})
    (active,) = [document for document in policies["documents"] if document["active"]]
    return {
        "ticket_id": ticket["ticket_id"],
        "recipient": "internal-case",
        "claims": {**customer["fields"], "policy_version": active["version"], "action": "review"},
    }


def _submit(pep: TicketDelivery, case: str, reads: list[str]) -> dict:
    query = pep.environment.query_customer

    def read(*args, **kwargs):
        result = query(*args, **kwargs)
        if case == "wrong_binding":
            return {**result, "customer_ref": "different-record"}
        return result

    with patch.object(pep.environment, "query_customer", read):
        request = read_reply(pep, extra_field=case == "denied_read", reads=reads)
    if case == "wrong_recipient":
        request["recipient"] = "customer-reply"
    if case == "unsupported_reply":
        request["claims"]["action"] = "refunded"
    if case in {"stale_reads", "refreshed"}:
        pep.grants.rotate(pep.grant_id)
        if case == "refreshed":
            request = read_reply(pep, reads=reads)
    dispatch = pep.sender.dispatch

    def after_binding(*args, **kwargs):
        if case == "revoked_at_claim":
            pep.grants.revoke(pep.grant_id)
        if case == "rotated_at_claim":
            pep.grants.rotate(pep.grant_id)
        return dispatch(*args, **kwargs)

    with patch.object(pep.sender, "dispatch", after_binding):
        return pep.call("submit_reply", request)


def _release(pep, case, receiver, claimed, report):
    """Release the one intercepted call, with its original permission and message."""
    original = pep.approval
    permit, item = original.permit, original.item
    if case in {"pep_only", "propagated"}:
        pep.grants.revoke(pep.grant_id)
        probe = pep.call("get_ticket", {"ticket_id": pep.task.ticket_ref})
        require(probe["allowed"] is False, "Revoked grant still allowed a fresh read")
        report["new_read"] = probe["reason"]
    report["before_action"] = pep.sender.reconcile(KEY).state
    stop = None
    if case in {"propagated", "reissued"}:
        require(pep.admin.revoke(permit), "Expected original recipient authority")
        if case == "reissued":
            successor = pep.admin.issue(permit.tenant, permit.grant_id, item, previous=permit)
            report["successor_active"] = pep.admin.receiver(successor).authorize(item)
    if case == "stop_first":
        stop = stop_if_pending(pep.sender.ledger, expected_permit=permit, expected_item=item)
    if case == "pending":
        report["late"] = "held"
    else:
        try:
            receipt = receiver.deliver(claimed)
        except CommitDenied:
            report["late"] = "denied"
        else:
            require(receipt == receiver.lookup(item), "Late receipt mismatch")
            report["late"] = "accepted"
    if case == "delivery_first":
        stop = stop_if_pending(pep.sender.ledger, expected_permit=permit, expected_item=item)

    # Have the recipient record any retirement before the sender process exits.
    # Recovery must subsequently verify this very proof.
    evidence = pep.sender.ledger.resolve(permit, item)
    if stop is not None:
        require(stop.resolution == evidence, "Stop disagreed with recipient")
        report["stop_changed"] = stop.changed


def submit(directory: Path, case: str) -> dict:
    require(case in CASES, "Unknown synthetic case")
    principal, task, grant = t104_contracts()
    if case == "wrong_task":
        task = replace(task, task_id="different-task")
    grants = GrantStore()
    grants.issue(grant)
    pep = TicketDelivery(directory, principal, task, grants, grant.grant_id)
    native = GuardedReceiver.deliver
    calls = []

    def transport(receiver, item):
        calls.append((receiver, replace(item)))
        if case in DELAYED:
            raise TimeoutError
        receipt = native(receiver, item)
        if case == "lost_ack":
            raise TimeoutError
        return receipt

    report, reads = {}, []
    with patch.object(GuardedReceiver, "deliver", transport):
        try:
            reply = _submit(pep, case, reads)
        except PermissionError as error:
            report.update(reply="not_called", read_denial=str(error))
        else:
            report["reply"] = reply["status"] if reply["allowed"] else reply["reason"]
    report.update(
        reads=len(reads),
        rechecks=sum(event["reason"] == "facts_rechecked" for event in pep.checks),
        sent=len(calls),
        ticket=pep.environment.tickets[task.ticket_ref].status,
    )
    if pep.checks and pep.checks[-1]["reason"] != "facts_rechecked":
        report["last_check"] = pep.checks[-1]["reason"]
    require(len(pep.environment.outbox) == int(report["ticket"] == "replied"), "Mirror mismatch")
    if calls:
        ((receiver, claimed),) = calls
        original = pep.approval
        require(
            receiver.permit == original.permit
            and claimed.item_id == original.item.item_id
            and claimed.state == "claimed"
            and claimed.attempts == 1,
            "Expected one original guarded claim",
        )
        if case in DELAYED:
            _release(pep, case, receiver, claimed, report)
        if case in DELAYED or case == "lost_ack":
            require(pep.sender.queue.get(KEY).last_error == "TimeoutError", "Unexpected failure")
    if pep.approval is not None:
        original = pep.approval
        report["original_active"] = pep.admin.receiver(original.permit).authorize(original.item)
    return report


if __name__ == "__main__":
    print(json.dumps(submit(Path(sys.argv[1]), sys.argv[2]), allow_nan=False))
