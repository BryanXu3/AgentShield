"""Run only the fixed synthetic Odoo Project study in an empty Unix-socket cluster.

The cluster bootstrap and in-process XML-RPC transport are adapted from BryanXu3/AccessRisk,
research/odoo_sales/native.py (MIT, see AccessRisk-LICENSE). No sibling checkout is required.
"""

import argparse
import hashlib
import json
import os
import secrets
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from xmlrpc import client as xml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from research.project_gate import study  # noqa: E402

DB = "project_gate"
USER = "project_user"
CONTEXT = {
    "tracking_disable": True,
    "mail_create_nosubscribe": True,
    "mail_notify_force_send": False,
    "mail_auto_subscribe_no_notify": True,
    "no_reset_password": True,
}
FIELDS = ["project_id", "user_ids", "state", "date_deadline"]
RULES = ("project_security.xml", "ir.model.access.csv", "ir.model.access.xml")


class Denied(Exception):
    """Only an Odoo AccessError on the designated task read counts as native denial."""


def rpc(client, service, method, *args):
    request = xml.dumps(args, methodname=method)
    response = client.post("/xmlrpc/2/" + service, data=request, content_type="text/xml")
    if response.status_code != 200:
        raise RuntimeError("Unexpected Odoo transport failure")
    try:
        return xml.loads(response.data)[0][0]
    except xml.Fault as error:
        if service == "object" and args[4] == "read" and error.faultCode == 4:
            raise Denied from None
        raise RuntimeError(f"Odoo {method} fault {error.faultCode}") from None


def seed(odoo, registry, cases):
    """Fixture administration ends before the ordinary XML-RPC sessions start."""
    accounts, projects, tasks = {}, {}, {}
    with registry.cursor() as cursor:
        env = odoo.api.Environment(cursor, odoo.SUPERUSER_ID, CONTEXT)
        member = env.ref("project.group_project_user")
        manager = env.ref("project.group_project_manager")
        for label in ("A", "B"):
            password = secrets.token_urlsafe(24)
            user = env["res.users"].create(
                {
                    "name": "Worker " + label,
                    "login": label,
                    "password": password,
                    "groups_id": [(6, 0, [member.id, env.ref("base.group_user").id])],
                }
            )
            if user.share or member not in user.groups_id or manager in user.groups_id:
                raise RuntimeError("Expected ordinary internal Project users")
            accounts[label] = user.id, password
        for project in ("lab", "packing", "restricted"):
            visibility = "followers" if project == "restricted" else "employees"
            record = env["project.project"].create(
                {
                    "name": project,
                    "privacy_visibility": visibility,
                    "user_id": accounts["B"][0],
                }
            )
            if project == "restricted":
                # B is the authorized coordinator on this followers-only project.
                peer = env["res.users"].browse(accounts["B"][0])
                record.message_subscribe(
                    partner_ids=[peer.partner_id.id], subtype_ids=[env.ref("mail.mt_note").id]
                )
            if record.privacy_visibility != visibility:
                raise RuntimeError("Unexpected project visibility")
            projects[project] = record.id
        for case in cases:
            task = env["project.task"].create(
                {
                    "name": "Inspection " + case,
                    "project_id": projects["lab"],
                    "user_ids": [(6, 0, [accounts["A"][0]])],
                    "date_deadline": "2031-04-08 08:00:00",
                }
            )
            tasks[case] = task.id
        if len(set(tasks.values())) != len(tasks):
            raise RuntimeError("Each schedule needs its own isolated task")
        cursor.commit()
    return accounts, projects, tasks


