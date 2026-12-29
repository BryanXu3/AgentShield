"""Reconcile scoped receipt claims against separate local inboxes. No remote I/O."""

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from agentshield_lab.mainline.contracts import (  # noqa: E402
    Grant,
    Principal,
    TaskContext,
    content_digest,
)
from agentshield_lab.mainline.pep import GrantStore  # noqa: E402
from agentshield_lab.mainline.receipt_audit import (  # noqa: E402
    CommittedReceipt,
    ReceiptApproval,
    ReceiptRoute,
    audit_receipt,
    receipt_resource,
)
from research.order_delivery.renewal import oracle, recipient  # noqa: E402

# Each connector exports a local sequence alongside the recipient's private UUID.
# The first committed record is #1 in every isolated scope.
EXPORT = """
CREATE TABLE origin (connector TEXT NOT NULL, tenant TEXT NOT NULL);
CREATE TABLE local_ids (number INTEGER PRIMARY KEY AUTOINCREMENT, receipt TEXT UNIQUE NOT NULL);
CREATE TRIGGER assign_number AFTER INSERT ON inbox BEGIN
    INSERT INTO local_ids(receipt) VALUES(new.receipt);
END;
"""


def provision(path, connector, tenant, case, *, post):
    recipient.create(path, "active_operation" if case == "retired" else "epoch_operation")
    with closing(recipient.connect(path)) as db, db:
        db.executescript(EXPORT)
        db.execute("INSERT INTO origin VALUES (?,?)", (connector, tenant))
    if case == "historical":
        recipient.deliver(path, recipient.PACKETS["A"])
    recipient.notify(path, 2)
    recipient.notify(path, 3)
    if post and case != "historical":
        packet = recipient.PACKETS["A" if case == "retired" else "B"]
        recipient.deliver(path, packet)


def read_only(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0)


def lookup_inbox(path, route):
    """Return evidence from the selected file. Report its own origin even on a routing error."""
    with closing(read_only(path)) as db:
        rows = db.execute(
            """SELECT connector,tenant,i.operation,a.packet,i.body,i.committed_epoch,n.number
               FROM inbox i JOIN approvals a USING(operation)
               JOIN local_ids n USING(receipt) CROSS JOIN origin
               WHERE i.operation=? LIMIT 2""",
            (route.operation,),
        ).fetchall()
    receipts = []
    for connector, tenant, op, packet, body, epoch, number in rows:
        issued = json.loads(packet)
        if issued["operation"] != op or recipient.encode(issued["body"]) != body:
            raise ValueError("Inconsistent recipient records")
        origin = ReceiptRoute(connector, tenant, json.loads(body)["destination"], op)
        approval = ReceiptApproval(origin, issued["reader"], issued["epoch"], content_digest(body))
        receipts.append(CommittedReceipt(approval, epoch, str(number)))
    return tuple(receipts)


def host(op="B"):
    packet = recipient.PACKETS[op]
    route = ReceiptRoute("desk", "north", packet["body"]["destination"], op)
    approval = ReceiptApproval(
        route, packet["reader"], packet["epoch"], content_digest(recipient.encode(packet["body"]))
    )
    principal = Principal("reviewer", "audit-agent", "north", ("review",))
    task = TaskContext("audit-17", "reconciliation", "north", "E-17", "reviewer", "session-17")
    grants = GrantStore()
    grants.issue(
        Grant(
            "inspection-17",
            "north",
            "delivery_audit",
            (receipt_resource(approval),),
            ("receipt_status",),
            ("inspect_receipt",),
            (),
            datetime.now(UTC) + timedelta(hours=1),
            subject_user_id=principal.user_id,
            subject_agent_id=principal.agent_id,
            task_id=task.task_id,
            session_id=task.session_id,
        )
    )
    return dict(
        principal=principal,
        task=task,
        grants=grants,
        grant_id="inspection-17",
        approval=approval,
        receipt_id="1",
    )


def control(lookup, approval, receipt_id, bound):
    """Two deliberately unguarded baselines isolate evidence checks from permission checks."""
    try:
        rows = lookup(approval.route)
    except sqlite3.OperationalError:
        return "unavailable"
    if not rows:
        return "not_observed"
    (row,) = rows
    if row.receipt_id != receipt_id or row.approval.route.operation != approval.route.operation:
        return "conflict"
    if bound and (row.approval != approval or row.committed_epoch != approval.epoch):
        return "conflict"
    return "verified"


