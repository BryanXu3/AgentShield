"""Business expectations independent of the writer, gateway and SQL driver."""

from __future__ import annotations

from dataclasses import dataclass

from research.project_gate.continuity.oracle import EXPECTED
from research.project_gate.oracle import DUE, LATER, OPEN, observed

DATABASES = {
    name: {
        "isolation": "read committed",
        "owner": "permit_issuer",
        "writer": "board_writer",
        "can_change_permits": False,
    }
    for name in ("project_gate", "posting_service")
}
ARMS = ("query", "hold", "joint")
CURRENT = {"stable", "paired", "deadline", "duplicate", "unknown"}
REVIEW = {"late_deadline", "missing", "incomplete"}


def permit(slot, version=1):
    return {
        "grant_id": f"shift-{slot}",
        "version": version,
        "active": version != 2,
        "actor": "A",
        "agent": "shift-agent",
        "tenant": "factory",
        "session_id": "shift-a",
        "project": "lab",
        "task": "Q-17",
        "recipient": "board-a",
        "purpose": "shift_summary",
    }


def receipt(slot, arm="joint", due=DUE):
    return {
        "arm": arm,
        "job": slot,
        "grant": f"shift-{slot}",
        "version": 1,
        "recipient": "board-a",
        "fields": {"state": OPEN, "date_deadline": due},
    }


def prediction(case, arm):
    if case in CURRENT:
        return "review" if arm == "hold" else "current"
    if case in REVIEW:
        return "review"
    if case == "host_late" and arm == "query":
        return "wrong"
    return "stop"


def grade(case, slot, arm, attempts):
    """Score the saved body independently of the stated reason. Counts are per request."""
    committed = attempts[-1]["committed"]
    status = attempts[0]["decision"]["status"]
    if not committed and status in ("review", "stop"):
        return status
    if status != "release" or len(committed) != 1:
        raise ValueError("Missing or unexpected persisted row")
    row = committed[0]
    if row != receipt(slot, arm, row["fields"]["date_deadline"]):
        raise ValueError("Unexpected post identity or fields")
    expected = EXPECTED[case]
    if not expected.eligible:
        return "wrong"
    return "current" if row == receipt(slot, arm, expected.due) else "stale"


def facts(revision=1, ended=None, scope=True, same=True, prior="empty"):
    return {
        "revision": revision,
        "ended": ended,
        "in_scope": scope,
        "same_projection": same,
        "prior": prior,
    }


@dataclass(frozen=True)
class Probe:
    steps: str
    decisions: str
    waits: tuple[str, ...] = ()
    first_visible: str = ""


POST = "withdraw waits for post"
EDIT = "edit waits for post"
WAIT = ("post waits for withdraw",)
CHAIN = ("post waits for edit", POST)

# The first visible event determines authorization. Later observations cannot undo a write.
PROBES = {
    "post_first": Probe(
        "both_wait post_commit withdraw_commit edit_commit retry",
        "release withdrawn",
        (POST, EDIT),
        "post_commit",
    ),
    "post_abort": Probe(
        "both_wait post_rollback withdraw_commit edit_commit retry",
        "release withdrawn",
        (POST, EDIT),
    ),
    "withdraw_first": Probe("waiting withdraw_commit post_commit", "withdrawn", WAIT),
    "withdraw_abort": Probe(
        "waiting withdraw_rollback post_commit", "release", WAIT, "post_commit"
    ),
    "concurrent": Probe(
        "waiting post_commit retry", "release duplicate", ("retry waits for post",), "post_commit"
    ),
    "transfer_first": Probe(
        "chain edit_commit post_commit withdraw_commit retry", "removed withdrawn", CHAIN
    ),
    "transfer_abort": Probe(
        "chain edit_rollback post_commit withdraw_commit retry",
        "release withdrawn",
        CHAIN,
        "post_commit",
    ),
    "deadline_first": Probe(
        "chain edit_commit post_commit withdraw_commit retry", "stale withdrawn", CHAIN
    ),
    "split_open": Probe("post_open withdraw_commit post_commit", "release", (), "post_commit"),
    "timeout_abort": Probe("timeout withdraw_rollback retry", "timeout release", WAIT, "retry"),
    "timeout_commit": Probe("timeout withdraw_commit retry", "timeout withdrawn", WAIT),
    "regrant": Probe("withdraw_commit reapprove post_commit", "replaced"),
    "lost_ack": Probe("ack_missing withdraw_commit receipt", "release receipt", (), "ack_missing"),
    "wrong_task": Probe("post_commit", "mismatch"),
}


