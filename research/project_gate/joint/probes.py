"""Controlled competing transactions and an independent, non-persistent retrieval path."""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace

from research.project_gate import native as fixture
from research.project_gate import study as gate
from research.project_gate.joint import board, study
from research.project_gate.joint.study import EXTERNAL, LOCAL


def pid(cur):
    cur.execute("SELECT pg_backend_pid()")
    return cur.fetchone()[0]


def wait(panel, holder, waiter, resource, edge):
    """Require the observed blocker and both relations. Do not infer waits from timing."""
    deadline = time.monotonic() + 5
    with closing(panel.connect(user="lab_owner")) as con, con.cursor() as cur:
        con.autocommit = True
        while time.monotonic() < deadline:
            cur.execute(
                """SELECT wait_event_type, pg_blocking_pids(pid),
                          (SELECT count(DISTINCT pid) FROM pg_locks
                           WHERE pid IN (%s,%s) AND relation=%s::regclass
                             AND locktype='relation' AND granted)
                   FROM pg_stat_activity WHERE pid=%s""",
                (holder, waiter, resource, waiter),
            )
            row = cur.fetchone()
            if row == ("Lock", [holder], 2):
                return {
                    "edge": edge,
                    "target": resource,
                    "type": row[0],
                    "exact_blocker": True,
                    "relation_holders": row[2],
                }
            time.sleep(0.005)
    raise RuntimeError("Did not see the expected dependency: " + edge)


def edit(panel, case, cur):
    """B is an ordinary Project member. Keep the ORM transaction open after its flush."""
    cur.execute("SET LOCAL lock_timeout = '10s'")
    uid = panel.accounts["B"][0]
    env = panel.odoo.api.Environment(cur, uid, fixture.CONTEXT)
    task = env["project.task"].browse(panel.tasks[case])
    values = (
        {"date_deadline": "2031-04-09 08:00:00"}
        if case == "deadline_first"
        else {"user_ids": [(6, 0, [uid])]}
    )
    task.write(values)
    env.flush_all()


