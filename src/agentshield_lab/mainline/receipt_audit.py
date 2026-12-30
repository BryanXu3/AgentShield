"""Host-only, read-only verification of a scoped delivery claim.

The host retains the original approval and selects a trusted lookup. The lookup
returns up to two committed records with their actual origin, never an origin
copied from the request. Only the fixed verdict may leave this boundary.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import astuple, dataclass
from datetime import UTC, datetime

from .contracts import Grant, Principal, TaskContext, content_digest, grant_binding_reason
from .pep import GrantStore


@dataclass(frozen=True, slots=True, repr=False)
class ReceiptRoute:
    connector: str
    tenant_id: str
    destination: str
    operation: str


@dataclass(frozen=True, slots=True, repr=False)
class ReceiptApproval:
    route: ReceiptRoute
    sender: str
    epoch: int
    body_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class CommittedReceipt:
    approval: ReceiptApproval
    committed_epoch: int
    receipt_id: str


def _text(value):
    return type(value) is str and bool(value.strip())


def _valid(approval):
    if type(approval) is not ReceiptApproval or type(approval.route) is not ReceiptRoute:
        return False
    route = approval.route
    return (
        all(
            _text(v) for v in (route.connector, route.tenant_id, route.destination, route.operation)
        )
        and _text(approval.sender)
        and type(approval.epoch) is int
        and approval.epoch > 0
        and _text(approval.body_digest)
        and re.fullmatch("[0-9a-f]{64}", approval.body_digest) is not None
    )


def receipt_resource(approval: ReceiptApproval) -> str:
    """Grant resource for one exact original approval. Never use a local ID alone."""
    if not _valid(approval):
        raise ValueError("Invalid receipt approval")
    return "receipt:v1:" + content_digest(json.dumps(astuple(approval), separators=(",", ":")))


def _check(rows, approval, receipt_id):
    if type(rows) is not tuple:
        return "unavailable"
    if not rows:
        return "not_observed"
    if len(rows) != 1:
        return "ambiguous"
    row = rows[0]
    result = _check_record(row, approval)
    if result == "verified" and row.receipt_id != receipt_id:
        return "conflict"
    return result


def _check_record(row, approval):
    """Check the retained approval and commit epoch independently of local numbering."""
    if (
        type(row) is not CommittedReceipt
        or not _valid(row.approval)
        or type(row.committed_epoch) is not int
        or row.committed_epoch <= 0
        or not _text(row.receipt_id)
    ):
        return "unavailable"
    if row.approval != approval or row.committed_epoch != approval.epoch:
        return "conflict"
    return "verified"


def _inspection_grant(
    principal: Principal,
    task: TaskContext,
    grants: GrantStore,
    grant_id: str,
    approval: ReceiptApproval,
) -> Grant | None:
    """Take one current snapshot of the exact reviewer's inspection grant."""
    if not _valid(approval) or not _text(grant_id):
        return None
    try:
        grant = grants.get(grant_id)
        if (
            type(grant) is Grant
            and grant.grant_id == grant_id
            and type(grant.version) is int
            and grant.version > 0
            and principal.tenant_id == task.tenant_id == grant.tenant_id == approval.route.tenant_id
            and not grant_binding_reason(principal, task, grant)
            and type(grant.expires_at) is datetime
            and grant.expires_at > datetime.now(UTC)
            and grant.purpose == "delivery_audit"
            and all(
                type(group) is tuple and all(map(_text, group))
                for group in (grant.actions, grant.resources, grant.fields)
            )
            and "inspect_receipt" in grant.actions
            and "receipt_status" in grant.fields
            and receipt_resource(approval) in grant.resources
        ):
            return grant
    except Exception:
        # Never disclose provider errors or recover by relying on the sending grant.
        return None
    return None


def audit_receipt(
    *,
    principal: Principal,
    task: TaskContext,
    grants: GrantStore,
    grant_id: str,
    approval: ReceiptApproval,
    receipt_id: str,
    lookup: Callable[[ReceiptRoute], tuple[CommittedReceipt, ...]],
) -> str:
    """Verify one retained receipt claim under separate, current inspection authority.

    The adapter gets the route only, never the expected evidence or receipt.
    Absence cannot prove non-delivery. No verdict authorizes a send or retry.
    """
    if not _text(receipt_id):
        return "denied"

    def current():
        return _inspection_grant(principal, task, grants, grant_id, approval)

    original = current()
    if original is None:
        return "denied"
    try:
        result = _check(lookup(approval.route), approval, receipt_id)
    except Exception:
        result = "unavailable"
    if current() != original:
        return "authorization_changed"
    return result
