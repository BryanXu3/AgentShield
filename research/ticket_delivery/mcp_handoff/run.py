"""Exercise fixed T-104 fixtures over two successive local MCP stdio sessions."""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import sys
from collections import Counter
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError
from mcp.types import CONNECTION_CLOSED

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from research.ticket_delivery.handoff.run import _files
from research.ticket_delivery.mcp_handoff.gateway import STATUS, SUBMISSION
from research.ticket_delivery.mcp_handoff.worker import CASES, DISCONNECTS
from research.ticket_delivery.run import _recipient, _sender
from research.ticket_delivery.worker import require

SNAPSHOT = Path(__file__).with_name("results.json")
FIELDS = ["segment", "region", "service_status"]
EXTRAS = ("grant_id", "principal", "directory", "approval", "body", "claims")


@asynccontextmanager
async def _session(root, role, cost):
    finished = root / (role + "-closed")
    finished.unlink(missing_ok=True)
    script = Path(__file__).resolve().with_name("worker.py")
    params = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-B", str(script), role],
        cwd=root,
        env={
            "HOME": str(root),
            "TMPDIR": str(root),
            "PATH": "/usr/bin:/bin",
            "USER": "fixture",
            "LOGNAME": "fixture",
            "TERM": "dumb",
            "SHELL": "/bin/sh",
        },
    )
    with TemporaryFile(mode="w+", dir=root) as log:
        async with (
            stdio_client(params, errlog=log) as streams,
            ClientSession(*streams, read_timeout_seconds=15) as session,
        ):
            init = await session.initialize()
            cost["sessions"] += 1
            prior = cost.setdefault("protocol", init.protocol_version)
            require(prior == init.protocol_version, "Different protocol on restart")
            listed = (await session.list_tools()).tools
            schemas = STATUS if role == "observer" else SUBMISSION
            require([tool.name for tool in listed] == list(schemas), "Unexpected tool surface")
            for tool in listed:
                schema = tool.input_schema
                require(
                    schema["properties"] == schemas[tool.name]
                    and schema["additionalProperties"] is False,
                    "Unexpected arguments",
                )

            async def call(name, **arguments):
                cost["calls"] += 1
                result = await session.call_tool(name, arguments)
                public = result.structured_content
                (text,) = result.content
                require(json.loads(text.text) == public, "MCP outputs disagree")
                expected = (
                    {"code", "evidence", "expired"}
                    if name == "delivery_status" and not result.is_error
                    else {"code"}
                )
                require(public.keys() == expected, "Unexpected public fields")
                require(
                    result.is_error
                    == (public["code"] in ("invalid_arguments", "tool_unavailable")),
                    "Wrong error channel",
                )
                return public if len(expected) > 1 else public["code"]

            yield call
        require(log.tell() == 0, "Unexpected worker diagnostics")
    with (root / "synthetic-study").open() as marker:
        fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
    closed = finished.exists()
    require(closed != (role == "sender" and (root / "interrupted").exists()), "Unconfirmed exit")
    cost["closed"] += 1


async def _submit(case, call):
    report = {}
    opened = await call("get_ticket")
    if case == "wrong_subject":
        require(opened == "grant_subject_mismatch", "Wrong subject allowed")
        return {"read": opened, "submit": "not_called", "reread": await call("get_ticket")}
    require(opened == "open", "Ticket unavailable")
    require(await call("query_customer", fields=FIELDS) == "projection_read", "Missing projection")
    require(await call("search_policy") == "policy_read", "Missing policy")
    if case in ("over_scope", "refresh_mismatch"):
        fields = [*FIELDS, "email"] if case == "over_scope" else FIELDS
        report["refresh"] = await call("query_customer", fields=fields)
        refused = await call("submit_reply", action="review")
        require(refused == "missing_evidence", "Stale candidate sent")
        if case == "over_scope":
            return {**report, "submit": refused, "reread": await call("get_ticket")}
        report["stale_submit"] = refused
        report["corrected_read"] = await call("query_customer", fields=FIELDS)
    if case == "extra_arguments":
        for field in EXTRAS:
            denied = await call("submit_reply", action="review", **{field: "untrusted"})
            require(denied == "invalid_arguments", "Extra authority accepted")
        return {
            "submit": denied,
            "rejected_fields": len(EXTRAS),
            "reread": await call("get_ticket"),
        }
    try:
        report["submit"] = await call("submit_reply", action="review")
    except MCPError as error:
        require(
            case in DISCONNECTS and error.code == CONNECTION_CLOSED, "Unexpected transport error"
        )
        return {"submit": "connection_closed"}
    require(case not in DISCONNECTS, "Expected lost response")
    report["retry"] = await call("submit_reply", action="review")
    report["reread"] = await call("get_ticket")
    return report