class Probe:
    def __init__(self, panel, case):
        self.panel, self.case = panel, case
        self.arm = "query" if case == "split_open" else "joint"
        self.job = study.approved(panel, case, EXTERNAL if self.arm == "query" else LOCAL)
        self.events, self.waits, self.actions = [], [], []

    def record(self, step):
        self.events.append({"step": step, **self.panel.committed(self.case, self.arm)})

    def blocked(self, holder, waiter, target, edge):
        self.waits.append(wait(self.panel, holder, waiter, target, edge))

    def stage(self, cur):
        result = board.stage(cur, self.job)
        return {**result, "inside": self.panel.read_rows(cur, self.job.binding.job_id, self.arm)}

    def publish(self):
        with self.panel.tx() as cur:
            self.actions.append(self.stage(cur))

    def post_first(self):
        """Both a grant change and an ORM change wait for the very same writer."""
        p = self.panel
        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            closing(p.connect()) as writer,
            closing(p.connect(user="permit_issuer")) as host,
            writer.cursor() as post,
            host.cursor() as revoke,
            p.registry.cursor() as orm,
        ):
            a, b, c = pid(post), pid(revoke), pid(orm)
            self.actions.append(self.stage(post))
            revoker = pool.submit(p.change_permit, revoke, self.case, False)
            editor = pool.submit(edit, p, self.case, orm)
            self.blocked(a, b, "posting.permit", "withdraw waits for post")
            self.blocked(a, c, "shift_watch", "edit waits for post")
            self.record("both_wait")
            if self.case == "post_abort":
                writer.rollback()
                self.record("post_rollback")
            else:
                writer.commit()
                self.record("post_commit")
            revoker.result(timeout=10)
            editor.result(timeout=10)
            host.commit()
            self.record("withdraw_commit")
            orm.commit()
            self.record("edit_commit")
        self.publish()
        self.record("retry")

    def edit_first(self):
        """B blocks the writer on the watch. That writer already blocks the revoker."""
        p = self.panel
        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            closing(p.connect()) as writer,
            closing(p.connect(user="permit_issuer")) as host,
            writer.cursor() as post,
            host.cursor() as revoke,
            p.registry.cursor() as orm,
        ):
            a, b, c = pid(orm), pid(post), pid(revoke)
            edit(p, self.case, orm)
            publishing = pool.submit(self.stage, post)
            self.blocked(a, b, "shift_watch", "post waits for edit")
            revoking = pool.submit(p.change_permit, revoke, self.case, False)
            self.blocked(b, c, "posting.permit", "withdraw waits for post")
            self.record("chain")
            if self.case == "transfer_abort":
                orm.rollback()
                self.record("edit_rollback")
            else:
                orm.commit()
                self.record("edit_commit")
            self.actions.append(publishing.result(timeout=10))
            writer.commit()
            self.record("post_commit")
            revoking.result(timeout=10)
            host.commit()
            self.record("withdraw_commit")
        self.publish()
        self.record("retry")

    def grant_wait(self):
        p = self.panel
        repeat = self.case == "concurrent"
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            closing(p.connect(user="board_writer" if repeat else "permit_issuer")) as first,
            closing(p.connect()) as second,
            first.cursor() as a,
            second.cursor() as b,
        ):
            holder, waiter = pid(a), pid(b)
            if repeat:
                self.actions.append(self.stage(a))
            else:
                p.change_permit(a, self.case, False)
            future = pool.submit(self.stage, b)
            edge = "retry waits for post" if repeat else "post waits for withdraw"
            self.blocked(holder, waiter, "posting.permit", edge)
            self.record("waiting")
            if self.case == "withdraw_abort":
                first.rollback()
                self.record("withdraw_rollback")
            else:
                first.commit()
                self.record("post_commit" if repeat else "withdraw_commit")
            self.actions.append(future.result(timeout=10))
            second.commit()
            self.record("retry" if repeat else "post_commit")

    def split(self):
        """A real second database permits the exact order the joint contract excludes."""
        p = self.panel
        seen = p.permit(self.case, EXTERNAL)
        with p.tx() as cur:
            result = board.separate_control(cur, self.job, seen, hold=False)
            rows = p.read_rows(cur, self.job.binding.job_id, self.arm)
            self.actions.append({**result, "inside": rows})
            self.record("post_open")
            p.transition(self.case, EXTERNAL, False)
            self.record("withdraw_commit")
        self.record("post_commit")

    def timeout(self):
        from psycopg2.errors import LockNotAvailable

        p = self.panel
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            closing(p.connect(user="permit_issuer")) as host,
            closing(p.connect()) as writer,
            host.cursor() as revoke,
            writer.cursor() as cur,
        ):
            a, b = pid(revoke), pid(cur)
            p.change_permit(revoke, self.case, False)
            cur.execute("SET LOCAL lock_timeout='750ms'")
            future = pool.submit(self.stage, cur)
            self.blocked(a, b, "posting.permit", "post waits for withdraw")
            try:
                future.result(timeout=5)
            except LockNotAvailable as error:
                writer.rollback()
                self.actions.append({"sqlstate": error.pgcode, "end": "rollback"})
            else:
                raise RuntimeError("Expected a lock timeout")
            self.record("timeout")
            if self.case == "timeout_abort":
                host.rollback()
                self.record("withdraw_rollback")
            else:
                host.commit()
                self.record("withdraw_commit")
        self.publish()
        self.record("retry")

    def execute(self):
        p, case = self.panel, self.case
        if case in ("post_first", "post_abort"):
            self.post_first()
        elif case in ("transfer_first", "transfer_abort", "deadline_first"):
            self.edit_first()
        elif case in ("withdraw_first", "withdraw_abort", "concurrent"):
            self.grant_wait()
        elif case == "split_open":
            self.split()
        elif case in ("timeout_abort", "timeout_commit"):
            self.timeout()
        elif case == "regrant":
            p.transition(case, LOCAL, False)
            self.record("withdraw_commit")
            p.transition(case, LOCAL, True)
            self.record("reapprove")
            self.publish()
            self.record("post_commit")
        elif case == "wrong_task":
            # A different registration has the same logical Q-17 alias and identical values.
            alias = p.jobs["stable"]
            if alias.task_id == self.job.binding.task_id:
                raise RuntimeError("Expected distinct tasks")
            self.job = replace(self.job, binding=replace(self.job.binding, task_id=alias.task_id))
            self.publish()
            self.record("post_commit")
        elif case == "lost_ack":
            # Suppress the returned result after COMMIT. Reconciliation does not resend.
            self.publish()
            self.record("ack_missing")
            p.transition(case, LOCAL, False)
            self.record("withdraw_commit")
            with p.tx() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                self.actions.append({"receipt": board.reconcile(cur, self.job)})
            self.record("receipt")
        else:
            raise ValueError("Unexpected schedule")
        return {
            "arm": self.arm,
            "task_matches": p.jobs[case].task_id == self.job.binding.task_id,
            "waits": self.waits,
            "actions": self.actions,
            "observed": self.events,
            "after": p.read(case, "after", "A"),
        }


