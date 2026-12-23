"""Review and apply tenant-local subject changes against the same identity revision."""

from __future__ import annotations

import time

from .identity import authorize_current
from .store import Store
from .telemetry import bounded

_ROLES = {"admin", "analyst", "requester", "approver"}
_FIELDS = {"subject", "roles", "active", "expected_revision"}


class StaleSubjectError(ValueError):
    """The subject changed after the administrator last read it."""


def _admin(db, identity):
    current = authorize_current(db, identity, "admin")
    if (
        identity.grant
        or identity.grant_revision
        or current.get("id") != identity.subject
        or current.get("active") is not True
    ):
        raise PermissionError("Current human administrator required")


def _subject(value):
    name = bounded(value)
    if not name or name != name.strip() or not name.isprintable():
        raise ValueError("Invalid subject identifier")
    return name


def _role_names(roles):
    # Legacy provisioning checked set(roles), so mappings and duplicates could
    # be stored. Only distinct role names ever contributed to authorization.
    if (
        not isinstance(roles, (list, dict))
        or not roles
        or not all(isinstance(role, str) and role in _ROLES for role in roles)
    ):
        raise ValueError("Invalid roles")
    return list(dict.fromkeys(roles))


def _state(row):
    if row is None:
        return {"revision": 0, "roles": [], "active": False}
    if type(row.get("active")) is not bool:
        raise ValueError("Invalid stored subject state")
    return {
        "revision": row["revision"],
        "roles": _role_names(row["roles"]),
        "active": row["active"],
    }


def list_subjects(control, identity):
    """Keep the existing latest-page order and limit, exposing only directory fields."""
    with control.store.connect() as db:
        _admin(db, identity)
        return [
            {"id": row["id"], **_state(row)} for row in Store.list(db, identity.tenant, "subject")
        ]


def inspect_subject(control, identity, subject):
    with control.store.connect() as db:
        _admin(db, identity)
        subject = _subject(subject)
        row = Store.get(db, identity.tenant, "subject", subject)
        return {"subject": subject, **_state(row)}


def _change(db, identity, payload, *, preview):
    _admin(db, identity)
    if (
        not isinstance(payload, dict)
        or not {"subject", "roles"} <= payload.keys() <= _FIELDS
        or ((preview or "expected_revision" in payload) and payload.keys() != _FIELDS)
    ):
        raise ValueError("Invalid subject change fields")
    subject = _subject(payload["subject"])
    roles = payload["roles"]
    if not isinstance(roles, list) or len(roles) > len(_ROLES) or _role_names(roles) != roles:
        raise ValueError("Invalid roles")
    active = payload.get("active", True)
    if type(active) is not bool:
        raise ValueError("active must be boolean")
    if subject == identity.subject and (not active or "admin" not in roles):
        raise PermissionError("Use another administrator to disable or demote this account")

    existing = Store.get(db, identity.tenant, "subject", subject)
    before = _state(existing)
    if "expected_revision" in payload:
        expected = payload["expected_revision"]
        if type(expected) is not int or expected < 0:
            raise ValueError("Invalid subject revision")
        if expected != before["revision"]:
            raise StaleSubjectError("Subject revision changed. Reload before editing.")

    added = sorted(set(roles) - set(before["roles"]))
    removed = sorted(set(before["roles"]) - set(roles))
    return existing, {
        "subject": subject,
        "revision": before["revision"],
        "roles": roles.copy(),
        "active": active,
        "before": before,
        "added": added,
        "removed": removed,
        "changed": bool(added or removed or active != before["active"]),
    }


def _impact(db, tenant, subject, revision, now):
    """Count unexpired bindings, without inferring evidence validity or actionability.

    Only the requester is bound on a pending request. A signed, unexecuted
    approval also depends on the reviewer. Closed receipts are independent.
    """
    row = db.execute(
        """
        WITH bindings AS (
            SELECT json_extract(payload,'$.status') AS status,
                kind='grant' AND json_type(payload,'$.active')='true'
                    AND json_extract(payload,'$.owner')=:subject
                    AND json_type(payload,'$.subject_revision')='integer'
                    AND json_extract(payload,'$.subject_revision')=:revision AS owned,
                kind='approval' AND json_extract(payload,'$.requester')=:subject
                    AND json_type(payload,'$.requester_revision')='integer'
                    AND json_extract(payload,'$.requester_revision')=:revision AS requested,
                kind='approval' AND json_extract(payload,'$.approver')=:subject
                    AND json_type(payload,'$.approver_revision')='integer'
                    AND json_extract(payload,'$.approver_revision')=:revision AS signed
            FROM records
            WHERE tenant=:tenant AND kind IN ('grant','approval') AND :revision>0
                AND json_type(payload,'$.expires') IN ('real','integer')
                AND json_extract(payload,'$.expires')>:now
        )
        SELECT count(*) FILTER (WHERE owned) AS bound_grants,
            count(*) FILTER (WHERE requested AND status='pending') AS pending_requests,
            count(*) FILTER (WHERE requested AND status='approved') AS approved_requests,
            count(*) FILTER (WHERE signed AND status='approved') AS signed_approvals
        FROM bindings
        """,
        {"tenant": tenant, "subject": subject, "revision": revision, "now": now},
    ).fetchone()
    return dict(row)


def preview_subject(control, identity, payload):
    with control.store.connect() as db:
        _, change = _change(db, identity, payload, preview=True)
        now = time.time()
        impact = _impact(db, identity.tenant, change["subject"], change["revision"], now)
        return {**change, "as_of": now, "impact": impact}


def apply_subject(control, identity, payload):
    """Serialize the admin check, revision comparison, update and audit in one write."""
    with control.store.connect(write=True) as db:
        existing, change = _change(db, identity, payload, preview=False)
        subject = change["subject"]
        result = {key: change[key] for key in ("subject", "roles", "active")}
        # Reordering roles must not invalidate existing grants or pending reviews.
        if not change["changed"]:
            return result
        row = {
            **(existing or {}),
            "id": subject,
            "roles": result["roles"],
            "active": result["active"],
        }
        Store.put(db, identity.tenant, "subject", subject, row)
        Store.audit(
            db,
            identity.tenant,
            identity.subject,
            "identity.provision",
            subject,
            {
                "previous_revision": change["revision"],
                "revision": change["revision"] + 1,
                "revision_checked": "expected_revision" in payload,
                "previous_active": change["before"]["active"],
                "active": change["active"],
                "added": change["added"],
                "removed": change["removed"],
            },
        )
        return result
