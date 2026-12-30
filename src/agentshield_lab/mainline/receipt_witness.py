"""Read an approved inbox independently of the connector that supplied a receipt.

Local host API. Provision the register from trusted configuration before taking
claims. The caller supplies a retained claim as data, never a path or a lookup.
"""

from __future__ import annotations

import json
import re
import sqlite3
import stat
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from .contracts import Principal, TaskContext, content_digest
from .pep import GrantStore
from .receipt_audit import (
    CommittedReceipt,
    ReceiptApproval,
    ReceiptRoute,
    _check_record,
    _inspection_grant,
    _text,
    receipt_resource,
)


def _file_id(path: Path) -> tuple[int, int]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected a regular inbox file")
    return info.st_dev, info.st_ino


@dataclass(frozen=True, slots=True, repr=False)
class LocalStore:
    """Host-owned store and administrative domain. Pin file identity at provisioning."""

    path: Path
    domain: str
    identity: tuple[int, int] = field(init=False)

    def __post_init__(self):
        if not _text(self.domain) or self.domain != self.domain.strip():
            raise ValueError("Expected an administrative domain")
        path = self.path.resolve(strict=True)
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "identity", _file_id(path))


@dataclass(frozen=True, slots=True, repr=False)
class InboxBinding:
    approval: ReceiptApproval
    reports: LocalStore
    recipient: LocalStore


@dataclass(frozen=True, slots=True)
class ReceiptReview:
    """Fixed dispositions only. Neither status permits a send or changes a ticket."""

    claim: str
    target: str


def _claim_status(claim, approval):
    if claim is None:
        return "missing"
    try:
        state = _check_record(claim, approval)
    except AttributeError:
        return "invalid"
    if (
        state == "unavailable"
        or not re.fullmatch("[1-9][0-9]{0,18}", claim.receipt_id)
        or int(claim.receipt_id) > 2**63 - 1
    ):
        return "invalid"
    return "consistent" if state == "verified" else "conflict"


def _read_only(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _read_inbox(store, approval):
    route = approval.route
    if _file_id(store.path) != store.identity:
        return "unavailable", None
    # Each inbox holds one tenant and one destination. Start at its own origin
    # so an empty inbox, missing metadata and a foreign store remain distinct.
    with closing(_read_only(store.path)) as db:
        rows = db.execute(
            """SELECT o.connector, o.tenant, i.operation, a.packet, i.body,
                      i.committed_epoch, n.number
               FROM origin AS o
               LEFT JOIN inbox AS i ON o.connector=? AND o.tenant=? AND i.operation=?
               LEFT JOIN approvals AS a ON a.operation=i.operation
               LEFT JOIN local_ids AS n ON n.receipt=i.receipt
               LIMIT 2""",
            (route.connector, route.tenant_id, route.operation),
        ).fetchall()
    if not rows:
        return "unavailable", None
    if len(rows) != 1:
        return "ambiguous", None
    connector, tenant, operation, packet, body, epoch, number = rows[0]
    if (connector, tenant) != (route.connector, route.tenant_id):
        return "conflict", None
    if operation is None:
        return "not_observed", None
    if type(number) is not int or number <= 0:
        return "unavailable", None
    issued = json.loads(packet)
    if (
        set(issued) != {"operation", "body", "reader", "epoch"}
        or _canonical(issued) != packet
        or issued["operation"] != operation
        or _canonical(issued["body"]) != body
    ):
        return "conflict", None
    origin = ReceiptRoute(connector, tenant, issued["body"]["destination"], operation)
    actual = ReceiptApproval(origin, issued["reader"], issued["epoch"], content_digest(body))
    result = _check_record(CommittedReceipt(actual, epoch, str(number)), approval)
    if result != "verified":
        return result, None
    return "committed", str(number)


@dataclass(frozen=True, slots=True, repr=False, init=False)
class RecipientRegister:
    """Bind exact host approvals once. No fallback to the connector or another store."""

    _index: Mapping[str, InboxBinding]

    def __init__(self, *bindings: InboxBinding):
        index = {}
        for binding in bindings:
            key = receipt_resource(binding.approval)
            if key in index:
                raise ValueError("Duplicate inbox binding")
            index[key] = binding
        object.__setattr__(self, "_index", MappingProxyType(index))

    def _target(self, approval):
        binding = self._index.get(receipt_resource(approval))
        if binding is None or binding.approval != approval:
            return "unbound", None
        reports, target = binding.reports, binding.recipient
        if reports.domain == target.domain or reports.identity == target.identity:
            return "shared_source", None
        return _read_inbox(target, approval)

    def review(
        self,
        *,
        principal: Principal,
        task: TaskContext,
        grants: GrantStore,
        grant_id: str,
        approval: ReceiptApproval,
        claim: CommittedReceipt | None,
    ) -> ReceiptReview:
        """Check retained evidence locally and independently observe the approved operation."""

        def current():
            return _inspection_grant(principal, task, grants, grant_id, approval)

        original = current()
        if original is None:
            return ReceiptReview("withheld", "denied")
        status = _claim_status(claim, approval)
        try:
            target, number = self._target(approval)
        except Exception:
            # A failed lookup never licenses a retry or exposes provider diagnostics.
            target, number = "unavailable", None
        if status == "consistent" and number is not None and claim.receipt_id != number:
            status = "number_mismatch"
        if current() != original:
            return ReceiptReview("withheld", "authorization_changed")
        return ReceiptReview(status, target)