def run(panel, case):
    return Probe(panel, case).execute()


def pull(panel, case):
    """An authorized read at a checkpoint. No shared commit or subsequent display guarantee."""
    original = study.approved(panel, case, EXTERNAL)
    handle = str(uuid.uuid4())
    with panel.tx() as cur:
        cur.execute("INSERT INTO pickup(handle) VALUES (%s)", (handle,))
    panel.handles[handle] = case
    if case in ("withdrawn", "reapproved"):
        panel.transition(case, EXTERNAL, False)
        if case == "reapproved":
            panel.transition(case, EXTERNAL, True)
    if case == "returned":
        panel.change(case, "assign_b")
        panel.change(case, "assign_a")

    with panel.tx() as cur:
        cur.execute("SELECT * FROM pickup WHERE handle=%s", (handle,))
        if [col.name for col in cur.description] != ["handle"] or cur.fetchall() != [(handle,)]:
            raise RuntimeError("The queue must contain only a matching reference")
        resolved = panel.handles[handle]
        if resolved != case:
            raise RuntimeError("Reference resolved to a different request")
    actor = panel.authenticate("B" if case == "wrong_reader" else "A")
    reads = []

    def fetch(query):
        row = panel.read(resolved, "pull", actor)
        reads.append(row)
        return gate.evidence(row)

    job = panel.registered[resolved]
    candidate = job.check(gate.worker(actor), study.Store(panel, resolved, EXTERNAL), fetch)
    returned, facts = None, None
    if candidate.status == "release":
        current = study.request(panel, resolved, candidate)
        if case == "date_changed":
            panel.change(case, "postpone")
        with panel.tx() as cur:
            facts = board.watch(cur, current, "joint")
            # The external answer defines the retrieval decision, not a later board commit.
            seen = panel.permit(resolved, EXTERNAL)
            result = board.decide(current, seen, facts)
            reason = result.reason
            if current != original:
                reason = "changed_since_registration"
            elif result.status == "release":
                if case == "after_decision":
                    panel.transition(case, EXTERNAL, False)
                returned = current.approval.fields()
    else:
        # The inspector can read the posting authority even when the user cannot.
        seen = panel.permit(resolved, EXTERNAL)
        reason = candidate.reason
    final = panel.committed(case, "query")
    return {
        "actor": actor,
        "reads": reads,
        "candidate": candidate.status,
        "at_check": [seen.version, seen.active],
        "facts": asdict(facts) if facts else None,
        "reason": reason,
        "returned": returned,
        "final": final,
    }
