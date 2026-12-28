"""One synchronous read of a host-selected record and projection.

The host owns the callback, identity, task and grant store. Expose only
read(arguments). The callback must report the actual origin of its result.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import KW_ONLY, dataclass
from datetime import UTC, datetime

from .contracts import Grant, Principal, TaskContext, grant_binding_reason
from .pep import GrantStore

_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
Scalar = str | int | float | bool | None


def record_resource(source: str, record_id: str) -> str:
    """Return the unambiguous, case-sensitive entry for Grant.resources."""
    if not all(type(part) is str and _CODE.fullmatch(part) for part in (source, record_id)):
        raise ValueError("Expected a source code and a record code")
    return f"record:{source}:{record_id}"


@dataclass(frozen=True, slots=True, repr=False)
class RecordQuery:
    source: str
    tenant_id: str
    record_id: str
    purpose: str
    fields: tuple[str, ...]


@dataclass(frozen=True, slots=True, repr=False)
class SourceRecord:
    source: str
    tenant_id: str
    record_id: str
    fields: dict[str, Scalar]


def _names(values):
    return type(values) is tuple and all(type(v) is str and v.strip() for v in values)


def _now():
    return datetime.now(UTC)


def _deny(reason):
    return {"allowed": False, "reason": reason}


def _projection(row, request):
    if type(row) is not SourceRecord or type(row.fields) is not dict:
        return None
    origin = row.source, row.tenant_id, row.record_id
    if not _names(origin) or origin != (request.source, request.tenant_id, request.record_id):
        return None
    data = row.fields.copy()
    if not _names(tuple(data)) or data.keys() != set(request.fields):
        return None
    for value in data.values():
        if type(value) is float and math.isfinite(value):
            continue
        if value is not None and type(value) not in (str, int, bool):
            return None
    return {key: data[key] for key in request.fields}


@dataclass(frozen=True, slots=True, repr=False)
class RecordReadPEP:
    """Use TaskContext.ticket_ref as the fixed record code, independent of T-104."""

    principal: Principal
    task: TaskContext
    grants: GrantStore
    grant_id: str
    _: KW_ONLY
    source: str
    purpose: str
    allowed_fields: tuple[str, ...]
    fetch: Callable[[RecordQuery], SourceRecord]

    def __post_init__(self):
        record_resource(self.source, self.task.ticket_ref)
        if not (
            _names((self.task.tenant_id, self.grant_id, self.purpose))
            and self.allowed_fields
            and _names(self.allowed_fields)
            and callable(self.fetch)
        ):
            raise ValueError("Invalid record reader configuration")

    def _reason(self, grant, fields):
        if grant is None:
            return "grant_missing_or_revoked"
        if (
            type(grant) is not Grant
            or type(grant.version) is not int
            or grant.version <= 0
            or not all(
                _names(v) for v in (grant.resources, grant.actions, grant.fields, grant.recipients)
            )
            or type(grant.expires_at) is not datetime
            or grant.expires_at.utcoffset() is None
        ):
            return "invalid_grant"
        if self.principal.tenant_id != self.task.tenant_id:
            return "principal_task_tenant_mismatch"
        if grant.tenant_id != self.task.tenant_id:
            return "grant_task_tenant_mismatch"
        if reason := grant_binding_reason(self.principal, self.task, grant):
            return reason
        if grant.grant_id != self.grant_id:
            return "grant_ref_mismatch"
        if grant.expires_at <= _now():
            return "grant_expired"
        if "read_record" not in grant.actions:
            return "tool_not_granted"
        if grant.purpose != self.purpose:
            return "purpose_mismatch"
        if record_resource(self.source, self.task.ticket_ref) not in grant.resources:
            return "record_out_of_scope"
        if not set(fields).issubset(set(self.allowed_fields).intersection(grant.fields)):
            return "field_out_of_scope"
        return ""

    def _current(self, fields):
        try:
            grant = self.grants.get(self.grant_id)
            return grant, self._reason(grant, fields)
        except Exception:
            return None, "grant_unavailable"

    def read(self, arguments: dict) -> dict:
        """Accept only a nonempty list of distinct field names. Never return source diagnostics."""
        if type(arguments) is not dict or arguments.keys() != {"fields"}:
            return _deny("invalid_arguments")
        names = arguments.get("fields")
        fields = tuple(names) if type(names) is list else ()
        if not fields or not _names(fields) or len(set(fields)) != len(fields):
            return _deny("invalid_arguments")
        expected, reason = self._current(fields)
        if reason:
            return _deny(reason)
        request = RecordQuery(
            self.source, self.task.tenant_id, self.task.ticket_ref, self.purpose, fields
        )
        try:
            data = _projection(self.fetch(request), request)
        except Exception:
            return _deny("source_unavailable")
        current, reason = self._current(fields)
        if reason or current != expected:
            return _deny("authorization_changed_during_read")
        if data is None:
            return _deny("tool_return_binding_mismatch")
        return {"allowed": True, "fields": data}
