"""A local posting contract for the disposable Project study.

Only stage() is a protected writer. A trusted host supplies the binding and the dispatch
decision. Hold the same READ COMMITTED connection until commit. SQL exceptions must abort
the transaction. A transition that has not committed is never a receipt.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from agentshield_lab.mainline import project_publication as task
from agentshield_lab.mainline.project_gate import ShiftJob, SummaryDecision
from research.project_gate.grant import board as grant


def registered(job: ShiftJob, binding: task.BoardBinding):
    """Scope the old logical grant to a single independent fixture job."""
    return replace(job, original=replace(job.original, grant_id=f"shift-{binding.job_id}"))


def permission(job):
    g = job.original
    return grant.Permission(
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


@dataclass(frozen=True, slots=True)
class Request:
    binding: task.BoardBinding
    approval: grant.Approved

    def __post_init__(self):
        if type(self.binding) is not task.BoardBinding or type(self.approval) is not grant.Approved:
            raise ValueError("Expected a trusted job mapping and approved projection")
        g = self.approval.original
        if self.binding.recipient != g.recipient or g.grant_id != f"shift-{self.binding.job_id}":
            raise ValueError("Posting grant does not identify this board job")

    def candidate(self):
        return SummaryDecision("release", "summary_accepted", self.approval.fields())

    def values(self):
        return (self.binding.job_id, *self.approval.values()[1:])


def observe(cur, binding, *, lock=False):
    """Identify the physical task and actor even when public task aliases are identical."""
    source = "posting.hold(%s)" if lock else "(SELECT * FROM posting.permit WHERE job_id=%s) p"
    cur.execute(
        f"""SELECT {grant.COLUMNS} FROM {source}
            WHERE task_id=%s AND actor_id=%s AND project_id=%s""",
        binding.parameters()[:4],
    )
    row = cur.fetchone()
    return grant.Permission(*row) if row else None


CHECK = """
SELECT
  EXISTS (
      SELECT 1 FROM project_task t JOIN project_task_user_rel r ON r.task_id=t.id
      WHERE t.id=%s AND t.project_id=%s AND r.user_id=%s AND t.active AND t.state<>'1_canceled'
  ),
  EXISTS (
      SELECT 1 FROM project_task WHERE id=%s AND state=%s AND date_deadline=%s::timestamp
  ),
  COALESCE((
      SELECT CASE WHEN grant_id=%s AND version=%s AND recipient=%s
                       AND state=%s AND date_deadline=%s::timestamp THEN 'same' ELSE 'different' END
      FROM summary_post WHERE arm=%s AND job_id=%s
  ), 'empty')
"""


def watch(cur, request, arm):
    b = request.binding
    cur.execute("SELECT * FROM hold_watch(%s,%s,%s,%s,%s)", b.parameters())
    locked = cur.fetchone()
    if not locked:
        return None
    job_id, *values = request.values()
    keys = b.task_id, b.project_id, b.actor_id, b.task_id
    cur.execute(CHECK, (*keys, *values[-2:], *values, arm, job_id))
    return task.BoardFacts(*locked, *cur.fetchone())


def decide(request, seen, facts, *, require_hold=False):
    """Follow the old permission and task decisions, then enforce the commit contract."""
    result = grant.decide(request.approval, seen)
    if result.status == "release":
        result = task.decide(request.candidate(), facts)
        if result.status == "release" and require_hold:
            return task.Publication("review", "no_common_commit")
    return result


def describe(result, seen=None, facts=None):
    return {
        **asdict(result),
        "permit": asdict(seen) if seen is not None else None,
        "watch": asdict(facts) if facts is not None else None,
    }


def _stage(cur, request, seen, arm):
    """Shared staging mechanics. Only the local entry point locks the actual authority."""
    facts = None
    if grant.decide(request.approval, seen).status == "release":
        facts = watch(cur, request, arm)
    result = decide(request, seen, facts, require_hold=arm == "hold")
    if result.status == "release":
        cur.execute(
            """INSERT INTO summary_post(arm, job_id, grant_id, version, recipient,
                                        state, date_deadline)
               VALUES (%s,%s,%s,%s,%s,%s,%s::timestamp)""",
            (arm, *request.values()),
        )
        if cur.rowcount != 1:
            raise RuntimeError("Expected one staged summary")
    return describe(result, seen, facts)


def stage(cur, request):
    if cur.connection.autocommit or type(request) is not Request:
        raise ValueError("Expected a trusted approval and an open transaction")
    seen = observe(cur, request.binding, lock=True)
    return _stage(cur, request, seen, "joint")


def separate_control(cur, request, seen, *, hold):
    """Negative controls only. A separate answer never authorizes a joint board insert."""
    if cur.connection.autocommit or type(request) is not Request or type(hold) is not bool:
        raise ValueError("Invalid control transaction")
    return _stage(cur, request, seen, "hold" if hold else "query")


def reconcile(cur, request):
    """Receipt lookup only. No content is returned and no insert can follow this query."""
    cur.execute(
        """SELECT grant_id=%s AND version=%s AND recipient=%s
                  AND state=%s AND date_deadline=%s::timestamp
           FROM summary_post WHERE arm='joint' AND job_id=%s""",
        (*request.values()[1:], request.binding.job_id),
    )
    row = cur.fetchone()
    if row is None:
        return "unknown"
    return "confirmed" if row == (True,) else "conflict"
