"""Run the fixed synthetic study. No external database, account or task input is accepted."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from contextlib import closing, contextmanager
from dataclasses import astuple
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from agentshield_lab.mainline.project_publication import BoardBinding  # noqa: E402
from research.project_gate import native as fixture  # noqa: E402
from research.project_gate import study as gate  # noqa: E402
from research.project_gate.continuity import native as earlier  # noqa: E402
from research.project_gate.continuity.study import PLANS  # noqa: E402
from research.project_gate.joint import board, probes, study  # noqa: E402
from research.project_gate.joint.study import EXTERNAL, LOCAL  # noqa: E402

HOST = "permit_issuer"
WRITER = "board_writer"


def instrument():
    files = [
        HERE / file
        for file in (
            "authority.sql",
            "board.sql",
            "board.py",
            "native.py",
            "study.py",
            "probes.py",
            "../continuity/watch.sql",
            "../continuity/observations.json",
            "../grant/board.py",
            "../native.py",
            "../study.py",
            "../continuity/native.py",
            "../continuity/study.py",
        )
    ]
    files.extend(
        ROOT / "src/agentshield_lab/mainline" / file
        for file in ("project_publication.py", "project_gate.py")
    )
    return {
        str(file.resolve().relative_to(ROOT)): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in files
    }


class Panel(earlier.Panel):
    """One distinct Odoo task per schedule. A new cluster per capture."""

    def __init__(self, odoo, registry, socket):
        if LOCAL != fixture.DB:
            raise RuntimeError("Unexpected Project database")
        self.odoo, self.registry, self.socket = odoo, registry, str(socket)
        fixture.Session.__init__(self, odoo, registry, (*PLANS, *study.PROBES, *study.PULL))
        self.jobs, self.registered = {}, {}
        self.handles = {}
        self.setup()

    def connect(self, database=LOCAL, user=WRITER):
        import psycopg2

        connection = psycopg2.connect(
            dbname=database,
            user=user,
            host=self.socket,
            options="-c lock_timeout=10000 -c statement_timeout=14000",
        )
        connection.set_session(isolation_level="READ COMMITTED")
        return connection

    @contextmanager
    def tx(self, database=LOCAL, user=WRITER):
        with closing(self.connect(database, user)) as con, con, con.cursor() as cur:
            yield cur

    def setup(self):
        admin = ("-h", self.socket, "-U", "lab_owner")
        for role in (WRITER, HOST):
            subprocess.run(["createuser", *admin, "-D", "-S", "-R", role], check=True)
        subprocess.run(["createdb", *admin, "-O", HOST, EXTERNAL], check=True)
        with self.tx(user=fixture.USER) as cur:
            cur.execute((HERE.parent / "continuity/watch.sql").read_text())
            cur.execute((HERE / "board.sql").read_text())
            for number, (case, task) in enumerate(self.tasks.items(), 1):
                binding = BoardBinding(
                    number, task, self.accounts["A"][0], self.projects["lab"], "board-a"
                )
                self.jobs[case] = binding
                self.registered[case] = board.registered(gate.workflow()[0], binding)
                cur.execute(
                    """INSERT INTO shift_watch(job_id, task_id, actor_id, project_id, recipient)
                       VALUES (%s,%s,%s,%s,%s)""",
                    binding.parameters(),
                )
        for db in (LOCAL, EXTERNAL):
            with self.tx(db, "lab_owner") as cur:
                cur.execute("CREATE SCHEMA posting AUTHORIZATION permit_issuer")
            with self.tx(db, HOST) as cur:
                cur.execute((HERE / "authority.sql").read_text())
                for case, binding in self.jobs.items():
                    permit = board.permission(self.registered[case])
                    cur.execute(
                        "INSERT INTO posting.permit VALUES (" + ",".join(["%s"] * 15) + ")",
                        (*binding.parameters()[:4], *astuple(permit)),
                    )

    def boundaries(self):
        stores = {}
        for db in (LOCAL, EXTERNAL):
            with self.tx(db) as cur:
                cur.execute(
                    """SELECT current_database(), current_setting('transaction_isolation'),
                           pg_get_userbyid(relowner), current_user,
                           has_table_privilege('posting.permit','UPDATE,INSERT,DELETE,TRUNCATE'),
                           has_any_column_privilege('posting.permit','UPDATE')
                       FROM pg_class WHERE oid='posting.permit'::regclass"""
                )
                name, isolation, owner, writer, table_write, column_write = cur.fetchone()
                if name != db or owner != HOST or writer != WRITER or table_write or column_write:
                    raise RuntimeError("The board must not issue its own permits")
                stores[name] = {
                    "isolation": isolation,
                    "owner": owner,
                    "writer": writer,
                    "can_change_permits": table_write or column_write,
                }
        return stores

    def permit(self, case, db):
        with self.tx(db) as cur:
            return board.observe(cur, self.jobs[case])

    def change_permit(self, cur, case, active):
        cur.execute(
            """UPDATE posting.permit SET active=%s WHERE job_id=%s AND active<>%s
               RETURNING version,active""",
            (active, self.jobs[case].job_id, active),
        )
        if cur.rowcount != 1:
            raise RuntimeError("Expected one authorization transition")
        return list(cur.fetchone())

    def transition(self, case, db, active):
        with self.tx(db, HOST) as cur:
            update = self.change_permit(cur, case, active)
        permit = self.permit(case, db)
        if [permit.version, permit.active] != update:
            raise RuntimeError("The permission transition was not committed")
        return update

    @staticmethod
    def read_rows(cur, job_id, arm):
        cur.execute("SELECT * FROM summary_post WHERE job_id=%s AND arm=%s", (job_id, arm))
        rows = []
        for method, job, grant, version, recipient, state, due in cur.fetchall():
            rows.append(
                {
                    "arm": method,
                    "job": job,
                    "grant": grant,
                    "version": version,
                    "recipient": recipient,
                    "fields": {"state": state, "date_deadline": str(due)},
                }
            )
        return rows

    def rows(self, case, arm="joint"):
        with self.tx(user=fixture.USER) as cur:
            return self.read_rows(cur, self.jobs[case].job_id, arm)

    def committed(self, case, arm="joint"):
        """Inspect between controlled barriers. The runner keeps other transactions paused."""
        db = LOCAL if arm == "joint" else EXTERNAL
        grant = self.permit(case, db)
        binding = self.jobs[case]
        with self.tx(user=fixture.USER) as cur:
            cur.execute(
                """SELECT revision, ended, t.date_deadline, t.state, t.project_id,
                     ARRAY(SELECT user_id FROM project_task_user_rel WHERE task_id=t.id)
                   FROM project_task t JOIN shift_watch w ON w.task_id=t.id
                   WHERE w.job_id=%s""",
                (binding.job_id,),
            )
            rev, ended, due, state, project, users = cur.fetchone()
            return {
                "permit": [grant.version, grant.active],
                "watch": [rev, ended],
                "assignees": sorted(self.actors[uid] for uid in users),
                "state": state,
                "date_deadline": str(due),
                "project": self.sites[project],
                "rows": self.read_rows(cur, binding.job_id, arm),
            }

    def inventory(self):
        with self.tx(user=fixture.USER) as cur:
            cur.execute("SELECT * FROM pickup")
            if [d.name for d in cur.description] != ["handle"]:
                raise RuntimeError("Unexpected pickup columns")
            ids = [value for (value,) in cur.fetchall()]
            if len(ids) != len(self.handles) or set(ids) != set(self.handles):
                raise RuntimeError("Unexpected or missing retrieval handles")
            cur.execute("SELECT arm, job_id FROM summary_post ORDER BY arm, job_id")
            posts = [list(pair) for pair in cur.fetchall()]
            cur.execute("SELECT job_id FROM shift_board ORDER BY job_id")
            original = [key for (key,) in cur.fetchall()]
            return {
                "posts": posts,
                "legacy": original,
                "pickup_columns": ["handle"],
                "pickup_count": len(ids),
            }


def capture(odoo, registry, socket):
    panel = Panel(odoo, registry, socket)
    result = {
        "databases": panel.boundaries(),
        "trials": {case: study.trial(panel, case, plan) for case, plan in PLANS.items()},
        "probes": {case: probes.run(panel, case) for case in study.PROBES},
        "pull": {case: probes.pull(panel, case) for case in study.PULL},
        "inventory": panel.inventory(),
    }
    with registry.cursor() as cur:
        env = odoo.api.Environment(cur, odoo.SUPERUSER_ID, {})
        if env["mail.mail"].search_count([]):
            raise RuntimeError("Unexpected queued mail")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", required=True, type=Path, help="Local trusted Odoo 18 source")
    source = parser.parse_args().source.resolve(strict=True)
    if os.geteuid() == 0 or not all(
        (source / "odoo/addons/project/security" / name).is_file() for name in fixture.RULES
    ):
        parser.error("Use trusted Odoo 18 Project sources as an ordinary user")
    result = fixture.launch(source, runner=capture)
    result["instrument"] = instrument()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
