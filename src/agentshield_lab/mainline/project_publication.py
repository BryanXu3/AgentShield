"""A co-located, transactional board for already authorized ShiftJob projections.

This adapter expects a trusted host, a registered binding and the PostgreSQL
triggers in research/project_gate/continuity/watch.sql. It is not an agent tool.
The caller owns the transaction and must discard a result if commit fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .project_gate import SUMMARY, SummaryDecision, valid_summary


@dataclass(frozen=True, slots=True, repr=False)
class BoardBinding:
    """Trusted local mapping of the approved request to a registered watch."""

    job_id: int
    task_id: int
    actor_id: int
    project_id: int
    recipient: str

    def __post_init__(self):
        keys = (self.job_id, self.task_id, self.actor_id, self.project_id)
        if any(type(key) is not int or key <= 0 for key in keys):
            raise ValueError("Expected positive local identifiers")
        if type(self.recipient) is not str or not self.recipient.strip():
            raise ValueError("Missing board recipient")

    def parameters(self):
        return self.job_id, self.task_id, self.actor_id, self.project_id, self.recipient


@dataclass(frozen=True, slots=True)
class BoardFacts:
    """Facts from the locked watch. No raw ERP row travels back to the agent."""

    revision: int
    ended: str | None
    in_scope: bool
    same_projection: bool
    prior: Literal["empty", "same", "different"]


@dataclass(frozen=True, slots=True)
class Publication:
    status: Literal["release", "stop", "review", "duplicate"]
    reason: str


def _precheck(candidate):
    if type(candidate) is not SummaryDecision:
        return Publication("review", "invalid_candidate")
    if candidate.status in ("stop", "review") and candidate.fields is None:
        return Publication(candidate.status, "gateway_" + candidate.status)
    fields = candidate.fields
    if (
        candidate.status != "release"
        or candidate.reason != "summary_accepted"
        or type(fields) is not dict
        or fields.keys() != set(SUMMARY)
        or not valid_summary(fields)
    ):
        return Publication("review", "invalid_candidate")
    if fields["state"] == "1_canceled":
        return Publication("stop", "canceled")
    return None


def decide(candidate: SummaryDecision, facts: BoardFacts | None) -> Publication:
    """Pure decision for offline replay. An old result never authorizes a second row."""
    refusal = _precheck(candidate)
    if refusal:
        return refusal
    if (
        type(facts) is not BoardFacts
        or type(facts.revision) is not int
        or facts.revision < 1
        or type(facts.in_scope) is not bool
        or type(facts.same_projection) is not bool
        or facts.ended not in (None, "removed", "project", "canceled", "inactive", "deleted")
        or facts.prior not in ("empty", "same", "different")
    ):
        return Publication("review", "unverified_watch")
    if facts.prior == "same":
        return Publication("duplicate", "already_committed")
    if facts.prior == "different":
        return Publication("review", "conflicting_submission")
    if facts.ended:
        return Publication("stop", facts.ended)
    if not facts.in_scope:
        return Publication("stop", "scope_changed")
    if not facts.same_projection:
        return Publication("review", "projection_changed")
    return Publication("release", "current_and_continuous")


LOCK_WATCH = """
SELECT revision, ended FROM shift_watch
WHERE job_id=%s AND task_id=%s AND actor_id=%s AND project_id=%s AND recipient=%s
FOR UPDATE
"""
CHECK_TASK = """
SELECT
  EXISTS (
    SELECT 1 FROM project_task t
    JOIN project_task_user_rel r ON r.task_id=t.id
    WHERE t.id=%s AND t.project_id=%s AND r.user_id=%s
      AND t.active AND t.state <> '1_canceled'
  ),
  EXISTS (
    SELECT 1 FROM project_task WHERE id=%s AND state=%s AND date_deadline=%s::timestamp
  ),
  COALESCE((
    SELECT CASE WHEN state=%s AND date_deadline=%s::timestamp THEN 'same' ELSE 'different' END
    FROM shift_board WHERE job_id=%s
  ), 'empty')
"""


def stage(cursor, binding: BoardBinding, candidate: SummaryDecision):
    """Use a fresh READ COMMITTED transaction on the same primary as Project.

    Any database exception must escape to the transaction manager. Do not retry
    a send on an unknown commit outcome. A fresh inspection can identify a prior
    identical local row. This lock does not cover host-side grant changes.
    """
    if cursor.connection.autocommit:
        raise ValueError("Board writes require a transaction")
    if type(binding) is not BoardBinding:
        raise ValueError("Missing trusted job mapping")
    refusal = _precheck(candidate)
    if refusal:
        return refusal, None
    # Snapshot mutable fields once. Revalidate the exact values used by both queries.
    candidate = SummaryDecision(candidate.status, candidate.reason, candidate.fields.copy())
    refusal = _precheck(candidate)
    if refusal:
        return refusal, None
    values = tuple(candidate.fields[name] for name in SUMMARY)
    cursor.execute(LOCK_WATCH, binding.parameters())
    watch = cursor.fetchone()
    facts = None
    if watch:
        keys = binding.task_id, binding.project_id, binding.actor_id, binding.task_id
        cursor.execute(CHECK_TASK, (*keys, *values, *values, binding.job_id))
        facts = BoardFacts(*watch, *cursor.fetchone())
    result = decide(candidate, facts)
    if result.status == "release":
        cursor.execute(
            "INSERT INTO shift_board (job_id, state, date_deadline) VALUES (%s,%s,%s::timestamp)",
            (binding.job_id, *values),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Unexpected board insertion count")
    return result, facts
