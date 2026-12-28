"""Bundle only validated synthetic outcomes of sender recovery and administrative stopping."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from research.conditional_stop import oracle as stop_oracle
from research.conditional_stop import run as stop
from research.sender_resolution import oracle as sender_oracle
from research.sender_resolution import run as sender
from research.ticket_delivery import run as tickets
from research.ticket_delivery.handoff import run as handoff
from research.ticket_delivery.inspection import run as inspect
from research.ticket_delivery.recovery import run as lease

TARGET = Path(__file__).resolve().parents[2] / "web/resolution-data.js"


def render() -> bytes:
    recovery = sender.read_snapshot(sender.SNAPSHOT)
    admin = stop.read_snapshot(stop.SNAPSHOT)
    sender_oracle.validate(recovery)
    sender.check_baselines(recovery["recovery"])
    stop_oracle.validate(admin)
    unresolved = [r["cut"] for r in recovery["recovery"] if r["sender"] == "delivery_unknown"]
    if unresolved != [p["cut"] for p in admin["pending"]]:
        raise ValueError("The administrator study must start with the unresolved cases")
    integration = json.loads(tickets.SNAPSHOT.read_bytes())
    if integration["schema"] != 1 or list(integration["cases"]) != list(tickets.CASES):
        raise ValueError("Unexpected ticket replay")
    for name, case in integration["cases"].items():
        tickets.validate(name, case)
    expected = tickets.summarize(integration["cases"])
    if tickets.encode(expected) != tickets.SNAPSHOT.read_bytes():
        raise ValueError("Inconsistent ticket summary")
    comparison = json.loads(inspect.SNAPSHOT.read_bytes())
    if list(comparison["cases"]) != list(inspect.CASES) or comparison != inspect.summarize(
        comparison["cases"]
    ):
        raise ValueError("Inconsistent stopped database comparison")
    recovery_rows = json.loads(lease.SNAPSHOT.read_bytes())
    if (
        recovery_rows.get("schema") != 1
        or tuple(recovery_rows["cases"]) != tuple(lease.CASES)
        or recovery_rows["summary"]["process_exits"] != len(lease.INTERRUPTED)
        or recovery_rows["summary"]["targeted_other_changes"] != 0
    ):
        raise ValueError("Unexpected targeted T-104 recovery results")
    restart = json.loads(handoff.SNAPSHOT.read_bytes())
    if (
        restart["schema"] != 1
        or tuple(restart["cases"]) != tuple(handoff.CASES)
        or restart["summary"]["restarts"] != 2 * len(handoff.CASES)
    ):
        raise ValueError("Unexpected approval handoff scenarios")
    fields = {
        "initial",
        "enrolled",
        "bound",
        "approval",
        "state",
        "expired",
        "evidence",
        "effects",
        "original_rows",
    }
    for key, row in restart["cases"].items():
        extra = {"concurrent": {"writers", "writes"}, "source_expired": {"new_read"}}.get(
            key, set()
        )
        if set(row) != fields | extra:
            raise ValueError("Handoff view may contain only public result labels")
    # The stdio trace is produced in a locked SDK environment. The offline
    # viewer may embed only the reviewed synthetic projection, never a client log.
    sample = (handoff.SNAPSHOT.parent.parent / "mcp_handoff/results.json").read_bytes()
    if hashlib.sha256(sample).hexdigest() != (
        "ba55f1446a21f999df33eb93e979e856a74e31f294718ea545578204e822a21e"
    ):
        raise ValueError("Review the changed MCP projection")
    data = {
        "schema": "resolution/5",
        "mcp": json.loads(sample),
        "handoff": restart,
        "lease": recovery_rows,
        "sender": recovery,
        "admin": admin,
        "tickets": integration,
        "inspection": comparison,
    }
    raw = json.dumps(data, allow_nan=False, separators=(",", ":"))
    if "<" in raw or not raw.isascii():
        raise ValueError("Expected ASCII identifiers only")
    # A small checksum catches mixed assets. The independent Python models verify the evidence.
    stamp = 2166136261
    for byte in raw.encode("ascii"):
        stamp = ((stamp ^ byte) * 16777619) & 0xFFFFFFFF
    return f"globalThis.RESOLUTION = {{data:{raw},stamp:{stamp}}};\n".encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = render()
    if args.write:
        TARGET.write_bytes(content)
    elif TARGET.read_bytes() != content:
        raise SystemExit("Stale resolution view. Recheck both studies before --write.")
    print(f"Verified {TARGET.name} ({len(content):,} bytes)")


if __name__ == "__main__":
    main()
