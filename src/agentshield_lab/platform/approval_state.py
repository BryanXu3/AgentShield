"""Read-only, tenant-scoped assessment of an approval inside the caller's transaction."""

from __future__ import annotations

import time
from graphlib import CycleError, TopologicalSorter

from .delegation import fields_for, report_allowed
from .store import Store, canonical, digest

REASONS = {
    "current": "身份、授权与原申请依据一致。",
    "recorded": "已核对本机回执，只能查询原结果。",
    "rejected": "独立审批人已拒绝该申请。",
    "unavailable": "当前身份无法查看这一申请。",
    "invalid_record": "申请记录不完整，请重新核实。",
    "expired": "审批期限已过，请重新申请。",
    "requester_changed": "申请人已停用或身份版本已变化，请重新确认授权。",
    "approver_changed": "审批人已停用或身份版本已变化，请重新发起审批。",
    "invalid_roles": "需要独立的审批人。",
    "grant_missing": "原授权已不存在，请重新申请。",
    "grant_changed": "原授权已换版，请按新范围重新取证和申请。",
    "grant_revoked": "原授权已撤销，不能继续使用。",
    "grant_expired": "原授权已过期，请重新申请。",
    "owner_changed": "授权主体或身份版本已变化，请重新核对。",
    "destination_changed": "当前用途、操作或接收方不允许这次投递。",
    "object_changed": "报告或父对象失效、归属不符或依赖不完整，请重新取证。",
    "content_changed": "内容与登记摘要不符，请重新取证。",
    "source_changed": "来源已失效或与申请时的版本不符，请重新取证。",
    "case_changed": "关联事件、主体或证据已变化，请重新核对事件。",
    "unbound_evidence": "旧申请没有绑定来源摘要，请重新提交。",
    "binding_changed": "申请与原绑定不符，请重新提交。",
    "receipt_changed": "原回执或本机投递记录无法核对，请人工复核，勿重复执行。",
}

_REPORT = "export_report"
_STATES = {"pending", "approved", "executed", "rejected", "invalidated"}


