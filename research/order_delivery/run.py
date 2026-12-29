"""Replay one real PostgreSQL queue admission through an independent local inbox."""

import argparse
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if not __package__:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from examples.record_read.postgres import fixture  # noqa: E402
from research.order_delivery import receiver, source  # noqa: E402
from research.order_delivery.source import event, require  # noqa: E402

POLICIES = ("recheck", "arrival", "monotone", "barrier")
CONTROLS = {
    "steady": "PD",
    "partition": "PRD",
    "suspended": "RPD",
    "old_grant": "PRFAOD",
    "reordered": "PRFAGNLOD",
    "regrant": "PRFAGNJD",
    "seal_before": "PRBDFA",
    "seal_after": "PRCDFA",
    "delivery_before": "PUIRFAD",
    "delivery_after": "PVIRFAD",
    "duplicate": "PDRFAT",
    "untracked": "PKD",
    "wrong_ack": "PRFZDA",
}


def orders():
    """All shuffles of preflight then delivery, and request then fence then acknowledgement."""
    for positions in combinations(range(5), 2):
        data, admin = iter("PD"), iter("RFA")
        yield "".join(next(data if i in positions else admin) for i in range(5))


def call(directory, action, payload, cut=None):
    # A worker receives only its command on stdin. No PostgreSQL connection is shared.
    process = subprocess.run(
        [sys.executable, "-ISB", HERE / "receiver.py"],
        cwd=directory,
        input=receiver.encode({"action": action, "payload": payload, "cut": cut}),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    if cut:
        require(process.returncode == {"before": 71, "after": 72}[cut] and not process.stdout)
        return {"result": "lost"}
    require(process.returncode == 0)
    return json.loads(process.stdout)


class Trial:
    def __init__(self, host, policy, directory):
        self.host, self.policy, self.directory = host, policy, directory
        self.original = host.start(policy)
        self.packet = self.ack = self.seen = None
        setup = {
            "policy": policy,
            "initial": event(host.relay, 1),
            "binding": receiver.binding(self.original),
        }
        require(call(directory, "enroll", setup) == {"result": "enrolled"})

    def observe(self):
        # This is a separate connection, not a status reported by the worker.
        facts, sender_receipt = self.host.inspect(self.original)
        path = (self.directory / "recipient.sqlite").resolve()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            ((op, binding, mode, epoch, active, change),) = db.execute(
                "SELECT operation,binding,policy,epoch,active,event FROM gate"
            ).fetchall()
            rows = db.execute("SELECT operation,document,receipt FROM inbox").fetchall()
        require(mode == self.policy and op == self.original["operation"])
        require(binding == receiver.binding(self.original))
        expected = event(self.host.observer, epoch)
        require(
            expected == {"operation": op, "event": change, "epoch": epoch, "active": bool(active)}
        )
        if rows:
            ((key, document, receipt),) = rows
            require(key == op and document == receiver.encode(self.original))
            require(sender_receipt is None or sender_receipt == receipt)
            require(self.seen is None or self.seen == rows)
            self.seen = rows
        else:
            require(self.seen is None and sender_receipt is None)
        return {**facts, "recipient": epoch, "rows": len(rows)}

    def notify(self, step):
        if self.policy == "recheck":
            return "unused"
        if step in "AJ":
            return self.host.confirm(self.ack)
        if step == "Z":
            try:
                self.host.confirm(event(self.host.relay, 1))
            except ValueError:
                return "mismatch"
            raise RuntimeError("Wrong acknowledgement completed a revocation")
        target = {"O": 1, "N": 3}.get(step, 2)
        message = event(self.host.relay, target)
        cut = {"B": "before", "C": "after"}.get(step)
        reply = call(self.directory, "change", message, cut)
        if step == "F":
            self.ack = reply["ack"]
        return reply["result"]

    def deliver(self, step):
        if self.packet is None:
            return "skipped"
        action = "inspect" if step == "I" else "deliver"
        cut = {"U": "before", "V": "after"}.get(step)
        packet = source.queued(self.host.relay) if step in "IT" else self.packet
        require(packet == self.original)
        reply = call(self.directory, action, packet, cut)
        if "receipt" in reply:
            self.host.mark("delivered", reply["receipt"])
        elif reply["result"] == "lost":
            self.host.mark("unknown")
        elif reply["result"] == "refused":
            self.host.mark("refused")
        return reply["result"]

    def advance(self, step):
        if step == "Q":
            return "queued"
        if step == "P":
            result, self.packet = self.host.preflight()
            return result
        if step == "R":
            return self.host.request()
        if step == "G":
            return self.host.grant()
        if step == "K":
            self.host.owner.execute(self.host.original.CHANGES["revoked"])
            return "bypass"
        if step in "FABCONLZJ":
            return self.notify(step)
        if step in "DUVIT":
            return self.deliver(step)
        raise ValueError("Unknown event")


def replay(host, path):
    runs = {}
    for method in POLICIES:
        with TemporaryDirectory() as directory:
            trial = Trial(host, method, Path(directory))
            steps = []
            for step in "Q" + path:
                result = trial.advance(step)
                steps.append({"step": step, "result": result, **trial.observe()})
            runs[method] = steps
    return runs


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--accessrisk", type=Path, required=True)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--case", choices=[*orders(), *CONTROLS])
    args = parser.parse_args()
    from research.order_delivery import oracle

    with (
        fixture.checkout(args.accessrisk) as (_, live),
        live.private_cluster(args.postgres_bin) as socket,
        source.sessions(live, socket) as host,
    ):
        if args.case:
            runs = replay(host, CONTROLS.get(args.case, args.case))
            oracle.check_case(args.case, runs)
            print(json.dumps({args.case: runs}, indent=2))
            return
        data = {
            "postgres": "17.12",
            "orders": {path: replay(host, path) for path in orders()},
            "controls": {key: replay(host, path) for key, path in CONTROLS.items()},
        }
    counts = oracle.validate(data)
    body = oracle.canonical(data)
    if args.check:
        require(body == (HERE / "results.json").read_bytes())
        print(json.dumps(counts, indent=2))
    else:
        sys.stdout.buffer.write(body)


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ImportError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
        psycopg.Error,
        sqlite3.Error,
    ):
        raise SystemExit(
            "Order delivery replay failed. Check the pinned inputs and recorded evidence."
        ) from None
