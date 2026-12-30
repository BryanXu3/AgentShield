"""Joint fixture schedules. The saved evidence is checked by a separate offline verifier."""

from __future__ import annotations

from dataclasses import asdict, replace

from agentshield_lab.mainline.project_publication import Publication
from research.project_gate import study as gate
from research.project_gate.continuity import study as previous
from research.project_gate.grant.board import Approved
from research.project_gate.joint import board

LOCAL = "project_gate"
EXTERNAL = "posting_service"
ARMS = ("query", "hold", "joint")
PROBES = (
    "post_first",
    "post_abort",
    "withdraw_first",
    "withdraw_abort",
    "concurrent",
    "transfer_first",
    "transfer_abort",
    "deadline_first",
    "split_open",
    "timeout_abort",
    "timeout_commit",
    "regrant",
    "lost_ack",
    "wrong_task",
)
PULL = (
    "available",
    "withdrawn",
    "reapproved",
    "returned",
    "wrong_reader",
    "after_decision",
    "date_changed",
)


class Store:
    """Read the issuing database on every gateway lookup. No in-memory revocation mirror."""

    def __init__(self, panel, case, database):
        self.panel, self.case, self.database = panel, case, database

    def get(self, key):
        job = self.panel.registered[self.case]
        if key != job.original.grant_id:
            return None
        seen = self.panel.permit(self.case, self.database)
        if not seen or not seen.valid():
            raise LookupError("Missing registration")
        if seen != replace(board.permission(job), version=seen.version):
            return None
        return replace(job.original, version=seen.version)


def check(panel, case, actor, row, missing, original):
    job, memory = original

    def read(query):
        return gate.evidence(row, missing)

    principal = gate.worker(actor)
    candidate = job.check(principal, memory, read)
    decisions = {"original": candidate}
    for db in (LOCAL, EXTERNAL):
        decisions[db] = panel.registered[case].check(principal, Store(panel, case, db), read)
        if decisions[db] != candidate:
            raise RuntimeError("Dispatch decisions must match across the three hosts")
    return decisions


def request(panel, case, candidate):
    return board.Request(panel.jobs[case], Approved.freeze(panel.registered[case], candidate))


def approved(panel, case, database=LOCAL):
    actor = panel.authenticate("A")
    row = panel.read(case, "queue", actor)
    job = panel.registered[case]
    candidate = job.check(
        gate.worker(actor), Store(panel, case, database), lambda query: gate.evidence(row)
    )
    return request(panel, case, candidate)


def trial(panel, case, plan):
    original = gate.workflow()
    job, memory = original
    key = job.original.grant_id
    actor = panel.authenticate("A")
    first = panel.read(case, "queue", actor)
    if check(panel, case, actor, first, "", original)[LOCAL].status != "release":
        raise RuntimeError("Expected a live job at registration")
    edits = []

    def change():
        for step in plan.edits:
            panel.change(case, step)
            edits.append(panel.read(case, f"edit{len(edits)}", actor))

    def revoke():
        memory.revoke(key)
        for db in (LOCAL, EXTERNAL):
            panel.transition(case, db, False)

    if not plan.late:
        change()
    if plan.revoke == "before":
        revoke()
    actor = panel.authenticate("A")
    dispatch = panel.read(case, "dispatch", actor)
    at_dispatch = memory.status(key)
    missing = "assignees" if plan.missing == "assignees" else ""
    decisions = check(panel, case, actor, dispatch, missing, original)
    candidate = decisions["original"]
    if plan.late:
        change()
    # A completed query on the other database. Its transaction is closed before withdrawal.
    approved_jobs = {
        db: request(panel, case, decisions[db]) if decisions[db].status == "release" else None
        for db in (LOCAL, EXTERNAL)
    }
    answer = panel.permit(case, EXTERNAL) if approved_jobs[EXTERNAL] else None
    if plan.revoke == "after":
        revoke()
    if plan.missing == "watch":
        panel.lose_watch(case)
    final = panel.read(case, "observer", actor)
    feed = previous.stream(first, edits, plan.feed)
    old = {
        "native": {"queue": first, "edits": edits, "dispatch": dispatch, "observer": final},
        "late": plan.late,
        "grants": [at_dispatch, memory.status(key)],
        "feed": feed,
        "methods": {
            "point": gate.board({"point": candidate})["point"],
            "feed": previous.feed_board(candidate, feed),
            "locked": panel.publish(case, candidate, plan.repeat),
        },
    }
    hosts = {db: asdict(panel.permit(case, db)) for db in (LOCAL, EXTERNAL)}
    results = {}
    for arm in ARMS:
        bound = approved_jobs[LOCAL if arm == "joint" else EXTERNAL]
        attempts = []
        for _ in range(1 + int(plan.repeat)):
            with panel.tx() as cur:
                if not bound:
                    attempt = board.describe(
                        Publication(candidate.status, "gateway_" + candidate.status)
                    )
                elif arm == "joint":
                    attempt = board.stage(cur, bound)
                else:
                    seen = panel.permit(case, EXTERNAL) if arm == "hold" else answer
                    attempt = board.separate_control(cur, bound, seen, hold=arm == "hold")
                before = panel.rows(case, arm)
            attempts.append(
                {"decision": attempt, "outside": before, "committed": panel.rows(case, arm)}
            )
        results[arm] = attempts
    return {"original": old, "decision": asdict(candidate), "hosts": hosts, "methods": results}
