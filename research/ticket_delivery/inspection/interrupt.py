"""Isolated writer for the study. Never run this inside an inspector process."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from agentshield_lab.mainline.commit_guard import CommitGuard, GuardedReceiver
from agentshield_lab.mainline.durable_outbox import DurableOutbox
from agentshield_lab.mainline.receipt_closure import ReceiptClosure
from agentshield_lab.mainline.sender_resolution import SenderResolution
from agentshield_lab.mainline.ticket_delivery import recover_delivery
from research.ticket_delivery.worker import submit

EXIT_AT_CUT = 74
CUTS = {
    "after_stage": (SenderResolution, "stage"),
    "after_issue": (CommitGuard, "issue"),
    "after_enroll": (ReceiptClosure, "enroll"),
    "after_bind": (SenderResolution, "bind"),
    "after_claim": (DurableOutbox, "_claim"),
    "after_commit": (GuardedReceiver, "deliver"),
    "after_revoke": (CommitGuard, "revoke"),
}


def write_fixture(folder: Path, case: str) -> None:
    if case in CUTS:
        owner, method = CUTS[case]
        original = getattr(owner, method)

        def interrupt(*args, **kwargs):
            original(*args, **kwargs)
            os._exit(EXIT_AT_CUT)

        with patch.object(owner, method, interrupt):
            submit(folder, "propagated" if case == "after_revoke" else "normal")
        raise RuntimeError("Expected interruption did not occur")
    if case == "closed":
        submit(folder, "stop_first")
        recover_delivery(folder)
    else:
        submit(folder, case)


if __name__ == "__main__":
    write_fixture(Path(sys.argv[1]), sys.argv[2])