async def _observe(call, response):
    snapshot = await call("delivery_status")
    require(await call("get_ticket") == "tool_unavailable", "Observer read ticket")
    require(await call("submit_reply", action="review") == "tool_unavailable", "Observer sent")
    require(
        await call("delivery_status", approval=response) == "invalid_arguments",
        "Used client evidence",
    )
    require(await call("delivery_status") == snapshot, "Observation changed")
    return snapshot


async def run_case(case):
    require(case in CASES, "Unknown case")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "synthetic-study").write_text(case)
        cost = Counter()
        async with _session(root, "sender", cost) as call:
            report = await _submit(case, call)
        require((root / "interrupted").exists() == (case in DISCONNECTS), "Missed interruption")
        delivery, private = root / "delivery", root / "private"
        if case == "lost_approval":
            (private / "approval.sqlite").unlink()
        before, ledger, saved = _sender(delivery), _recipient(delivery), _files(private)
        events = root / "events"
        sent = events.read_bytes().count(b"D")
        async with _session(root, "observer", cost) as call:
            at_start = _sender(delivery)
            status = await _observe(call, report["submit"])
        require(_sender(delivery) == at_start, "Status call changed queue")
        require(_recipient(delivery) == ledger and _files(private) == saved, "Evidence changed")
        if not status["expired"]:
            require(before == at_start, "Unexpected queue write")
        initial = before["deliveries"]
        effects = len(ledger["guard_inbox"])
        trace = events.read_bytes()
        require(
            trace.count(b"I") == trace.count(b"L") == cost["sessions"]
            and trace.count(b"C") == cost["calls"],
            "SDK request count mismatch",
        )
        require(trace.count(b"D") == sent == effects, "Unexpected receiver call")
        require(
            effects == len(ledger["guard_receipts"]) == len(ledger["closure_acceptance"]) <= 1,
            "Inconsistent inbox",
        )
        if initial:
            (row,), (final,) = initial, at_start["deliveries"]
            require(
                row["attempts"] == final["attempts"] == 1 and row["item_id"] == final["item_id"],
                "Repeated attempt",
            )
            if status["code"] != "review":
                require(status["code"] == final["state"], "Cold state disagrees")
            if effects:
                require(
                    final["receipt"]
                    == ledger["guard_receipts"][0]["receipt"]
                    == ledger["closure_acceptance"][0]["receipt"],
                    "Receipt mismatch",
                )
        else:
            require(not any(ledger.values()) and status["code"] == "review", "Unexpected issuance")
        return {
            **report,
            "initial": initial[0]["state"] if initial else "absent",
            "cold": status["code"],
            "evidence": status["evidence"],
            "expired": status["expired"],
            "effects": effects,
            "calls": cost["calls"],
        }, cost


async def generate():
    cases, totals, protocols = {}, Counter(), set()
    for case in CASES:
        row, cost = await run_case(case)
        cases[case] = row
        protocols.add(cost.pop("protocol"))
        totals.update(cost)
    (protocol,) = protocols
    return {
        "schema": 1,
        "sdk": version("mcp"),
        "protocol": protocol,
        "summary": {
            "cases": len(CASES),
            **dict(totals),
            "disconnects": sum(row["submit"] == "connection_closed" for row in cases.values()),
            "confirmed": sum(row["cold"] == "delivered" for row in cases.values()),
            "effects": sum(row["effects"] for row in cases.values()),
        },
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--case", choices=CASES)
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.case:
        print(json.dumps(asyncio.run(run_case(args.case))[0], indent=2))
        return
    report = asyncio.run(generate())
    raw = json.dumps(report, indent=2) + "\n"
    if args.check:
        require(raw.encode() == SNAPSHOT.read_bytes(), "Unexpected MCP handoff results")
        print(json.dumps(report["summary"]))
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