class Session:
    def __init__(self, odoo, registry, cases=study.PLANS):
        from werkzeug.test import Client

        self.accounts, self.projects, self.tasks = seed(odoo, registry, cases)
        self.actors = {uid: code for code, (uid, _) in self.accounts.items()}
        self.sites = {uid: code for code, uid in self.projects.items()}
        self.clients = {k: Client(odoo.http.root, use_cookies=False) for k in self.accounts}
        for actor in self.accounts:
            self.authenticate(actor)

    def authenticate(self, label):
        uid, password = self.accounts[label]
        actual = rpc(self.clients[label], "common", "authenticate", DB, label, password, {})
        if type(actual) is not int or actual != uid:
            raise RuntimeError("Odoo authentication did not match the assigned account")
        return self.actors[actual]

    def execute(self, actor, method, args):
        uid, password = self.accounts[actor]
        return rpc(
            self.clients[actor],
            "object",
            "execute_kw",
            DB,
            uid,
            password,
            "project.task",
            method,
            args,
            {"context": CONTEXT},
        )

    def change(self, case, step):
        a, b = (self.accounts[worker][0] for worker in ("A", "B"))
        updates = {
            "assign_b": {"user_ids": [(6, 0, [b])]},
            "assign_a": {"user_ids": [(6, 0, [a])]},
            "add_b": {"user_ids": [(6, 0, [a, b])]},
            "move": {"project_id": self.projects["packing"]},
            "restore": {"project_id": self.projects["lab"]},
            "cancel": {"state": "1_canceled"},
            "reopen": {"state": "01_in_progress"},
            "restrict": {
                "user_ids": [(6, 0, [b])],
                "project_id": self.projects["restricted"],
            },
            "postpone": {"date_deadline": "2031-04-09 08:00:00"},
            "request_changes": {"state": "02_changes_requested"},
        }
        if self.execute("B", "write", [[self.tasks[case]], updates[step]]) is not True:
            raise RuntimeError("Project edit failed")

    def read(self, case, stage, actor):
        task_id = self.tasks[case]
        try:
            rows = self.execute(actor, "read", [[task_id], FIELDS])
        except Denied:
            return {"actor": actor, "access": "denied"}
        (row,) = rows
        if (
            row.keys() != {"id", *FIELDS}
            or type(row["id"]) is not int
            or row["id"] != task_id
            or type(row["user_ids"]) is not list
            or any(type(uid) is not int for uid in row["user_ids"])
            or type(row["project_id"]) is not list
            or type(row["project_id"][0]) is not int
        ):
            raise RuntimeError(f"Unexpected identity or projection at {stage}")
        return {
            "actor": actor,
            "access": "read",
            "task": "Q-17",
            "project": self.sites[row["project_id"][0]],
            "assignees": sorted(self.actors[uid] for uid in row["user_ids"]),
            "state": row["state"],
            "date_deadline": row["date_deadline"],
        }

    def verify_private(self, odoo, registry):
        # Independent inventory only. No privileged result reaches either the gateway or board.
        with registry.cursor() as cursor:
            env = odoo.api.Environment(cursor, odoo.SUPERUSER_ID, {})
            if env["mail.mail"].search_count([]):
                raise RuntimeError("Expected an empty mail queue")
            task = env["project.task"].browse(self.tasks["private"])
            if (
                task.project_id.id != self.projects["restricted"]
                or task.user_ids.ids != [self.accounts["B"][0]]
                or task.project_id.privacy_visibility != "followers"
            ):
                raise RuntimeError("Expected an existing reassigned private task")


def trial(source, socket, home, runner=None):
    sys.path.insert(0, str(source))
    import odoo
    from odoo.service.server import load_server_wide_modules

    odoo.tools.config.parse_config(
        [
            "-d",
            DB,
            "-r",
            USER,
            "--db_host",
            str(socket),
            "--data-dir",
            str(home),
            "--no-http",
            "--log-level=error",
            f"--db-filter=^{DB}$",
        ]
    )
    odoo.netsvc.init_logger()
    load_server_wide_modules()
    registry = odoo.modules.registry.Registry(DB)
    try:
        if runner is None:
            panel = Session(odoo, registry)
            results = study.run(panel)
            panel.verify_private(odoo, registry)
        else:
            results = runner(odoo, registry, socket)
        security = source / "odoo/addons/project/security"
        return {
            "source": {
                "odoo": odoo.release.version,
                "postgres": subprocess.check_output(["postgres", "-V"], text=True).strip(),
                "security_sha256": {
                    name: hashlib.sha256((security / name).read_bytes()).hexdigest()
                    for name in RULES
                },
            },
            "cases": results,
        }
    finally:
        odoo.sql_db.close_all()


def launch(source, *, runner=None):
    # Trust is confined to a new mode-0700 temporary directory. No TCP listener.
    with tempfile.TemporaryDirectory(prefix="gate-", dir=os.environ.get("TMPDIR", "/tmp")) as tmp:
        folder = Path(tmp).resolve()
        if len(os.fsencode(folder)) > 82:
            raise ValueError("Use a shorter TMPDIR for the private PostgreSQL socket")
        home = folder / "home"
        home.mkdir()
        os.environ.update(HOME=str(home), ODOO_RC=str(home / ".odoorc"))
        for key in list(os.environ):
            if key.startswith("PG") or key in ("PYTHONPATH", "OPENERP_SERVER"):
                del os.environ[key]

        def command(*args, cwd=None):
            subprocess.run(args, cwd=cwd, check=True, stdout=subprocess.DEVNULL)

        db = folder / "db"
        command("initdb", "-D", db, "-A", "trust", "-U", "lab_owner", "--locale=C", "-E", "UTF8")
        options = f"-h '' -k {shlex.quote(str(folder))}"
        command("pg_ctl", "-D", db, "-l", folder / "pg.log", "-o", options, "-w", "start")
        try:
            command("createuser", "-h", folder, "-U", "lab_owner", "-D", "-S", "-R", USER)
            command("createdb", "-h", folder, "-U", "lab_owner", "-O", USER, DB)
            command(
                sys.executable,
                "-sB",
                "-m",
                "odoo",
                "-d",
                DB,
                "-r",
                USER,
                "--db_host",
                folder,
                "--data-dir",
                home,
                "--no-http",
                "--stop-after-init",
                "--without-demo=all",
                "-i",
                "project",
                "--log-level=error",
                cwd=source,
            )
            return trial(source, folder, home, runner)
        finally:
            command("pg_ctl", "-D", db, "-m", "fast", "-w", "stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, required=True, help="Trusted Odoo 18 source release")
    source = parser.parse_args().source.resolve(strict=True)
    if not all((source / "odoo/addons/project/security" / name).is_file() for name in RULES):
        parser.error("Expected the Odoo source distribution with Project")
    print(json.dumps(launch(source), indent=2))


if __name__ == "__main__":
    main()
