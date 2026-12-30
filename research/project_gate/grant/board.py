"""Experimental local posting permission for a fixed, previously approved shift summary.

Only stage() couples the decision to the authoritative row lock. The two weaker policies
in native.py deliberately supply their own observations to the same comparison and writer.
The caller owns the transaction. A staged insert is never a delivery receipt.
"""

from __future__ import annotations

from dataclasses import astuple, dataclass

from agentshield_lab.mainline.project_gate import SUMMARY, SummaryDecision, valid_summary
from agentshield_lab.mainline.project_publication import Publication


@dataclass(frozen=True, slots=True)
class Permission:
    grant_id: str
    version: int
    active: bool
    actor: str
    agent: str
    tenant: str
    session_id: str
    project: str
    task: str
    recipient: str
    purpose: str

    def valid(self):
        key, version, active, *scope = astuple(self)
        return (
            type(version) is int
            and version > 0
            and type(active) is bool
            and all(type(s) is str and s.strip() for s in (key, *scope))
        )


@dataclass(frozen=True, slots=True)
class Approved:
    """A host-owned immutable snapshot. No task data or bindings come from a caller API."""

    job_id: str
    original: Permission
    state: str
    date_deadline: str

    def __post_init__(self):
        if (
            type(self.job_id) is not str
            or not self.job_id.strip()
            or type(self.original) is not Permission
            or not self.original.valid()
            or not self.original.active
            or self.original.purpose != "shift_summary"
            or not valid_summary(self.fields())
            or self.state == "1_canceled"
        ):
            raise ValueError("Missing or invalid shift approval")

    @classmethod
    def freeze(cls, job, candidate):
        if (
            type(candidate) is not SummaryDecision
            or candidate.status != "release"
            or candidate.reason != "summary_accepted"
            or type(candidate.fields) is not dict
        ):
            raise ValueError("A trusted gateway approval is required")
        fields = candidate.fields.copy()
        g = job.original
        if (
            fields.keys() != set(SUMMARY)
            or g.fields != SUMMARY
            or g.recipients != (job.recipient,)
            or job.task.ticket_ref not in g.resources
            or "submit_reply" not in g.actions
        ):
            raise ValueError("Expected the registered two-field projection")
        binding = Permission(
            g.grant_id,
            g.version,
            True,
            g.subject_user_id,
            g.subject_agent_id,
            g.tenant_id,
            g.session_id,
            job.project,
            job.task.ticket_ref,
            job.recipient,
            g.purpose,
        )
        return cls(job.task.task_id, binding, **fields)

    def fields(self):
        return {"state": self.state, "date_deadline": self.date_deadline}

    def values(self):
        g = self.original
        return self.job_id, g.grant_id, g.version, g.recipient, self.state, self.date_deadline


def decide(job: Approved, seen: Permission | None) -> Publication:
    """All arms compare exactly the same fields, including the original generation."""
    if type(job) is not Approved:
        raise ValueError("Missing trusted approval")
    if type(seen) is not Permission or not seen.valid():
        return Publication("review", "unverified_grant")
    if not seen.active:
        return Publication("stop", "withdrawn")
    bound = job.original
    if seen.grant_id != bound.grant_id or seen.version != bound.version:
        return Publication("stop", "grant_replaced")
    if (seen.actor, seen.agent, seen.tenant) != (bound.actor, bound.agent, bound.tenant):
        return Publication("stop", "subject_changed")
    if seen != bound:
        return Publication("stop", "scope_changed")
    return Publication("release", "grant_matches")


COLUMNS = (
    "grant_id, version, active, actor, agent, tenant, session_id, project, task, recipient, purpose"
)
READ = f"SELECT {COLUMNS} FROM host_grant WHERE grant_id=%s"
LOCK = READ + " FOR UPDATE"
MIRROR = f"SELECT {COLUMNS} FROM grant_mirror WHERE grant_id=%s FOR UPDATE"


def observe(cursor, job, query):
    cursor.execute(query, (job.original.grant_id,))
    raw = cursor.fetchone()
    return Permission(*raw) if raw else None


def stage_observed(cursor, job, seen):
    """Shared writer for the experiment. This helper alone makes no freshness guarantee."""
    if cursor.connection.autocommit:
        raise ValueError("Publication requires a transaction")
    result = decide(job, seen)
    if result.status != "release":
        return result
    cursor.execute(
        """INSERT INTO grant_board(job_id, grant_id, version, recipient, state, date_deadline)
           VALUES (%s, %s, %s, %s, %s, %s::timestamp) ON CONFLICT (job_id) DO NOTHING""",
        job.values(),
    )
    if cursor.rowcount == 1:
        return result
    if cursor.rowcount != 0:
        raise RuntimeError("Unexpected board insertion count")
    cursor.execute(
        """SELECT grant_id=%s AND version=%s AND recipient=%s
                  AND state=%s AND date_deadline=%s::timestamp
           FROM grant_board WHERE job_id=%s""",
        (*job.values()[1:], job.job_id),
    )
    if cursor.fetchone() == (True,):
        return Publication("duplicate", "already_committed")
    return Publication("review", "conflicting_submission")


def stage(cursor, job: Approved):
    """Hold the controlling row through the caller's READ COMMITTED transaction."""
    if type(job) is not Approved or cursor.connection.autocommit:
        raise ValueError("Expected a trusted job and a transaction")
    seen = observe(cursor, job, LOCK)
    return stage_observed(cursor, job, seen), seen
