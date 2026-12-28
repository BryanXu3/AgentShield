"""A held original request and a separate, explicitly authorized stop decision."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from agentshield_lab.mainline.commit_guard import CommitDenied, CommitGuard, Permit
from agentshield_lab.mainline.conditional_stop import StopResult, stop_if_pending
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.outbox import OutboxError, OutboxItem
from agentshield_lab.mainline.receipt_closure import Resolution
from agentshield_lab.mainline.sender_resolution import SenderResolution
from research.commit_guard.trials import GRANT, KEY, TENANT, require
from research.sender_resolution.study import _kill, approved, prepare, reopen, timeout


@dataclass(frozen=True)
class Trial:
    folder: Path
    sender: SenderResolution
    admin: CommitGuard
    original: Permit
    item: OutboxItem

    @classmethod
    def start(cls, folder: Path, *, cut: str | None = None) -> Trial:
        sender, admin, permit = prepare(folder)
        item = sender.queue.get(KEY)
        require(approved(item), "Unexpected approval")
        if cut is None:
            timeout(sender, committed=False)
        else:
            # Replay a real send-process death from the earlier study on fresh files.
            _kill(folder, "send", cut)
            require(sender.queue.recover_expired(now=10**12) == 1, "Missing abandoned claim")
        require(sender.reconcile(KEY).state == "delivery_unknown", "Expected pending work")
        return cls(folder, sender, admin, permit, item)

    def stop(self) -> StopResult:
        return stop_if_pending(
            self.sender.ledger, expected_permit=self.original, expected_item=self.item
        )

    def delayed(self) -> str | None:
        try:
            return self.admin.receiver(self.original).deliver(self.item)
        except CommitDenied:
            return None

    def inspect(self) -> dict:
        with connection(self.admin.path) as db:
            db.execute("BEGIN")
            active = db.execute("SELECT active FROM guard_authority").fetchone()[0]
            inbox = db.execute(
                "SELECT tenant,grant_id,version,issuance FROM guard_inbox"
            ).fetchall()
            proofs = db.execute("SELECT COUNT(*) FROM closure_proofs").fetchone()[0]
            receipts = db.execute("SELECT COUNT(*) FROM guard_receipts").fetchone()[0]
        require(receipts == len(inbox), "Incomplete committed effect")
        return {
            "active": bool(active),
            "inbox_rows": len(inbox),
            "original_effects": sum(tuple(row) == self.original.identity() for row in inbox),
            "proofs": proofs,
        }

    def reconcile(self, result: Resolution) -> str:
        require(self.sender.queue.get(KEY).state == "delivery_unknown", "Admin finalized the queue")
        require(
            self.sender.ledger.verify_enrolled(self.original, self.item, result),
            "Missing durable recipient evidence",
        )
        before = self.inspect()
        sender = reopen(self.folder)
        final = sender.reconcile(KEY)
        require(final.attempts == 1 and final.receipt == result.receipt, "Unexpected sender state")
        if result.proof:
            require(sender.proof(KEY) == result.proof, "The sender stored a different proof")
        require(before == self.inspect(), "Sender changed recipient state")
        return final.state


def run_pending(cut: str) -> dict:
    with TemporaryDirectory() as directory:
        trial = Trial.start(Path(directory), cut=cut)
        before = trial.sender.queue.get(KEY).state
        decision = trial.stop()
        result = decision.resolution
        return {
            "cut": cut,
            "before": before,
            "changed": decision.changed,
            "reason": result.proof.reason,
            "late_denied": trial.delayed() is None,
            "sender": trial.reconcile(result),
            **trial.inspect(),
        }


def _decision(trial: Trial, policy: str) -> StopResult:
    if policy == "conditional":
        return trial.stop()
    changed = policy == "unconditional" and trial.admin.revoke(trial.original)
    return StopResult(changed, trial.sender.ledger.resolve(trial.original, trial.item))


def _sequence(trial: Trial, policy: str, order: str) -> dict:
    for step in order:
        if step == "D":
            delivered = trial.delayed()
        else:
            decision = _decision(trial, policy)
    result = decision.resolution
    if result.status == "pending":
        result = trial.sender.ledger.resolve(trial.original, trial.item)
    require(result.receipt == delivered, "Wrong receipt for delayed write")
    return {
        "decision": decision.resolution.status,
        "changed": decision.changed,
        "delayed": "delivered" if delivered else "denied",
        "sender": trial.reconcile(result),
        **trial.inspect(),
    }


def run_order(order: str) -> dict:
    require(order in {"SD", "DS"}, "Invalid order")
    row = {"order": order}
    for policy in ("observe", "unconditional", "conditional"):
        with TemporaryDirectory() as directory:
            row[policy] = _sequence(Trial.start(Path(directory)), policy, order)
    return row


def run_regrant(history: str) -> dict:
    with TemporaryDirectory() as directory:
        trial = Trial.start(Path(directory))
        original, admin, item = trial.original, trial.admin, trial.item
        if history == "stopped":
            previous = trial.stop().resolution
        else:
            if history == "delivered":
                require(trial.delayed() is not None, "Missing original receipt")
            require(admin.revoke(original), "Expected the original active grant")
        fresh = admin.issue(TENANT, GRANT, item, previous=original)
        successor = admin.receiver(fresh)
        if history != "delivered":
            trial.sender.ledger.enroll(fresh, item)
            fresh_receipt = successor.deliver(item)
        before = trial.inspect()
        repeated = trial.stop()
        if history == "stopped":
            require(previous == repeated.resolution, "Replaced a previous proof")
        if history != "delivered":
            require(successor.lookup(item) == fresh_receipt, "Lost the successor receipt")
        result = repeated.resolution
        return {
            "history": history,
            "changed": repeated.changed,
            "successor_active": successor.authorize(item),
            "evidence": result.proof.reason if result.proof else "receipt",
            "sender": trial.reconcile(result),
            "original_effects": before["original_effects"],
            "inbox_rows": before["inbox_rows"],
        }


def _records(trial: Trial):
    with connection(trial.admin.path) as db:
        return [
            [tuple(row) for row in db.execute(f"SELECT * FROM {table}")]
            for table in (
                "guard_authority",
                "guard_inbox",
                "guard_receipts",
                "closure_enrollment",
                "closure_acceptance",
                "closure_proofs",
            )
        ]


def run_control(case: str) -> dict:
    with TemporaryDirectory() as directory:
        trial = Trial.start(Path(directory))
        if case == "wrong_permit":
            trial = replace(trial, original=replace(trial.original, issuance="another"))
        elif case == "wrong_body":
            trial = replace(trial, item=replace(trial.item, body=trial.item.body + "\x00"))
        elif case == "missing_enrollment":
            with connection(trial.admin.path) as db:
                db.execute("DELETE FROM closure_enrollment")
        elif case == "damaged_witness":
            require(trial.delayed() is not None, "Expected a committed receipt")
            with connection(trial.admin.path) as db:
                db.execute("UPDATE closure_acceptance SET receipt='different'")
        elif case in {"abort_insert", "ignore_insert"}:
            failure = "ABORT, 'proof failure'" if case == "abort_insert" else "IGNORE"
            with connection(trial.admin.path) as db:
                db.execute(
                    "CREATE TRIGGER fail BEFORE INSERT ON closure_proofs "
                    f"BEGIN SELECT RAISE({failure}); END"
                )
        else:
            raise ValueError("Unknown control")
        before = _records(trial)
        try:
            trial.stop()
        except (OutboxError, sqlite3.IntegrityError) as exc:
            error = type(exc).__name__
        else:
            raise RuntimeError("Accepted an invalid stop")
        return {
            "case": case,
            "error": error,
            "unchanged": _records(trial) == before,
            "sender": trial.sender.queue.get(KEY).state,
        }
