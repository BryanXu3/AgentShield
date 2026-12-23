"""Compare one recorded egress explanation with the current event-time match."""

from __future__ import annotations

import math

from .correlation import iter_matches
from .identity import authorize_current
from .store import Store, canonical
from .telemetry import MAX_EVENTS, Telemetry

_RULE = "login_bulk_external_egress"
_MAX_INCIDENTS = 100_000
_EVENTS = """
    SELECT source, id AS event_id, time, actor, category,
        json_extract(payload,'$.anomalous') AS anomalous,
        json_extract(payload,'$.external') AS external,
        json_extract(payload,'$.rows') AS rows, json_extract(payload,'$.bytes') AS bytes
    FROM events WHERE tenant=? AND actor=?
"""


def _recorded_event(control, db, tenant, actor, ref, *categories):
    try:
        control.require_case_evidence(db, tenant, [ref])
    except PermissionError:
        return None
    row = db.execute(
        _EVENTS + " AND source=? AND id=?", (tenant, actor, ref["source"], ref["event_id"])
    ).fetchone()
    return dict(row) if row and row["category"] in categories else None


def _current_match(db, tenant, outbound, policy):
    # Widen the lower bound like ingestion does for fractional timestamps.
    # Only the verified outbound can close a chain in this candidate set.
    end = outbound["time"]
    start = end - math.nextafter(policy["window_seconds"], math.inf)
    rows = db.execute(
        _EVENTS + " AND time BETWEEN ? AND ? AND category IN ('login','read','export') LIMIT ?",
        (tenant, outbound["actor"], start, end, MAX_EVENTS),
    )
    events = [outbound, *(dict(row) for row in rows)]
    if len(events) > MAX_EVENTS:
        raise ValueError("Event limit exceeded; egress review would be incomplete")
    return next((chain for rule, chain, _ in iter_matches(events, policy) if rule == _RULE), None)


def _history(db, tenant, actor, outbound_ref, current_refs, revision):
    # The tenant/kind index bounds this check even when no other case shares the egress.
    over_limit = db.execute(
        "SELECT 1 FROM records WHERE tenant=? AND kind='incident' LIMIT 1 OFFSET ?",
        (tenant, _MAX_INCIDENTS),
    ).fetchone()
    if over_limit:
        raise ValueError("Incident limit exceeded; egress review would be incomplete")

    # Store.put serializes references canonically, including each sealed source version.
    row = db.execute(
        """
        SELECT count(*) AS history_count,
            count(DISTINCT json_extract(payload,'$.policy_revision')) AS policy_count,
            count(*) FILTER (WHERE json_extract(payload,'$.policy_revision')=:revision
                AND json_extract(payload,'$.evidence')=:current) AS current_cases
        FROM records WHERE tenant=:tenant AND kind='incident'
            AND json_extract(payload,'$.rule')=:rule AND json_extract(payload,'$.actor')=:actor
            AND json_array_length(payload,'$.evidence')=3
            AND json_type(payload,'$.evidence[2]')='object'
            AND json_extract(payload,'$.evidence[2]')=:outbound
            AND json_type(payload,'$.policy_revision')='integer'
        """,
        {
            "tenant": tenant,
            "rule": _RULE,
            "actor": actor,
            "outbound": canonical(outbound_ref),
            "current": canonical(current_refs) if current_refs else None,
            "revision": revision,
        },
    ).fetchone()
    return {
        "history_count": row["history_count"],
        "policy_count": row["policy_count"],
        "current_case_exists": bool(row["current_cases"]),
    }


def _measurements(chain):
    login, read, outbound = chain
    if type(read["rows"]) is not int or type(outbound["bytes"]) is not int:
        raise ValueError("Invalid egress measurements")
    return {
        "rows": read["rows"],
        "bytes": outbound["bytes"],
        "elapsed_seconds": outbound["time"] - login["time"],
        "read_to_egress_seconds": outbound["time"] - read["time"],
    }


def _compare(refs, current_refs, revision, current_revision):
    if not current_refs:
        return "no_match", []
    if current_refs[2] != refs[2]:
        raise ValueError("Egress reference mismatch")
    changed = [step for i, step in enumerate(("login", "read")) if refs[i] != current_refs[i]]
    if changed:
        return "relinked", changed
    return ("same" if revision == current_revision else "policy_changed"), []


def review_egress(control, identity, incident_id) -> dict:
    """Keep evidence availability separate from whether the same three events still win."""
    tenant = identity.tenant
    with control.store.connect() as db:
        viewer = authorize_current(db, identity, "analyst")
        if (
            identity.grant
            or identity.grant_revision
            or viewer.get("id") != identity.subject
            or viewer.get("active") is not True
        ):
            raise PermissionError("Current human analyst required")
        case = Store.get(db, tenant, "incident", incident_id)
        if not case or case.get("id") != incident_id or case.get("rule") != _RULE:
            raise KeyError("Egress incident not found")
        refs, actor, revision = case.get("evidence"), case.get("actor"), case.get("policy_revision")
        if (
            not isinstance(refs, list)
            or len(refs) != 3
            or not isinstance(actor, str)
            or not actor
            or type(revision) is not int
            or revision < 0
        ):
            raise ValueError("Invalid egress incident")

        policy = Telemetry.settings(db, tenant)
        result = {
            "schema": "egress-review/1",
            "incident_id": incident_id,
            "policy_revision": revision,
            "current_policy_revision": policy["revision"],
            "evidence_current": False,
            "match_status": "egress_unavailable",
            "history_count": 0,
            "policy_count": 0,
            "current_case_exists": False,
            "changed_steps": [],
            "recorded": None,
            "current": None,
        }
        anchor = refs[2]
        if not isinstance(anchor, dict) or not all(
            isinstance(anchor.get(key), str) for key in ("source", "event_id", "source_version")
        ):
            return result
        outbound = _recorded_event(control, db, tenant, actor, anchor, "egress")
        current_refs = None
        if outbound:
            login = _recorded_event(control, db, tenant, actor, refs[0], "login")
            read = _recorded_event(control, db, tenant, actor, refs[1], "read", "export")
            if login and read:
                result["recorded"] = _measurements([login, read, outbound])
                result["evidence_current"] = True
            current = _current_match(db, tenant, outbound, policy)
            if current:
                current_refs = Telemetry.evidence_refs(db, tenant, current)
                result["current"] = _measurements(current)
            result["match_status"], result["changed_steps"] = _compare(
                refs, current_refs, revision, policy["revision"]
            )
        result.update(_history(db, tenant, actor, anchor, current_refs, policy["revision"]))
        return result