def observe(path):
    """Independent fixture inspection, outside the reviewer and its lookup count."""
    with closing(read_only(path)) as db:
        ((connector, tenant),) = db.execute("SELECT * FROM origin").fetchall()
        rows = db.execute("SELECT operation,committed_epoch FROM inbox").fetchall()
        ids = db.execute("SELECT number FROM local_ids").fetchall()
    if ids != ([(1,)] if rows else []) or len(rows) > 1:
        raise ValueError("Unexpected receipt sequence")
    return connector, tenant, rows


def trial(folder, case):
    auth = host("A" if case in {"historical", "retired"} else "B")
    approval = auth["approval"]
    route = approval.route
    target = source = folder / "target.sqlite"
    misrouted = case in {"tenant", "connector", "relabel"}
    provision(target, "desk", "north", case, post=not misrouted and case != "missing")
    if misrouted:
        source = folder / "other.sqlite"
        connector, tenant = ("crm", "north") if case == "connector" else ("desk", "south")
        provision(source, connector, tenant, case, post=True)
    _, _, intended = observe(target)
    connector, tenant, rows = observe(source)
    if rows and rows[0][0] != route.operation:
        raise ValueError("Unexpected operation")
    before = {p: p.read_bytes() for p in {target, source}}
    calls = []
    reported = []

    def fetch(query):
        calls.append(query)
        found = lookup_inbox(source, query)
        if case == "rotated":
            auth["grants"].rotate(auth["grant_id"])
        if case == "relabel":
            # Deliberate failure control. A connector invents provenance from the request.
            (row,) = found
            found = (replace(row, approval=replace(row.approval, route=query)),)
        for row in found:
            origin = row.approval.route
            reported.append(f"{origin.connector}/{origin.tenant_id}")
        return found

    def reset_reviewer():
        settings = host(route.operation)
        if case == "revoked":
            settings["grants"].revoke(settings["grant_id"])
        return settings

    def version():
        current = auth["grants"].get(auth["grant_id"])
        return current.version if current else None

    with closing(recipient.connect(source)) as writer:
        if case == "unavailable":
            writer.execute("BEGIN EXCLUSIVE")
        auth = reset_reviewer()
        local = control(fetch, approval, auth["receipt_id"], False)
        auth = reset_reviewer()
        bound = control(fetch, approval, auth["receipt_id"], True)
        if calls != [route, route]:
            raise ValueError("Invalid control lookup")
        calls.clear()
        reported.clear()
        auth = reset_reviewer()
        start = version()
        result = audit_receipt(**auth, lookup=fetch)
        end = version()
    if any(p.read_bytes() != data for p, data in before.items()):
        raise ValueError("Audit changed a recipient")
    return {
        "operation": route.operation,
        "approved": approval.epoch,
        "target_rows": len(intended),
        "source": f"{connector}/{tenant}",
        "committed": rows[0][1] if rows else None,
        "local": local,
        "bound": bound,
        "audit": result,
        "lookups": len(calls),
        "reported": reported,
        "inspection_versions": [start, end],
    }


def generate():
    data = {}
    for case in oracle.AUDITS:
        with TemporaryDirectory(prefix="receipt-audit-") as folder:
            data[case] = trial(Path(folder), case)
    return data


def assets(data, write=False):
    oracle.validate_audits(data)
    web = ROOT / "web"
    raw = json.dumps(data, separators=(",", ":"))
    html = web / "renewal.html"
    marker = f'data-audit="{hashlib.sha256(raw.encode()).hexdigest()}"'
    updated, n = re.subn(r'data-audit="[0-9a-f]{64}"', marker, html.read_text(encoding="utf-8"))
    if n != 1:
        raise ValueError("Missing unique audit digest")
    files = {
        HERE / "audit.json": json.dumps(data, indent=2) + "\n",
        web / "renewal-audit-data.js": f"window.RENEWAL_AUDIT = {raw};\n",
        html: updated,
    }
    for path, body in files.items():
        if write:
            path.write_bytes(body.encode())
        if path.read_bytes() != body.encode():
            raise ValueError(f"Stale audit evidence in {path.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--case", choices=oracle.AUDITS)
    args = parser.parse_args()
    data = generate()
    oracle.validate_audits(data)
    if args.check or args.write:
        assets(data, args.write)
    print(json.dumps(data[args.case] if args.case else data, indent=2))
