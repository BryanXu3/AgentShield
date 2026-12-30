"""Compare a connector-based audit to a direct, independent inbox observation."""

import argparse
import hashlib
import json
import re
import sys
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from agentshield_lab.mainline import receipt_witness as witness  # noqa: E402
from agentshield_lab.mainline.receipt_audit import audit_receipt  # noqa: E402
from research.order_delivery.renewal import audit, recipient  # noqa: E402
from research.order_delivery.witness import oracle  # noqa: E402


def observe(path):
    """Read physical inventory using neither verification path nor the connector projection."""
    with closing(audit.read_only(path)) as db:
        ((connector, tenant),) = db.execute("SELECT connector,tenant FROM origin").fetchall()
        if connector != "desk":
            raise ValueError("Unexpected system")
        rows = db.execute(
            """SELECT operation,committed_epoch,number FROM inbox
               JOIN local_ids USING(receipt) ORDER BY number"""
        ).fetchall()
        if len(rows) != db.execute("SELECT COUNT(*) FROM inbox").fetchone()[0]:
            raise ValueError("Incomplete local sequence")
    return tenant, [list(row) for row in rows]


def provision(folder, case):
    """Keep the intended North inbox fixed, even when the host is misconfigured."""
    north = folder / "north.sqlite"
    reports = folder / "reports.sqlite"
    selected = north
    if case == "renumber":
        audit.provision(north, "desk", "north", "historical", post=True)
        recipient.deliver(north, recipient.PACKETS["B"])
    else:
        absent = case in {"relabel", "empty", "alias", "domain", "misroute", "shadow"}
        audit.provision(north, "desk", "north", case, post=not absent)
    if case in {"relabel", "twins", "renumber", "foreign", "alias", "domain", "misroute", "shadow"}:
        audit.provision(reports, "desk", "south", case, post=True)
    elif case == "lost":
        audit.provision(reports, "desk", "north", case, post=False)
    else:
        copyfile(north, reports)
    if case == "alias":
        selected = folder / "alias.sqlite"
        selected.hardlink_to(reports)
    elif case in {"misroute", "shadow"}:
        selected = folder / "south_copy.sqlite"
        copyfile(reports, selected)
        if case == "shadow":
            # The host trusts an incorrectly labelled copy. The intended inbox remains empty.
            with closing(recipient.connect(selected)) as db, db:
                db.execute("UPDATE origin SET tenant='north'")
    return north, reports, selected


@contextmanager
def authority(case, operation):
    """Rotate only after the first grant read, immediately before the disclosure check."""
    settings = audit.host(operation)
    store = settings["grants"]
    grant_id = settings["grant_id"]
    if case == "revoked":
        store.revoke(grant_id)
    versions = []
    get = store.get

    def current(key):
        if case == "rotated" and len(versions) == 1:
            store.rotate(grant_id)
        grant = get(key)
        versions.append(grant.version if grant else None)
        return grant

    with patch.object(store, "get", current):
        yield settings, versions


def trial(folder, case):
    north, reports, selected = provision(folder, case)
    operation = "A" if case in {"historical", "retired"} else "B"
    approval = audit.host(operation)["approval"]
    binding = witness.InboxBinding(
        approval,
        witness.LocalStore(reports, "reporting"),
        witness.LocalStore(selected, "reporting" if case == "domain" else "recipient"),
    )
    register = witness.RecipientRegister(binding)
    intended, rows = observe(north)
    source, _ = observe(reports)
    selected_origin, _ = observe(selected)
    if intended != "north":
        raise ValueError("Missing North inbox")

    def fetch(route):
        found = audit.lookup_inbox(reports, route)
        if source == "south" and case != "foreign":
            (row,) = found
            return (replace(row, approval=replace(row.approval, route=route)),)
        return found

    def files():
        return {p.name: p.read_bytes() for p in folder.iterdir()}

    before = files()
    # The incoming claim already exists before reconciliation. Capturing it here is
    # setup, outside either measurement. It cannot nominate the evidence provider.
    (claim,) = fetch(approval.route) or (None,)
    with closing(recipient.connect(north)) as writer:
        if case == "locked":
            writer.execute("BEGIN EXCLUSIVE")
        with (
            authority(case, operation) as (settings, baseline_checks),
            patch.object(audit, "lookup_inbox", wraps=audit.lookup_inbox) as original,
        ):
            baseline = audit_receipt(**settings, lookup=fetch)
        with (
            authority(case, operation) as (settings, checks),
            patch.object(audit, "lookup_inbox", wraps=audit.lookup_inbox) as connector,
            patch.object(witness, "_read_only", wraps=witness._read_only) as reader,
        ):
            settings.pop("receipt_id")
            review = register.review(**settings, claim=claim)
        if checks != baseline_checks or reader.call_count > 1:
            raise ValueError("Unexpected authorization or lookup schedule")
        if reader.called:
            reader.assert_called_once_with(selected.resolve())
    if before != files():
        raise ValueError("A review changed the fixtures")
    registered = "target" if selected == north else selected.stem
    return {
        "operation": operation,
        "approval_epoch": approval.epoch,
        "source": source,
        "reported": [claim.approval.route.tenant_id, int(claim.receipt_id)] if claim else None,
        "north": rows,
        "registered": registered,
        "registered_origin": selected_origin,
        "same_domain": binding.reports.domain == binding.recipient.domain,
        "baseline": {"result": baseline, "connector_reads": original.call_count},
        "review": {
            "claim": review.claim,
            "target": review.target,
            "connector_reads": connector.call_count,
            "inbox_reads": reader.call_count,
        },
        "inspection_versions": checks,
    }


def run_case(case):
    with TemporaryDirectory(prefix="inbox-witness-") as folder:
        row = trial(Path(folder), case)
    oracle.validate_case(case, row)
    return row


def generate():
    return {case: run_case(case) for case in oracle.EXPECTED}


def assets(data, write=False):
    oracle.validate(data)
    raw = json.dumps(data, separators=(",", ":"))
    web = ROOT / "web"
    html = web / "witness.html"
    marker = f'data-snapshot="{hashlib.sha256(raw.encode()).hexdigest()}"'
    updated, n = re.subn(r'data-snapshot="[0-9a-f]{64}"', marker, html.read_text(encoding="utf-8"))
    if n != 1:
        raise ValueError("Missing unique snapshot digest")
    files = {
        HERE / "results.json": json.dumps(data, indent=2) + "\n",
        web / "witness-data.js": f"window.INBOX_WITNESS = {raw};\n",
        html: updated,
    }
    for path, body in files.items():
        if write:
            path.write_bytes(body.encode())
        if path.read_bytes() != body.encode():
            raise ValueError(f"Stale evidence in {path.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--case", choices=oracle.EXPECTED)
    args = parser.parse_args()
    data = run_case(args.case) if args.case else generate()
    if args.check or args.write:
        assets(data, args.write)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
