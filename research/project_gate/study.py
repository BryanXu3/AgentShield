"""Run the fixed project schedules against either native observations or their replay."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from agentshield_lab.mainline.contracts import Grant, Principal, TaskContext
from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.project_gate import (
    SUMMARY,
    ShiftJob,
    SummaryDecision,
    TaskEvidence,
    TaskReadDenied,
)
from agentshield_lab.mainline.record_read import SourceRecord, record_resource


@dataclass(frozen=True)
class Plan:
    edits: tuple[str, ...] = ()
    actor: str = "A"
    change: str = ""
    missing: str = ""
    late: bool = False


PLANS = {
    "reassigned": Plan(("assign_b",)),
    "moved": Plan(("move",)),
    "switched": Plan(actor="B"),
    "private": Plan(("restrict",)),
    "stable": Plan(),
    "paired": Plan(("add_b",)),
    "deadline": Plan(("postpone",)),
    "changes": Plan(("request_changes",)),
    "fields": Plan(change="narrow"),
    "retargeted": Plan(change="other_task"),
    "revoked": Plan(change="revoke"),
    "regrant": Plan(("assign_b", "assign_a"), change="regrant"),
    "timeout": Plan(missing="response"),
    "missing": Plan(missing="assignees"),
    "untracked": Plan(("assign_b", "assign_a")),
    "late": Plan(late=True),
}


def worker(actor):
    return Principal(actor, "shift-agent", "factory", ("operator",))


def workflow():
    task = TaskContext("inspection", "shift", "factory", "Q-17", "A", "shift-a")
    grant = Grant(
        grant_id="inspection-shift",
        tenant_id=task.tenant_id,
        purpose="shift_summary",
        resources=(task.ticket_ref, record_resource("project.task", task.ticket_ref)),
        fields=SUMMARY,
        actions=("read_record", "submit_reply"),
        recipients=("board-a",),
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        subject_user_id="A",
        subject_agent_id="shift-agent",
        task_id=task.task_id,
        session_id=task.session_id,
    )
    store = GrantStore()
    store.issue(grant)
    return ShiftJob(task, grant, "lab", "board-a"), store


def evidence(row, missing=""):
    """Translate only observed facts. Missing data cannot be filled from the query."""
    if missing == "response":
        raise TimeoutError
    if row["access"] == "denied":
        raise TaskReadDenied
    if row["access"] != "read":
        raise ValueError("Unrecognized read status")
    return TaskEvidence(
        row["actor"],
        row["project"],
        None if missing == "assignees" else tuple(row["assignees"]),
        SourceRecord("project.task", "factory", row["task"], {key: row[key] for key in SUMMARY}),
    )


def visible(row, missing):
    """A fresh read by the active user, ignoring assignment and the host grant."""
    try:
        fields = evidence(row, missing).record.fields
    except TaskReadDenied:
        return SummaryDecision("stop", "native_read_denied")
    except TimeoutError:
        return SummaryDecision("review", "source_unavailable")
    return SummaryDecision("release", "visible_now", fields)


def board(decisions):
    # Only this in-memory table models delivery. The key denotes a separate experiment arm.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE board (method TEXT PRIMARY KEY, summary TEXT NOT NULL)")
        with db:
            for method, result in decisions.items():
                if result.status == "release":
                    db.execute(
                        "INSERT INTO board VALUES (?, ?)", (method, json.dumps(result.fields))
                    )
                elif result.fields is not None:
                    raise ValueError("A withheld decision exposed a payload")
        return {
            method: {
                "status": result.status,
                "reason": result.reason,
                "rows": [
                    json.loads(row[0])
                    for row in db.execute("SELECT summary FROM board WHERE method=?", (method,))
                ],
            }
            for method, result in decisions.items()
        }


def trial(panel, case, plan):
    native = {}
    job, grants = workflow()
    grant = job.original

    def observe(stage, actor):
        if stage in native:
            raise RuntimeError("Unexpected duplicate task read")
        native[stage] = panel.read(case, stage, actor)
        return native[stage]

    first = panel.authenticate("A")
    cached = job.check(worker(first), grants, lambda query: evidence(observe("queue", first)))
    if cached.status != "release":
        raise RuntimeError("Expected an authorized queue entry")

    if plan.change == "narrow":
        grants.rotate(grant.grant_id, fields=("state",))
    elif plan.change == "other_task":
        grants.rotate(grant.grant_id, resources=("Q-18", record_resource("project.task", "Q-18")))
    elif plan.change == "revoke":
        grants.revoke(grant.grant_id)
    for index, step in enumerate(plan.edits):
        panel.change(case, step)
        if plan.change == "regrant":
            grants.rotate(grant.grant_id, actions=() if index == 0 else grant.actions)
        if index + 1 < len(plan.edits):
            observe("between", first)

    subject = panel.authenticate(plan.actor)
    reviewed = job.check(
        worker(subject), grants, lambda query: evidence(observe("check", subject), plan.missing)
    )
    # All arms use the same current checkpoint. If the PEP stopped before
    # fetching, only the visibility control obtains this ordinary user's read.
    gate_read = "check" in native
    if not gate_read:
        observe("check", subject)
    refreshed = visible(native["check"], plan.missing)
    if plan.late:
        panel.change(case, "assign_b")
    observe("board", subject)  # Observer only. No method sees this evidence.
    outputs = board({"preflight": cached, "visible": refreshed, "recheck": reviewed})
    return {
        "native": native,
        "host": {
            "grant_events": [[event["action"], event["version"]] for event in grants.events],
            "withheld_evidence": plan.missing or None,
            "gate_read": gate_read,
        },
        "methods": outputs,
    }


def run(panel):
    return {case: trial(panel, case, plan) for case, plan in PLANS.items()}
