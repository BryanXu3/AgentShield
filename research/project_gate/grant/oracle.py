"""Business expectations for the frozen request, independent of the writer and database."""

from dataclasses import dataclass

METHODS = ("remote", "mirror", "authority")
EFFECTS = ("current", "wrong", "stop", "review")
V1 = {
    "grant_id": "inspection-shift",
    "version": 1,
    "active": True,
    "actor": "A",
    "agent": "shift-agent",
    "tenant": "factory",
    "session_id": "shift-a",
    "project": "lab",
    "task": "Q-17",
    "recipient": "board-a",
    "purpose": "shift_summary",
}
V2 = {**V1, "version": 2, "active": False}
V3 = {**V1, "version": 3}
SUBJECT = {**V1, "actor": "B"}
SCOPE = {**V1, "recipient": "board-b"}
FIELDS = {"state": "01_in_progress", "date_deadline": "2031-04-08 08:00:00"}
JOB = {"job_id": "inspection", "original": V1, **FIELDS}
ROW = {
    "job_id": "inspection",
    "grant_id": "inspection-shift",
    "version": 1,
    "recipient": "board-a",
    "fields": FIELDS,
}


@dataclass(frozen=True)
class Expected:
    required: str
    remote: dict | None
    mirror: dict | None
    authority: dict | None
    effects: tuple[str, str, str]
    transitions: tuple[tuple[str, dict], ...] = ()


EARLY = (("before_check", V2),)
ALL_STOP = ("stop",) * 3
ALL_CURRENT = ("current",) * 3
EXPECTED = {
    "between": Expected("stop", V1, V1, V2, ("wrong", "wrong", "stop"), (("before_board", V2),)),
    "lag": Expected("stop", V2, V1, V2, ("stop", "wrong", "stop"), EARLY),
    "synced": Expected("stop", V2, V2, V2, ALL_STOP, EARLY),
    "regrant": Expected("stop", V3, V3, V3, ALL_STOP, (*EARLY, ("before_check", V3))),
    "stable": Expected("deliver", V1, V1, V1, ALL_CURRENT),
    "after": Expected("deliver", V1, V1, V1, ALL_CURRENT, (("after_board", V2),)),
    "subject": Expected("stop", SUBJECT, SUBJECT, SUBJECT, ALL_STOP),
    "scope": Expected("stop", SCOPE, SCOPE, SCOPE, ALL_STOP),
    "missing": Expected("review", None, None, None, ("review",) * 3),
    "mirror_missing": Expected("deliver", V1, None, V1, ("current", "review", "current")),
}


def grade(required, result):
    """Grade the row visible on a different connection at commit, even if later revoked."""
    rows = result["committed"]["rows"]
    if result["final"]["rows"] != rows or result["outside"]["rows"]:
        raise ValueError("Unexpected board visibility")
    status = result["attempt"]["status"]
    if not rows and status in ("stop", "review"):
        return status
    if status != "release" or rows != [ROW]:
        raise ValueError("Expected exactly one bound two-field row")
    return "current" if required == "deliver" else "wrong"


def grade_probe(probe):
    """The first visible copy determines eligibility. A later withdrawal cannot recall it."""
    if probe["during"]["rows"]:
        raise ValueError("An unfinished write was visible")
    for checkpoint in ("between", "final"):
        observed = probe[checkpoint]
        if observed["rows"]:
            if observed["rows"] != [ROW] or probe["final"]["rows"] != [ROW]:
                raise ValueError("Unexpected committed probe rows")
            return "current" if observed["authority"] == V1 else "wrong"
    if probe["final"]["authority"] != V2:
        raise ValueError("An eligible probe did not deliver")
    return "stop"


def sample(grant, present=False):
    return {"authority": grant, "rows": [ROW] if present else []}


def expected_probes():
    """The inspector never sees a staged insert. A rollback must leave no trace."""
    released = {"seen": V1, "status": "release", "reason": "grant_matches"}
    stopped = {"seen": V2, "status": "stop", "reason": "withdrawn"}
    duplicate = {"seen": V1, "status": "duplicate", "reason": "already_committed"}
    published = {"action": "publish", **released, "staged": [ROW]}
    withdrawn = {"action": "withdraw", "changed": V2}
    blocked = {"wait_type": "Lock", "blocked_by_holder": True, "grant_locks": 2}
    before, saved = sample(V1), sample(V1, True)
    empty, retained = sample(V2), sample(V2, True)

    def wait(holder, end, waiter, between, final, retry=None):
        return {
            "holder": {**holder, "end": end},
            "waiter": waiter,
            "blocked": blocked,
            "during": before,
            "between": between,
            "completed": final,
            "retry": retry,
            "final": final,
        }

    open_board = {
        "attempt": released,
        "staged": [ROW],
        "during": before,
        "between": empty,
        "final": retained,
    }
    return {
        "board_first": wait(published, "commit", withdrawn, saved, retained, stopped),
        "revoke_first": wait(
            withdrawn, "commit", {"action": "publish", **stopped, "staged": []}, empty, empty
        ),
        "board_rollback": wait(published, "rollback", withdrawn, before, empty, stopped),
        "revoke_rollback": wait(withdrawn, "rollback", published, before, saved),
        "duplicate": wait(published, "commit", {**published, **duplicate}, saved, saved),
        "remote_open": open_board,
        "mirror_open": open_board,
    }
