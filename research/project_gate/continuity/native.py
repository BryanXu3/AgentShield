"""Capture the fixed continuity study in a new private Odoo and PostgreSQL cluster."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from agentshield_lab.mainline.project_publication import BoardBinding, stage  # noqa: E402
from research.project_gate import native as fixture  # noqa: E402
from research.project_gate import study as gate  # noqa: E402
from research.project_gate.continuity import study  # noqa: E402

ORDERS = ("edit_first", "board_first")


class Panel(fixture.Session):
    def __init__(self, odoo, registry, socket):
        super().__init__(odoo, registry, (*study.PLANS, *ORDERS))
        self.odoo, self.registry, self.socket = odoo, registry, socket
        self.jobs = {}
        with self.board() as cur:
            cur.execute((HERE / "watch.sql").read_text())
            for number, (case, task) in enumerate(self.tasks.items(), start=1):
                binding = BoardBinding(
                    number, task, self.accounts["A"][0], self.projects["lab"], "board-a"
                )
                self.jobs[case] = binding
                cur.execute(
                    """INSERT INTO shift_watch(job_id, task_id, actor_id, project_id, recipient)
                       VALUES (%s,%s,%s,%s,%s)""",
                    binding.parameters(),
                )

    @contextmanager
    def board(self):
        import psycopg2

        with (
            closing(
                psycopg2.connect(dbname=fixture.DB, user=fixture.USER, host=str(self.socket))
            ) as connection,
            connection,
            connection.cursor() as cur,
        ):
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            cur.execute("SET LOCAL lock_timeout = '500ms'")
            yield cur

    def lose_watch(self, case):
        # Fault injection by the fixture administrator, never a worker capability.
        with self.board() as cur:
            cur.execute("DELETE FROM shift_watch WHERE job_id=%s", (self.jobs[case].job_id,))
            if cur.rowcount != 1:
                raise RuntimeError("Expected one watch")

    def inspect(self, case):
        with self.board() as cur:
            cur.execute(
                "SELECT state, date_deadline FROM shift_board WHERE job_id=%s",
                (self.jobs[case].job_id,),
            )
            return [{"state": state, "date_deadline": str(due)} for state, due in cur.fetchall()]

    def publish(self, case, candidate, repeat):
        attempts = []
        for _ in range(1 + int(repeat)):
            with self.board() as cur:
                result, facts = stage(cur, self.jobs[case], candidate)
            attempts.append({"facts": asdict(facts) if facts else None, **asdict(result)})
        return {"status": attempts[0]["status"], "attempts": attempts, "rows": self.inspect(case)}

    def transfer(self, cur, case):
        # Keep this ordinary user's ORM transaction open for a competing publisher.
        cur.execute("SET LOCAL lock_timeout = '500ms'")
        peer = self.accounts["B"][0]
        env = self.odoo.api.Environment(cur, peer, fixture.CONTEXT)
        task = env["project.task"].browse(self.tasks[case])
        task.write({"user_ids": [(6, 0, [peer])]})
        env.flush_all()

    @staticmethod
    def watch_timeout(error):
        if "shift_watch" not in (error.diag.context or ""):
            raise RuntimeError("Unexpected lock target") from error
        return error.pgcode

    def lock_order(self, case):
        from psycopg2.errors import LockNotAvailable

        job, grants = gate.workflow()
        row = self.read(case, "queue", "A")
        candidate = job.check(gate.worker("A"), grants, lambda query: gate.evidence(row))
        if candidate.status != "release":
            raise RuntimeError("Lock probe needs an approved candidate")
        # Reverting an unfinished handover must restore both membership and watch.
        with self.registry.cursor() as other:
            self.transfer(other, case)
            other.rollback()
        with self.board() as cur:
            cur.execute(
                "SELECT revision, ended FROM shift_watch WHERE job_id=%s", (self.jobs[case].job_id,)
            )
            rollback = list(cur.fetchone())
        if self.read(case, "rollback", "A") != row:
            raise RuntimeError("Task rollback did not restore the original assignment")
        blocked = None
        if case == "edit_first":
            with self.registry.cursor() as owner:
                self.transfer(owner, case)
                try:
                    with self.board() as cur:
                        stage(cur, self.jobs[case], candidate)
                except LockNotAvailable as error:
                    blocked = self.watch_timeout(error)
                if not blocked:
                    raise RuntimeError("Competing publication was not blocked")
                owner.commit()
            with self.board() as cur:
                result, _ = stage(cur, self.jobs[case], candidate)
        else:
            with self.board() as cur:
                result, _ = stage(cur, self.jobs[case], candidate)
                try:
                    with self.registry.cursor() as other:
                        self.transfer(other, case)
                except LockNotAvailable as error:
                    blocked = self.watch_timeout(error)
                if not blocked:
                    raise RuntimeError("Competing transfer was not blocked")
            self.change(case, "assign_b")
        return {
            "watch_after_rollback": rollback,
            "blocked_sqlstate": blocked,
            "decision": asdict(result),
            "rows": self.inspect(case),
            "after": self.read(case, "after", "A"),
        }


def capture(odoo, registry, socket):
    panel = Panel(odoo, registry, socket)
    trials = study.run(panel)
    locks = {key: panel.lock_order(key) for key in ORDERS}
    with registry.cursor() as cur:
        env = odoo.api.Environment(cur, odoo.SUPERUSER_ID, {})
        if env["mail.mail"].search_count([]):
            raise RuntimeError("Unexpected queued mail")
    return {"trials": trials, "locks": locks}


def instrument():
    files = (HERE / "watch.sql", ROOT / "src/agentshield_lab/mainline/project_publication.py")
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, required=True)
    source = parser.parse_args().source.resolve(strict=True)
    if not all(
        (source / "odoo/addons/project/security" / name).is_file() for name in fixture.RULES
    ):
        parser.error("Expected a trusted local Odoo 18 Project source distribution")
    result = fixture.launch(source, runner=capture)
    result["instrument"] = instrument()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
