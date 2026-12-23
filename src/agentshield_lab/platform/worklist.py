"""Read-only console navigation over a caller's existing snapshot."""

from __future__ import annotations

import re
from sys import float_info

_KINDS = ("review", "execute", "investigate", "waiting", "blocked", "receipt")
_LIMIT = 6
_OVERSIGHT = {"admin", "analyst", "approver"}
_APPLICANTS = {"requester", "analyst"}
_ROLES = _OVERSIGHT | _APPLICANTS
_SEVERITY = ("critical", "high", "medium", "low")
_APPROVAL = re.compile(r"approval-[a-zA-Z0-9_-]{20}")
_GRANT = re.compile(r"grant-[a-zA-Z0-9_-]{20}")
_INCIDENT = re.compile(r"[0-9a-f]{32}")


def _record(value):
    return value if isinstance(value, dict) else {}


def _name(value):
    return isinstance(value, str) and bool(value.strip())


def _timestamp(value):
    return type(value) in (int, float) and 0 <= value <= float_info.max


def _unique(rows, pattern=None):
    """Discard both copies of an ambiguous ID, even if just one looks actionable."""
    found = {}
    if isinstance(rows, list):
        for row in rows:
            key = _record(row).get("id")
            if _name(key) and (pattern is None or pattern.fullmatch(key)):
                found[key] = row if key not in found else None
    return {key: row for key, row in found.items() if row is not None}


def _viewer(identity):
    identity = _record(identity)
    subject, roles = identity.get("subject"), identity.get("roles")
    if (
        not _name(subject)
        or not _name(identity.get("tenant"))
        or identity.get("agent")
        or not isinstance(roles, (list, tuple))
        or not roles
        or not all(_name(r) and r in _ROLES for r in roles)
    ):
        raise ValueError("Invalid console identity")
    return subject, set(roles)


def _current(row, check, grant, now):
    """Recheck the visible binding and both deadlines at the projection's own clock."""
    pending = row["status"] == "pending"
    revision = row.get("grant_revision")
    return (
        check.get("state") == ("review" if pending else "execute")
        and check.get("reason") == "current"
        and row.get("participant_status") == "current"
        and _record(check.get("evidence")).get("verified") is True
        and _timestamp(row.get("expires"))
        and row["expires"] > now
        and grant is not None
        and type(revision) is int
        and revision > 0
        and type(grant.get("revision")) is int
        and grant["revision"] == revision
        and row.get("action") in ("export_report", "delete_data", "revoke_grant")
        and (row["action"] != "export_report" or row["requester"] == grant["owner"])
        and (pending or (_name(row.get("approver")) and row["approver"] != row["requester"]))
    )


def _recorded(check):
    receipt = _record(check.get("receipt"))
    return (
        check.get("state") == "closed"
        and check.get("reason") == "recorded"
        and check.get("can_query") is True
        and receipt.get("verified") is True
        and receipt.get("state") == "delivered"
    )


def _approvals(rows, subject, roles, grants, now, queues):
    pending = 0
    for key, row in _unique(rows, _APPROVAL).items():
        requester = row.get("requester")
        own = requester == subject
        if not _name(requester) or (not own and not roles & _OVERSIGHT):
            continue
        status, check = row.get("status"), _record(row.get("review_state"))
        if check.get("status") != status:
            continue
        applicant = own and bool(roles & _APPLICANTS)
        if status == "executed":
            if applicant and _recorded(check):
                queues["receipt"].append((0, key))
            continue
        if status not in ("pending", "approved", "invalidated"):
            continue
        grant_id = row.get("grant_id")
        grant = grants.get(grant_id) if _name(grant_id) else None
        if status == "invalidated" or not _current(row, check, grant, now):
            queues["blocked"].append((0, key))
            continue
        due = min(row["expires"], grant["expires"])
        if status == "pending":
            pending += 1
            if own:
                queues["waiting"].append((due, key))
            elif "approver" in roles and check.get("can_review") is True:
                queues["review"].append((due, key))
        elif applicant and check.get("can_execute") is True:
            queues["execute"].append((due, key))
    return pending


def _items(queues):
    # Reserve a slot for every nonempty group before filling by priority.
    spare = _LIMIT - sum(bool(rows) for rows in queues.values())
    items, remainder = [], []
    for kind, rows in queues.items():
        if rows:
            size = min(len(rows), 1 + spare)
            spare -= size - 1
            links = [{"kind": kind, "id": key} for _, key in sorted(rows)]
            items.extend(links[:size])
            remainder.extend(links[size:])
    return items, remainder


def build_worklist(snapshot: dict, *, now: float) -> dict:
    """Project the role- and tenant-filtered snapshot (latest 100 rows per kind at most).

    Missing grants block unfinished requests. Verified historical receipts are
    independent of today's grants. These links confer no authority to act.
    """
    if not _timestamp(now):
        raise ValueError("Invalid worklist time")
    subject, roles = _viewer(_record(snapshot).get("identity"))
    queues = {kind: [] for kind in _KINDS}
    grants = {
        key: row
        for key, row in _unique(snapshot.get("grants"), _GRANT).items()
        if _name(row.get("owner"))
        and (roles & _OVERSIGHT or row["owner"] == subject)
        and row.get("active") is True
        and row.get("availability") == "available"
        and _timestamp(row.get("expires"))
        and row["expires"] > now
    }
    incidents = 0
    if roles & _OVERSIGHT:
        for key, row in _unique(snapshot.get("incidents"), _INCIDENT).items():
            if row.get("status") != "open" or row.get("evidence_current") is not True:
                continue
            incidents += 1
            if "analyst" in roles:
                level = row.get("severity")
                if level in _SEVERITY and _timestamp(row.get("time")):
                    rank = (_SEVERITY.index(level), -row["time"])
                    queues["investigate"].append((rank, key))

    pending = _approvals(snapshot.get("approvals"), subject, roles, grants, now, queues)
    items, remainder = _items(queues)
    result = {
        "schema": "console-work/1",
        "as_of": now,
        "counts": {
            "sources": len(_unique(snapshot.get("sources"))),
            "incidents": incidents,
            "grants": len(grants),
            "pending": pending,
        },
        "buckets": {kind: len(rows) for kind, rows in queues.items()},
        "items": items,
    }
    if remainder:
        result["remainder"] = remainder
    return result
