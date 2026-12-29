"""Replay two approvals in fresh SQLite inboxes. Output only operation aliases and outcomes."""

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from contextlib import closing
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from research.order_delivery.renewal import oracle, recipient  # noqa: E402


def observe(path, step, result, receipt, known):
    """Read committed rows through another connection and correlate the opaque receipt."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        ((epoch,),) = db.execute("SELECT epoch FROM gate").fetchall()
        rows = db.execute("SELECT * FROM inbox ORDER BY rowid").fetchall()
    for op, body, token, issued in rows:
        if body != recipient.encode(recipient.BODY) or issued not in (1, 3):
            raise ValueError("Unexpected committed content")
        if known.setdefault(op, (token, issued)) != (token, issued):
            raise ValueError("Receipt or commit changed")
    if set(known) != {row[0] for row in rows}:
        raise ValueError("Missing historical receipt")
    owner = None
    if result in ("inserted", "existing"):
        (owner,) = [op for op, (token, _) in known.items() if token == receipt]
        if result == "inserted" and known[owner][1] != epoch:
            raise ValueError("Unexpected commit epoch")
    elif receipt is not None:
        raise ValueError("Unexpected receipt")
    return {"step": step, "epoch": epoch, "result": result, "owner": owner, "inbox": list(known)}


def trial(history, order, policy):
    with TemporaryDirectory(prefix="renewal-") as folder:
        path = Path(folder) / "recipient.sqlite"
        recipient.create(path, policy)
        points, known = [], {}
        for step in ("HS" if history == "posted" else "S") + order + "ab":
            if step in "SN":
                recipient.notify(path, 2 if step == "S" else 3)
                result, receipt = ("stopped" if step == "S" else "renewed"), None
            else:
                op = "A" if step == "H" else step.upper()
                result, receipt = recipient.deliver(path, recipient.PACKETS[op])
            points.append(observe(path, step, result, receipt, known))
        return points


def generate():
    return {
        history: {
            order: {policy: trial(history, order, policy) for policy in recipient.POLICIES}
            for order in map("".join, permutations("NAB"))
        }
        for history in ("pending", "posted")
    }


def assets(data, write=False):
    counts = oracle.validate(data)
    web = ROOT / "web"
    raw = json.dumps(data, separators=(",", ":"))
    files = {
        HERE / "results.json": json.dumps(data, indent=2) + "\n",
        web / "renewal-data.js": f"window.RENEWAL = {raw};\n",
    }
    page = web / "renewal.html"
    html = page.read_text(encoding="utf-8")
    marker = f'data-snapshot="{hashlib.sha256(raw.encode()).hexdigest()}"'
    updated, matches = re.subn(r'data-snapshot="[0-9a-f]{64}"', marker, html)
    if matches != 1:
        raise ValueError("Missing unique digest")
    files[page] = updated
    for path, body in files.items():
        if write:
            path.write_bytes(body.encode())
        if path.read_bytes() != body.encode():
            raise ValueError(f"Stale evidence in {path.name}")
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="Refresh reviewed study artifacts")
    mode.add_argument("--check", action="store_true", help="Replay and verify all saved artifacts")
    mode.add_argument("--case", choices=sorted(oracle.PENDING), help="Print both histories")
    args = parser.parse_args()
    data = generate()
    oracle.validate(data)
    if args.check or args.write:
        data = assets(data, args.write)
    if args.case:
        data = {name: cases[args.case] for name, cases in data.items()}
    print(json.dumps(data, indent=2))
