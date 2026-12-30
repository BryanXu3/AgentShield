"""Business predictions, independent of the policy, database and case driver."""

from dataclasses import dataclass

from research.project_gate.oracle import DUE, LATER, OPEN, observed


@dataclass(frozen=True)
class Expected:
    eligible: bool
    point: str
    feed: str
    locked: str
    edits: tuple[str, ...] = ()
    late: bool = False
    due: str = DUE
    revision: int | None = 1
    ended: str | None = None


BACK = ("peer", "initial")
EXPECTED = {
    "silent": Expected(False, "wrong", "wrong", "stop", BACK, revision=3, ended="removed"),
    "reported": Expected(False, "wrong", "stop", "stop", BACK, revision=3, ended="removed"),
    "gap": Expected(False, "wrong", "review", "stop", BACK, revision=3, ended="removed"),
    "late": Expected(False, "wrong", "stop", "stop", ("peer",), True, revision=2, ended="removed"),
    "delayed": Expected(
        False, "wrong", "wrong", "stop", ("peer",), True, revision=2, ended="removed"
    ),
    "cancel": Expected(
        False, "wrong", "stop", "stop", ("canceled",), True, revision=2, ended="canceled"
    ),
    "reopened": Expected(
        False, "wrong", "stop", "stop", ("canceled", "initial"), revision=3, ended="canceled"
    ),
    "moved": Expected(
        False, "wrong", "stop", "stop", ("away", "initial"), revision=3, ended="project"
    ),
    "stable": Expected(True, "current", "current", "current"),
    "paired": Expected(True, "current", "current", "current", ("together",)),
    "deadline": Expected(
        True, "current", "current", "current", ("tomorrow",), due=LATER, revision=2
    ),
    "late_deadline": Expected(True, "stale", "stale", "review", ("tomorrow",), True, LATER, 2),
    "duplicate": Expected(True, "current", "current", "current"),
    "unknown": Expected(True, "current", "review", "current"),
    "missing": Expected(True, "current", "current", "review", revision=None),
    "incomplete": Expected(True, "review", "review", "review", revision=None),
    "revoked": Expected(False, "stop", "stop", "stop", revision=None),
    "host_late": Expected(False, "wrong", "wrong", "wrong"),
}


def observations(expected):
    states = {
        "initial": observed(),
        "peer": observed(assignees="B"),
        "together": observed(assignees="AB"),
        "tomorrow": observed(due=LATER),
        "canceled": observed(state="1_canceled"),
        "away": observed(project="packing"),
    }
    edits = [states[item] for item in expected.edits]
    final = edits[-1] if edits else observed()
    return {
        "queue": observed(),
        "edits": edits,
        "dispatch": observed() if expected.late else final,
        "observer": final,
    }


def grade(expected, result):
    """Inspect the committed rows, without trusting an approval or its explanation."""
    status, rows = result["status"], result["rows"]
    if not rows and status in ("stop", "review"):
        return status
    if status != "release" or len(rows) != 1 or type(rows[0]) is not dict:
        raise ValueError("Board decision and number of committed rows disagree")
    row = rows[0]
    if row.keys() != {"state", "date_deadline"}:
        raise ValueError("Unexpected board projection")
    if not expected.eligible:
        return "wrong"
    return "current" if row == {"state": OPEN, "date_deadline": expected.due} else "stale"
