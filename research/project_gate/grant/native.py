"""Capture fixed synthetic host-grant schedules in a private, socket-only PostgreSQL cluster."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import asdict, astuple, replace
from itertools import count
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from research.project_gate.grant import board, fixture  # noqa: E402

CASES = (
    "between",
    "lag",
    "synced",
    "regrant",
    "stable",
    "after",
    "subject",
    "scope",
    "missing",
    "mirror_missing",
)
METHODS = ("remote", "mirror", "authority")
# (first statement, competing statement, end of first transaction)
WAITS = {
    "board_first": ("publish", "withdraw", "commit"),
    "revoke_first": ("withdraw", "publish", "commit"),
    "board_rollback": ("publish", "withdraw", "rollback"),
    "revoke_rollback": ("withdraw", "publish", "rollback"),
    "duplicate": ("publish", "publish", "commit"),
}
USER = "grant_writer"
DATABASE = "grant_lab"


@contextmanager
def private_cluster():
    """Do not inherit a database address, credentials or service file from the host."""
    if os.geteuid() == 0:
        raise RuntimeError("Run the disposable cluster as an ordinary account")
    with tempfile.TemporaryDirectory(prefix="grant-") as temp:
        folder = Path(temp).resolve()
        if len(os.fsencode(folder)) > 82:
            raise ValueError("Use a shorter TMPDIR for the private socket")
        for key in list(os.environ):
            if key.startswith("PG"):
                del os.environ[key]
        os.environ["HOME"] = str(folder)

        def command(*args):
            subprocess.run(args, check=True, stdout=subprocess.DEVNULL)

        db = folder / "db"
        command("initdb", "-D", db, "-A", "trust", "-U", "lab_owner", "--locale=C", "-E", "UTF8")
        options = f"-h '' -k {shlex.quote(str(folder))}"
        command("pg_ctl", "-D", db, "-l", folder / "pg.log", "-o", options, "-w", "start")
        try:
            command("createuser", "-h", folder, "-U", "lab_owner", "-D", "-S", "-R", USER)
            command("createdb", "-h", folder, "-U", "lab_owner", "-O", USER, DATABASE)
            yield str(folder)
        finally:
            command("pg_ctl", "-D", db, "-m", "fast", "-w", "stop")


def permission(value):
    return asdict(value) if value else None


def mutate(cur, active):
    cur.execute(
        f"UPDATE host_grant SET active=%s WHERE active<>%s RETURNING {board.COLUMNS}",
        (active, active),
    )
    if cur.rowcount != 1:
        raise RuntimeError("Expected one grant transition")
    return asdict(board.Permission(*cur.fetchone()))


def inventory(cur):
    """Inspector only. Read every row, including any stray keys or unexpected columns."""
    cur.execute("SELECT * FROM host_grant")
    grants = cur.fetchall()
    if len(grants) > 1:
        raise RuntimeError("Unexpected grant registrations")
    cur.execute("SELECT * FROM grant_board ORDER BY job_id")
    rows = []
    for key, grant, version, recipient, state, due in cur.fetchall():
        rows.append(
            {
                "job_id": key,
                "grant_id": grant,
                "version": version,
                "recipient": recipient,
                "fields": {"state": state, "date_deadline": str(due)},
            }
        )
    return {"authority": asdict(board.Permission(*grants[0])) if grants else None, "rows": rows}


class Trial:
    def __init__(self, socket, number, job, case):
        self.socket, self.schema, self.job = socket, f"trial_{number}", job
        grant = job.original
        if case == "subject":
            grant = replace(grant, actor="B")
        if case == "scope":
            grant = replace(grant, recipient="board-b")
        with self.transaction() as cur:
            cur.execute(f"CREATE SCHEMA {self.schema}")
            cur.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
            if case != "missing":
                cur.execute(
                    "INSERT INTO host_grant VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    astuple(grant),
                )
        if case != "mirror_missing":
            self.refresh()

    def connect(self):
        import psycopg2

        connection = psycopg2.connect(
            dbname=DATABASE,
            user=USER,
            host=self.socket,
            options=f"-c search_path={self.schema} -c lock_timeout=8000 -c statement_timeout=10000",
        )
        connection.set_session(isolation_level="READ COMMITTED")
        return connection

    @contextmanager
    def transaction(self):
        with closing(self.connect()) as connection, connection, connection.cursor() as cur:
            yield cur

    def refresh(self):
        with self.transaction() as cur:
            cur.execute("DELETE FROM grant_mirror")
            cur.execute("INSERT INTO grant_mirror SELECT * FROM host_grant")

    def inspect(self):
        with self.transaction() as cur:
            return inventory(cur)

    def remote(self):
        # Separate transaction models an external answer, with no lock held by the board.
        with self.transaction() as cur:
            return board.observe(cur, self.job, board.READ)

    def attempt(self, cur, method="authority", checked=None):
        if method == "authority":
            result, seen = board.stage(cur, self.job)
        else:
            seen = checked if method == "remote" else board.observe(cur, self.job, board.MIRROR)
            result = board.stage_observed(cur, self.job, seen)
        return {"seen": permission(seen), **asdict(result)}

    def primary(self, case, method):
        transitions = []

        def change(phase, active=False):
            with self.transaction() as cur:
                grant = mutate(cur, active)
            if self.inspect()["authority"] != grant:
                raise RuntimeError("Grant change was not committed")
            transitions.append({"phase": phase, "grant": grant})

        if case in ("lag", "synced", "regrant"):
            change("before_check")
        if case == "regrant":
            change("before_check", True)
        if case in ("synced", "regrant"):
            self.refresh()
        checked = self.remote() if method == "remote" else None
        if case == "between":
            change("before_board")
        with self.transaction() as cur:
            attempt = self.attempt(cur, method, checked)
            outside = self.inspect()
        committed = self.inspect()
        if case == "after":
            if not committed["rows"]:
                raise RuntimeError("Post-commit withdrawal requires a saved summary")
            change("after_board")
        return {
            "changes": transitions,
            "attempt": attempt,
            "outside": outside,
            "committed": committed,
            "final": self.inspect(),
        }

    def open_control(self, method):
        # An INSERT has executed, but the board transaction remains open.
        checked = self.remote() if method == "remote" else None
        with self.transaction() as writer:
            attempt = self.attempt(writer, method, checked)
            staged = inventory(writer)["rows"]
            before = self.inspect()
            with self.transaction() as other:
                mutate(other, False)
            between = self.inspect()
        return {
            "attempt": attempt,
            "staged": staged,
            "during": before,
            "between": between,
            "final": self.inspect(),
        }

    def observe_wait(self, owner, waiter):
        """Poll for database evidence of the competing operation. Never guess from a sleep."""
        deadline = time.monotonic() + 5
        with closing(self.connect()) as connection, connection.cursor() as cur:
            connection.autocommit = True
            while time.monotonic() < deadline:
                cur.execute(
                    """SELECT wait_event_type, pg_blocking_pids(pid),
                              (SELECT count(DISTINCT pid) FROM pg_locks
                               WHERE pid IN (%s,%s) AND relation='host_grant'::regclass
                                 AND locktype='relation' AND granted)
                       FROM pg_stat_activity WHERE pid=%s""",
                    (owner, waiter, waiter),
                )
                row = cur.fetchone()
                if row == ("Lock", [owner], 2):
                    return {"wait_type": row[0], "blocked_by_holder": True, "grant_locks": row[2]}
                time.sleep(0.005)
        raise RuntimeError("The expected grant conflict was not observed")

    def act(self, cur, action):
        if action == "withdraw":
            return {"action": action, "changed": mutate(cur, False)}
        return {"action": action, **self.attempt(cur), "staged": inventory(cur)["rows"]}

    def overlap(self, first, second, end):
        # Different connections. Only the waiting statement runs in the background.
        # The inspector cannot see either party's uncommitted data.
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            closing(self.connect()) as owner,
            closing(self.connect()) as waiter,
            owner.cursor() as a,
            waiter.cursor() as b,
        ):
            holder = self.act(a, first)
            future = pool.submit(self.act, b, second)
            try:
                blocked = self.observe_wait(owner.get_backend_pid(), waiter.get_backend_pid())
                during = self.inspect()
            finally:
                if end == "commit":
                    owner.commit()
                else:
                    owner.rollback()
            contender = future.result(timeout=10)
            between = self.inspect()
            waiter.commit()
        completed = self.inspect()
        retry = None
        if first == "publish" and second == "withdraw":
            with self.transaction() as cur:
                retry = self.attempt(cur)
        return {
            "holder": {**holder, "end": end},
            "waiter": contender,
            "blocked": blocked,
            "during": during,
            "between": between,
            "completed": completed,
            "retry": retry,
            "final": self.inspect(),
        }


def capture(socket):
    numbers = count(1)
    job = fixture.approved()

    def fresh(case):
        return Trial(socket, next(numbers), job, case)

    trials = {
        case: {method: fresh(case).primary(case, method) for method in METHODS} for case in CASES
    }
    probes = {key: fresh(key).overlap(*plan) for key, plan in WAITS.items()}
    for method in ("remote", "mirror"):
        probes[method + "_open"] = fresh(method).open_control(method)
    with fresh("build").transaction() as cur:
        cur.execute("SHOW server_version")
        version = cur.fetchone()[0]
        cur.execute("SHOW transaction_isolation")
        isolation = cur.fetchone()[0]
    return {
        "postgres": version,
        "isolation": isolation,
        "instrument": fixture.instrument(),
        "approval": asdict(job),
        "trials": trials,
        "probes": probes,
    }


def main():
    argparse.ArgumentParser(description=__doc__, allow_abbrev=False).parse_args()
    with private_cluster() as socket:
        result = capture(socket)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