class _Blocked(PermissionError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(REASONS[reason])


def _require(ok, reason):
    if not ok:
        raise _Blocked(reason)


def _record(db, tenant, kind, key, reason):
    _require(isinstance(key, str) and key, reason)
    row = Store.get(db, tenant, kind, key)
    _require(row is not None and row.get("id") == key, reason)
    return row


def _grant(db, tenant, action):
    grant = _record(db, tenant, "grant", action["grant_id"], "grant_missing")
    _require(grant["active"], "grant_revoked")
    _require(grant["revision"] == action["grant_revision"], "grant_changed")
    _require(grant["expires"] > time.time(), "grant_expired")
    return grant


def _case(control, db, tenant, action, grant):
    report = action["action"] == _REPORT
    # An analyst may request containment of someone else's grant. A report may
    # instead be based on a delegated investigation of someone else's activity.
    scoped = report and grant.get("case_id")
    key = action.get("incident_id") or scoped
    if report and not key:
        _require(not action.get("incident_evidence"), "case_changed")
        return None
    case = _record(db, tenant, "incident", key, "case_changed")
    actor = case["actor"]
    _require(isinstance(actor, str) and actor, "case_changed")
    if scoped:
        scope = "" if actor.startswith("unattributed:") else actor
        _require(
            key == scoped
            and grant["actor_scope"] == scope
            and grant["event_refs"] == case["evidence"],
            "case_changed",
        )
    else:
        _require(actor == grant["owner"], "case_changed")
    if not report or action.get("incident_evidence"):
        _require(action["incident_evidence"] == case["evidence"], "case_changed")
    try:
        control.require_case_evidence(db, tenant, case["evidence"])
    except PermissionError:
        raise _Blocked("source_changed") from None
    return case


def _source(resource, obj, grant):
    kind = resource["type"]
    refs = obj["source_refs"]
    _require(
        resource.get("active", True)
        and resource["id"] in grant["resources"]
        and grant["purpose"] in resource["purposes"]
        and resource["classification"] == obj["classification"],
        "source_changed",
    )
    fields = fields_for(grant, resource["id"]).intersection(resource["fields"])
    rows = [obj["content"]] if kind == "customer" else obj["content"]
    _require(
        isinstance(rows, list)
        and all(isinstance(row, dict) and row and row.keys() <= fields for row in rows),
        "source_changed",
    )
    if kind == "logs":
        valid = len(refs) == len(rows) and all(s.startswith("event:") for s in refs)
        if grant.get("event_scope") == "evidence":
            permitted = {
                "event:" + canonical([e["source"], e["event_id"], e["source_version"]])
                for e in grant["event_refs"]
            }
            valid = valid and set(refs) <= permitted
    elif kind == "knowledge":
        valid = bool(refs) and all(
            s == resource["id"] or s.startswith(resource["id"] + "/") for s in refs
        )
    else:
        valid = kind in {"customer", "aggregate"} and refs == [resource["id"]]
    _require(valid, "source_changed")


def _lineage(control, db, tenant, grant, roots):
    """Visit each distinct object once, including grandparents shared by several outputs."""
    _require(isinstance(roots, list) and 1 <= len(roots) <= 30, "object_changed")
    todo = list(roots)
    nodes, resources = {}, {}
    while todo:
        key = todo.pop()
        if key in nodes:
            continue
        obj = _record(db, tenant, "object", key, "object_changed")
        _require(
            obj["valid"] is True
            and obj["owner"] == grant["owner"]
            and obj["grant"] == grant["id"]
            and obj["grant_revision"] == grant["revision"]
            and obj["purpose"] == grant["purpose"]
            and isinstance(obj["parents"], list)
            and isinstance(obj["source_refs"], list)
            and all(isinstance(ref, str) for ref in obj["source_refs"]),
            "object_changed",
        )
        _require(digest(obj["content"]) == obj["content_hash"], "content_changed")
        nodes[key] = obj
        resource = obj["resource"]
        if resource == "derived":
            _require(1 <= len(obj["parents"]) <= 30, "object_changed")
            todo.extend(obj["parents"])
        else:
            _require(not obj["parents"], "object_changed")
            if resource not in resources:
                resources[resource] = _record(db, tenant, "resource", resource, "source_changed")
            _source(resources[resource], obj, grant)
            try:
                control.require_event_sources(db, tenant, obj["source_refs"])
            except PermissionError:
                raise _Blocked("source_changed") from None

    try:
        for key in TopologicalSorter({k: v["parents"] for k, v in nodes.items()}).static_order():
            obj = nodes[key]
            if obj["parents"]:
                inherited = {s for p in obj["parents"] for s in nodes[p]["source_refs"]}
                _require(obj["source_refs"] == sorted(inherited), "source_changed")
    except CycleError:
        raise _Blocked("object_changed") from None
    return nodes, resources


def _collect(control, db, tenant, action, grant):
    _require(action["action"] in {_REPORT, "delete_data", "revoke_grant"}, "invalid_record")
    case = _case(control, db, tenant, action, grant)
    roots = action["objects"]
    nodes, resources = {}, {}
    if action["action"] == _REPORT:
        _require(action["requester"] == grant["owner"], "owner_changed")
        owner = _record(db, tenant, "subject", grant["owner"], "owner_changed")
        _require(
            owner["active"] and owner["revision"] == grant["subject_revision"], "owner_changed"
        )
        _require(
            grant["purpose"] in {"support", "investigation", "analytics"}
            and report_allowed(grant, action["recipient"]),
            "destination_changed",
        )
        nodes, resources = _lineage(control, db, tenant, grant, roots)
    else:
        _require(roots == [] and action["recipient"] == "control-plane", "invalid_record")
    selected = [nodes[key] for key in roots]
    _require(digest([o["content"] for o in selected]) == action["content_hash"], "content_changed")
    proof = digest(
        {
            "tenant": tenant,
            "grant": digest(grant),
            "case": digest(case) if case else None,
            "objects": {k: digest(v) for k, v in nodes.items()},
            "resources": {k: digest(v) for k, v in resources.items()},
            "selected": roots,
        }
    )
    return proof, selected, resources, case


def evidence_hash(control, db, tenant, action) -> str:
    """Freeze dependencies before computing the request binding. No human-review fields."""
    try:
        return _collect(control, db, tenant, action, _grant(db, tenant, action))[0]
    except (KeyError, TypeError, ValueError):
        raise _Blocked("invalid_record") from None


def _summary(control, action, selected, resources, case, visible):
    items = []
    for index, obj in enumerate(selected):
        raw = obj["resource"]
        kind = "derived" if raw == "derived" else resources[raw]["type"]
        preview, clipped = "", index >= 3
        if visible and not clipped:
            # Limit scans on repeated snapshots, but sanitize whole values before clipping text.
            value = obj["content"]
            if isinstance(value, list) and len(value) > 8:
                value, clipped = value[:8], True
            safe = control.guard.sanitize(value)
            preview = safe if isinstance(safe, str) else canonical(safe)
        items.append(
            {
                "id": obj["id"] if visible else "",
                "kind": kind,
                "classification": obj["classification"],
                "parents": obj["parents"] if visible else [],
                "parent_count": len(obj["parents"]),
                "sources": obj["source_refs"][:8] if visible else [],
                "source_count": len(obj["source_refs"]),
                "content_hash": obj["content_hash"] if visible else "",
                "preview": preview[:240],
                "truncated": visible and (clipped or len(preview) > 240),
            }
        )
    sources = {s for obj in selected for s in obj["source_refs"]}
    return {
        "verified": True,
        "visibility": "preview" if visible and items else "summary",
        "count": len(items),
        "source_count": len(sources) if selected else len(case["evidence"]),
        "content_hash": action["content_hash"],
        "items": items,
    }


def _original_binding(row):
    # Only the decision, its signatory and Store revision change after submission.
    mutable = {"revision", "binding", "approver", "approver_revision"}
    original = {k: v for k, v in row.items() if k not in mutable}
    return digest({**original, "status": "pending"})


def _receipt(db, tenant, action):
    key = action["id"]
    receipt = _record(db, tenant, "receipt", key, "receipt_changed")
    _require(
        receipt["binding"] == action["binding"] == _original_binding(action)
        and receipt["action"] == action["action"]
        and receipt["state"] == "delivered",
        "receipt_changed",
    )
    if action["action"] == _REPORT:
        delivery = _record(db, tenant, "delivery", key, "receipt_changed")
        _require(
            delivery["state"] == "delivered"
            and delivery["recipient"] == action["recipient"]
            and digest(delivery["content"]) == delivery["content_hash"] == action["content_hash"],
            "receipt_changed",
        )
    return {"verified": True, "state": "delivered"}


def _result():
    return {
        "status": "unknown",
        "state": "blocked",
        "can_review": False,
        "can_execute": False,
        "can_reject": False,
        "can_query": False,
        "evidence": {
            "verified": False,
            "visibility": "none",
            "count": 0,
            "source_count": 0,
            "content_hash": "",
            "items": [],
        },
        "receipt": {"verified": False, "state": ""},
    }


def _assess(control, db, identity, action, result):
    who, tenant = identity.subject, identity.tenant
    subject = _record(db, tenant, "subject", who, "unavailable")
    roles = set(identity.roles).intersection(subject["roles"])
    _require(not identity.agent and subject["active"] and roles, "unavailable")
    row = _record(db, tenant, "approval", action["id"], "unavailable")
    own = who == row["requester"]
    _require(
        row["binding"] == action["binding"]
        and (roles & {"analyst", "admin", "approver"} or (own and "requester" in roles)),
        "unavailable",
    )
    status = row["status"]
    _require(status in _STATES, "invalid_record")
    result["status"] = status
    requester = own and bool(roles & {"requester", "analyst"})
    if status == "rejected":
        result["state"] = "closed"
        return "rejected"
    if status == "executed":
        result["state"] = "closed"
        result["receipt"] = _receipt(db, tenant, row)
        result["can_query"] = requester
        return "recorded"
    _require(status != "invalidated", "source_changed")
    _require(row["expires"] > time.time(), "expired")
    grant = _grant(db, tenant, row)
    independent = not own and "approver" in roles
    # An independent reviewer may still reject a pending request with stale evidence.
    result["can_reject"] = status == "pending" and independent
    participant = control._approval_authority(db, tenant, row)
    _require(participant == "current", participant)
    _require(row.get("evidence_hash"), "unbound_evidence")
    _require(_original_binding(row) == row["binding"], "binding_changed")
    proof, selected, resources, case = _collect(control, db, tenant, row, grant)
    _require(proof == row["evidence_hash"], "source_changed")
    visible = requester or "analyst" in roles
    result["evidence"] = _summary(control, row, selected, resources, case, visible)
    result["state"] = "review" if status == "pending" else "execute"
    result["can_review"] = status == "pending" and independent
    result["can_execute"] = status == "approved" and requester
    return "current"


def approval_state(control, db, identity, action) -> dict:
    """Evaluate one stored action without refreshing evidence, mutating state or issuing grants."""
    result = _result()
    try:
        reason = _assess(control, db, identity, action, result)
    except _Blocked as exc:
        reason = exc.reason
    except (KeyError, TypeError, ValueError):
        reason = "invalid_record"
    return {**result, "reason": reason, "message": REASONS[reason]}
