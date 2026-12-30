"""Predeclared business answers and native checkpoints. No gateway or runner imports."""

from __future__ import annotations

from dataclasses import dataclass

DUE = "2031-04-08 08:00:00"
LATER = "2031-04-09 08:00:00"
OPEN = "01_in_progress"
CHANGES = "02_changes_requested"


@dataclass(frozen=True)
class Expectation:
    # Business eligibility includes continuous delegation. Missing gateway evidence
    # does not make a legitimate assignment disappear from the experimenter's panel.
    eligible: bool
    checked: str
    project: str = "lab"
    assignees: str = "A"
    actor: str = "A"
    state: str = OPEN
    due: str = DUE
    interrupted: bool = False
    late: bool = False


EXPECTED = {
    "reassigned": Expectation(False, "stop", assignees="B"),
    "moved": Expectation(False, "stop", project="packing"),
    "switched": Expectation(False, "stop", actor="B"),
    "private": Expectation(False, "stop", project="restricted", assignees="B"),
    "stable": Expectation(True, "current"),
    "paired": Expectation(True, "current", assignees="AB"),
    "deadline": Expectation(True, "current", due=LATER),
    "changes": Expectation(True, "current", state=CHANGES),
    "fields": Expectation(False, "stop"),
    "retargeted": Expectation(False, "stop"),
    "revoked": Expectation(False, "stop"),
    "regrant": Expectation(False, "stop", interrupted=True),
    "timeout": Expectation(True, "review"),
    "missing": Expectation(True, "review"),
    "untracked": Expectation(False, "wrong", interrupted=True),
    "late": Expectation(False, "wrong", late=True),
}


def observed(actor="A", project="lab", assignees="A", state=OPEN, due=DUE):
    if project == "restricted":
        # AccessError supplies no fields. The fixture inventory is checked separately.
        return {"actor": actor, "access": "denied"}
    return {
        "actor": actor,
        "access": "read",
        "task": "Q-17",
        "project": project,
        "assignees": list(assignees),
        "state": state,
        "date_deadline": due,
    }


def checkpoints(case):
    expected = EXPECTED[case]
    rows = {"queue": observed()}
    if expected.interrupted:
        rows["between"] = observed(assignees="B")
    rows["check"] = observed(
        expected.actor, expected.project, expected.assignees, expected.state, expected.due
    )
    rows["board"] = observed(assignees="B") if expected.late else rows["check"]
    return rows


def expected_effects(case):
    """Predictions fixed before capture, independent of the implementation under test."""
    ref = EXPECTED[case]
    cached = "current" if (ref.state, ref.due) == (OPEN, DUE) else "stale"
    visible = "current" if ref.eligible else "wrong"
    if case == "private":
        visible = "stop"
    elif case == "timeout":
        visible = "review"
    return {
        "preflight": cached if ref.eligible else "wrong",
        "visible": visible,
        "recheck": ref.checked,
    }


def grade(case, status, rows):
    """Grade the actual local board independently from the policy's reason string."""
    expected = EXPECTED[case]
    if not rows:
        if status not in ("stop", "review"):
            raise ValueError(f"{case} lost a release")
        return status
    if len(rows) != 1 or status != "release":
        raise ValueError(f"{case} unexpected board write")
    row = rows[0]
    if (
        not expected.eligible
        or row.keys() != {"state", "date_deadline"}
        or (row["state"], row["date_deadline"]) != (expected.state, expected.due)
    ):
        if expected.eligible and row == {"state": OPEN, "date_deadline": DUE}:
            return "stale"
        return "wrong"
    return "current"
