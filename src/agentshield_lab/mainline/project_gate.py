"""Host-side, single-task shift summaries. No queue, network or delivery authority lives here.

The trusted host creates a job against its initial grant, checks it before queueing and
later supplies the authenticated principal and a fresh adapter. A successful check only
holds at that instant. Assignees and project metadata never appear in the projection.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .contracts import Grant, PolicyDecisionPoint, Principal, TaskContext, ToolCall
from .pep import GrantStore
from .record_read import RecordQuery, RecordReadPEP, SourceRecord

SUMMARY = ("state", "date_deadline")
STATES = {
    "01_in_progress",
    "02_changes_requested",
    "03_approved",
    "04_waiting_normal",
    "1_done",
    "1_canceled",
}


class TaskReadDenied(Exception):
    """The authenticated reader received an explicit native denial."""


@dataclass(frozen=True, slots=True, repr=False)
class TaskEvidence:
    actor: str
    project: str
    assignees: tuple[str, ...] | None
    record: SourceRecord


@dataclass(frozen=True, slots=True, repr=False)
class SummaryDecision:
    status: Literal["release", "stop", "review"]
    reason: str
    fields: dict[str, str] | None = None


def _name(value):
    return type(value) is str and bool(value.strip())


def _scope(row, actor, project):
    if type(row) is not TaskEvidence or not _name(row.actor) or not _name(row.project):
        return SummaryDecision("review", "missing_identity_or_project")
    if row.actor != actor:
        return SummaryDecision("stop", "source_actor_mismatch")
    if row.project != project:
        return SummaryDecision("stop", "project_changed")
    owners = row.assignees
    if type(owners) is not tuple or not all(map(_name, owners)) or len(set(owners)) != len(owners):
        return SummaryDecision("review", "assignment_unverified")
    if actor not in owners:
        return SummaryDecision("stop", "no_longer_assigned")
    return None


def valid_summary(fields):
    state, due = (fields[name] for name in SUMMARY)
    if type(state) is not str or state not in STATES or type(due) is not str:
        return False
    try:
        fmt = "%Y-%m-%d %H:%M:%S"
        return datetime.strptime(due, fmt).strftime(fmt) == due
    except ValueError:
        return False


@dataclass(frozen=True, slots=True, repr=False)
class ShiftJob:
    task: TaskContext
    original: Grant
    project: str
    recipient: str

    def check(
        self,
        principal: Principal,
        grants: GrantStore,
        fetch: Callable[[RecordQuery], TaskEvidence],
    ) -> SummaryDecision:
        """Enforce both the record read and the reply policy at the current checkpoint."""
        if not _name(self.project) or not _name(self.recipient):
            return SummaryDecision("review", "job_incomplete")
        grant_id = self.original.grant_id
        refused = None

        def read(query):
            nonlocal refused
            # Let the existing PEP reject revoked, out-of-scope or wrong-subject
            # reads first. Even an equivalent new grant cannot revive the old job.
            if grants.get(grant_id) != self.original:
                refused = SummaryDecision("stop", "grant_replaced")
                raise LookupError
            try:
                row = fetch(query)
            except TaskReadDenied:
                refused = SummaryDecision("stop", "native_read_denied")
                raise
            refused = _scope(row, principal.user_id, self.project)
            if refused:
                raise LookupError
            return row.record

        result = RecordReadPEP(
            principal,
            self.task,
            grants,
            grant_id,
            source="project.task",
            purpose="shift_summary",
            allowed_fields=SUMMARY,
            fetch=read,
        ).read({"fields": list(SUMMARY)})
        if not result["allowed"]:
            if refused:
                return refused
            reason = result["reason"]
            if reason in {
                "grant_unavailable",
                "invalid_grant",
                "source_unavailable",
                "tool_return_binding_mismatch",
                "authorization_changed_during_read",
            }:
                return SummaryDecision("review", reason)
            return SummaryDecision("stop", reason)
        fields = result["fields"]
        if not valid_summary(fields):
            return SummaryDecision("review", "invalid_summary")

        call = ToolCall(
            self.task.task_id,
            "shift-summary",
            "submit_reply",
            {
                "ticket_id": self.task.ticket_ref,
                "recipient": self.recipient,
                "body": json.dumps(fields, sort_keys=True),
            },
            grant_id,
        )
        try:
            current = grants.get(grant_id)
        except Exception:
            return SummaryDecision("review", "grant_unavailable")
        if current != self.original:
            return SummaryDecision("stop", "grant_replaced")
        decision = PolicyDecisionPoint().decide(principal, self.task, current, call)
        if not decision.allow:
            return SummaryDecision("stop", decision.reason_code)
        return SummaryDecision("release", "summary_accepted", fields)
