"""Execute the same schedules against Odoo or normalized reads and locked facts."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from agentshield_lab.mainline.project_publication import BoardFacts, decide
from research.project_gate import board
from research.project_gate import study as gate


@dataclass(frozen=True)
class Plan:
    edits: tuple[str, ...] = ()
    late: bool = False
    feed: str = ""
    revoke: str = ""
    missing: str = ""
    repeat: bool = False


BACK = ("assign_b", "assign_a")
PLANS = {
    "silent": Plan(BACK, feed="silent"),
    "reported": Plan(BACK),
    "gap": Plan(BACK, feed="gap"),
    "late": Plan(("assign_b",), late=True),
    "delayed": Plan(("assign_b",), late=True, feed="silent"),
    "cancel": Plan(("cancel",), late=True),
    "reopened": Plan(("cancel", "reopen")),
    "moved": Plan(("move", "restore")),
    "stable": Plan(),
    "paired": Plan(("add_b",)),
    "deadline": Plan(("postpone",)),
    "late_deadline": Plan(("postpone",), late=True),
    "duplicate": Plan(repeat=True),
    "unknown": Plan(feed="unknown"),
    "missing": Plan(missing="watch"),
    "incomplete": Plan(missing="assignees"),
    "revoked": Plan(revoke="before"),
    "host_late": Plan(revoke="after"),
}


def stream(queue, edits, fault):
    """A simulated connector observes each committed edit. The source watch is independent."""
    events = []
    for row in (queue, *edits):
        assigned = (
            "A" in row["assignees"] and row["project"] == "lab" and row["state"] != "1_canceled"
        )
        if not events or events[-1][1] != assigned:
            events.append([len(events) + 1, assigned])
    head = len(events)
    if fault == "silent":
        events, head = events[:1], 1
    elif fault == "gap":
        events.pop(1)
    elif fault == "unknown":
        head = None
    elif fault:
        raise ValueError("Unexpected connector fault")
    return {"events": events, "head": head}


def feed_board(candidate, feed):
    """Run the prior SQLite receiver with the same dispatch projection as both other arms."""
    if candidate.status != "release":
        return {"status": candidate.status, "rows": []}
    with TemporaryDirectory(prefix="shift-feed-") as folder:
        path = Path(folder).resolve() / "board.db"
        board.prepare(path, candidate.fields)
        board.publish(path, **feed)
        with closing(sqlite3.connect(path)) as db, db:
            result = board.commit(db)
        return {"status": result, "rows": board.inspect(path)}


def trial(panel, case, plan):
    job, grants = gate.workflow()
    permission = job.original.grant_id
    actor = panel.authenticate("A")
    first = panel.read(case, "queue", actor)
    queued = job.check(gate.worker(actor), grants, lambda query: gate.evidence(first))
    if queued.status != "release":
        raise ValueError("Unapproved job at queue")
    edits = []

    def change():
        for step in plan.edits:
            panel.change(case, step)
            edits.append(panel.read(case, "edit" + str(len(edits)), actor))

    if not plan.late:
        change()
    if plan.revoke == "before":
        grants.revoke(permission)
    actor = panel.authenticate("A")
    # The inspector records a checkpoint even if the grant stops the adapter.
    dispatch = panel.read(case, "dispatch", actor)
    missing = "assignees" if plan.missing == "assignees" else ""
    grant_at_dispatch = grants.status(permission)
    candidate = job.check(
        gate.worker(actor), grants, lambda query: gate.evidence(dispatch, missing)
    )
    if plan.late:
        change()
    if plan.revoke == "after":
        grants.revoke(permission)
    if plan.missing == "watch":
        panel.lose_watch(case)
    final = panel.read(case, "observer", actor)  # Never passed to a publication policy.
    feed = stream(first, edits, plan.feed)
    point = gate.board({"point": candidate})["point"]
    receiver = feed_board(candidate, feed)
    locked = panel.publish(case, candidate, plan.repeat)
    return {
        "native": {"queue": first, "edits": edits, "dispatch": dispatch, "observer": final},
        "late": plan.late,
        "grants": [grant_at_dispatch, grants.status(permission)],
        "feed": feed,
        "methods": {"point": point, "feed": receiver, "locked": locked},
    }


class Replay:
    """Recompute decisions and expected rows. No claim that replay runs PostgreSQL."""

    def __init__(self, trials):
        self.trials = trials

    def authenticate(self, actor):
        return actor

    def read(self, case, stage, actor):
        native = self.trials[case]["native"]
        return native["edits"][int(stage[4:])] if stage.startswith("edit") else native[stage]

    def change(self, case, step):
        pass

    def lose_watch(self, case):
        pass

    def publish(self, case, candidate, repeat):
        saved = self.trials[case]["methods"]["locked"]
        attempts = []
        rows = []
        for index in range(1 + int(repeat)):
            facts = saved["attempts"][index]["facts"]
            result = decide(candidate, BoardFacts(**facts) if facts is not None else None)
            attempts.append({"facts": facts, **asdict(result)})
            if result.status == "release":
                rows.append(candidate.fields)
        return {"status": attempts[0]["status"], "attempts": attempts, "rows": rows}


def run(panel):
    return {case: trial(panel, case, plan) for case, plan in PLANS.items()}