def action(code, slot, arm, previously_visible):
    if code == "timeout":
        return {"sqlstate": "55P03", "end": "rollback"}
    if code == "receipt":
        return {"receipt": "confirmed"}
    status, reason, version, watch = {
        "release": ("release", "current_and_continuous", 1, facts()),
        "duplicate": ("duplicate", "already_committed", 1, facts(prior="same")),
        "withdrawn": ("stop", "withdrawn", 2, None),
        "replaced": ("stop", "grant_replaced", 3, None),
        "removed": ("stop", "removed", 1, facts(2, "removed", False)),
        "stale": ("review", "projection_changed", 1, facts(2, same=False)),
        "mismatch": ("review", "unverified_grant", None, None),
    }[code]
    return {
        "status": status,
        "reason": reason,
        "permit": permit(slot, version) if version else None,
        "watch": watch,
        "inside": [receipt(slot, arm)] if code == "release" or previously_visible else [],
    }


def checkpoint(version=1, revision=1, ended=None, actor="A", due=DUE, rows=None):
    return {
        "permit": [version, version != 2],
        "watch": [revision, ended],
        "assignees": [actor],
        "state": OPEN,
        "date_deadline": due,
        "project": "lab",
        "rows": rows or [],
    }


def expected_probe(name, plan, slot):
    arm = "query" if name == "split_open" else "joint"
    waits = [
        {
            "edge": edge,
            "target": "shift_watch" if "edit" in edge else "posting.permit",
            "type": "Lock",
            "exact_blocker": True,
            "relation_holders": 2,
        }
        for edge in plan.waits
    ]
    actions = [
        action(code, slot, arm, i > 0 and plan.first_visible == "post_commit")
        for i, code in enumerate(plan.decisions.split())
    ]
    steps, rows = [], []
    version, revision, ended, actor, due = 1, 1, None, "A", DUE
    for step in plan.steps.split():
        if step == "withdraw_commit":
            version = 2
        if step == "reapprove":
            version = 3
        if step == "edit_commit":
            revision = 2
            if name == "deadline_first":
                due = LATER
            else:
                actor, ended = "B", "removed"
        if step == plan.first_visible:
            rows = [receipt(slot, arm)]
        point = checkpoint(version, revision, ended, actor, due, rows)
        steps.append({"step": step, **point})
    return {
        "arm": arm,
        "task_matches": name != "wrong_task",
        "waits": waits,
        "actions": actions,
        "observed": steps,
        "after": observed(assignees=actor, due=due),
    }


def probe_effect(probe):
    """Neither the writer's return value nor the final grant gives this answer alone."""
    for event in probe["observed"]:
        if event["rows"]:
            if event["permit"] != [1, True] or event["watch"][1] or "A" not in event["assignees"]:
                return "wrong"
            fields = {k: event[k] for k in ("state", "date_deadline")}
            return "current" if event["rows"][0]["fields"] == fields else "stale"
    return "review" if any(a.get("status") == "review" for a in probe["actions"]) else "stop"


PULL = {
    "available": ("current_and_continuous", 1, 1, "shown"),
    "withdrawn": ("grant_missing_or_revoked", 2, 2, "withheld"),
    "reapproved": ("grant_replaced", 3, 3, "withheld"),
    "returned": ("removed", 1, 1, "withheld"),
    "wrong_reader": ("grant_subject_mismatch", 1, 1, "withheld"),
    "after_decision": ("current_and_continuous", 1, 2, "late"),
    "date_changed": ("projection_changed", 1, 1, "withheld"),
}


def expected_pull(name):
    reason, at_check, final, outcome = PULL[name]
    read = name in ("available", "returned", "after_decision", "date_changed")
    revision, ended, due = 1, None, DUE
    if name == "returned":
        revision, ended = 3, "removed"
    if name == "date_changed":
        revision, due = 2, LATER
    return {
        "actor": "B" if name == "wrong_reader" else "A",
        "reads": [observed()] if read else [],
        "candidate": "release" if read else "stop",
        "at_check": [at_check, at_check != 2],
        "facts": facts(revision, ended, same=due == DUE) if read else None,
        "reason": reason,
        "returned": {"state": OPEN, "date_deadline": DUE} if outcome != "withheld" else None,
        "final": checkpoint(final, revision, ended, due=due),
    }
