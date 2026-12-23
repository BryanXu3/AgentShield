"""Compare direct and invocation-bound returns through the in-process platform API."""

from __future__ import annotations

import argparse
import json
import logging
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from fastapi.testclient import TestClient

from agentshield_lab.platform.api import create_app
from agentshield_lab.platform.store import Store, digest
from agentshield_lab.snapshot_file import write_snapshot

SNAPSHOT = Path(__file__).resolve().parents[1] / "web/return-binding-data.js"
PREFIX = "window.RETURN_BINDING = "
API = "/api/platform"
RESOURCE = "C-0000001"
FIELDS = ["region"]
CASES = ("match", "swap", "changed", "withdrawn", "repeat", "concurrent")
DENIAL = {
    "changed": "Upstream result differs from authoritative data object",
    "withdrawn": "Delegated token does not match current grant",
}
BINDING_DENIAL = "Return is not bound to this invocation"


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _ok(response):
    _require(response.status_code == 200, f"Study setup failed (HTTP {response.status_code})")
    return response.json()


def _delegate(client, root):
    accounts = json.loads((root / "local-accounts.json").read_text())["accounts"]
    account = next(row for row in accounts if row["username"] == "operator")
    login = _ok(client.post(API + "/login", json=account))
    operator = {"Authorization": "Bearer " + login["access_token"]}
    scope = {"fields": {RESOURCE: FIELDS}, "uses": [], "ttl_seconds": 300}
    task = {"agent": "return-study", "purpose": "support", "resources": [RESOURCE], "scope": scope}
    ticket = _ok(client.post(API + "/grants", headers=operator, json=task))
    grant = ticket["grant"]
    _require(
        grant["resource_fields"] == scope["fields"]
        and grant["actions"] == ["query_customer"]
        and grant["recipients"] == ["local-agent"],
        "Expected a field-limited read-only grant",
    )
    query = {
        "grant_id": grant["id"],
        "tool": "query_customer",
        "arguments": {"resource": RESOURCE, "fields": FIELDS},
    }
    return operator, {"Authorization": "Bearer " + ticket["access_token"]}, query


def _read(client, agent, query, bound):
    headers = agent.copy()
    claim = {"grant_id": query["grant_id"]}
    if bound:
        challenge = secrets.token_hex(32)
        headers["X-AgentShield-Invocation"] = challenge
        claim.update(invocation=challenge, request_digest=digest([challenge, query]))
    result = _ok(client.post(API + "/gateway", headers=headers, json=query))
    obj = result["object"]
    _require(
        result["allowed"] is True
        and obj["valid"] is True
        and obj["grant"] == query["grant_id"]
        and obj["resource"] == RESOURCE
        and list(obj["content"]) == FIELDS
        and obj["content_hash"] == digest(obj["content"]),
        "Unexpected read result",
    )
    return {**claim, "result": result}


def _check_reads(store, reads):
    objects = [read["result"]["object"] for read in reads]
    ids = [obj["id"] for obj in objects]
    with store.connect() as db:
        by_time = db.execute("SELECT target FROM audit WHERE action='gateway.allow' ORDER BY seq")
        _require(
            len(set(ids)) == len(ids) and [row["target"] for row in by_time] == ids,
            "Expected distinct, ordered gateway reads",
        )
        for obj in objects:
            stored = Store.get(db, "alpha", "object", obj["id"])
            stored.pop("revision")
            _require(stored == obj, "Read differs from the stored object")
            _require(obj["content"] == objects[0]["content"], "Unequal read contents")


def _withdraw(client, store, operator, obj):
    key = obj["grant"]
    response = client.post(
        f"{API}/grants/{key}/narrow", headers=operator, json={"resource_fields": {RESOURCE: []}}
    )
    _require(_ok(response)["reauthorization_required"] is True, "Grant was not narrowed")
    with store.connect() as db:
        current = Store.get(db, "alpha", "grant", key)
        _require(
            current["revision"] > obj["grant_revision"]
            and current["resource_fields"] == {RESOURCE: []}
            and Store.get(db, "alpha", "object", obj["id"])["valid"] is False,
            "Expected a revised grant and invalidated object",
        )


def _accepted(response, claim, denial):
    if response.status_code == 403:
        _require(
            denial is not None and response.json() == {"error": denial},
            "Unexpected reason for refusal",
        )
        return False
    _require(response.status_code == 200, f"Unexpected validation HTTP {response.status_code}")
    policy = {"engine": "authoritative-return-validation"}
    if "request_digest" in claim:
        policy["request_digest"] = claim["request_digest"]
    expected = {"allowed": True, "object": claim["result"]["object"], "policy": policy}
    _require(digest(response.json()) == digest(expected), "Unexpected validation result")
    return True


def _validate(client, agent, claim, case):
    denial = DENIAL.get(case)
    if "invocation" in claim and case in ("swap", "repeat", "concurrent"):
        denial = BINDING_DENIAL

    def verify():
        response = client.post(API + "/data/validate-return", headers=agent, json=claim)
        return _accepted(response, claim, denial)

    if case == "concurrent":
        barrier = Barrier(6, timeout=15)

        def worker(_):
            barrier.wait()
            return verify()

        with ThreadPoolExecutor(max_workers=barrier.parties) as pool:
            return list(pool.map(worker, range(barrier.parties)))
    if case == "repeat":
        outcomes = [verify(), verify()]
        _require(outcomes[0], "The first sequential validation must pass")
        return outcomes
    return [verify()]


def _check_consumption(store, reads, accepted):
    expected, receipts = {}, []
    if "invocation" in reads[0]:
        for read in reads:
            key = read["result"]["object"]["id"]
            expected[key] = (read["request_digest"], accepted if read is reads[0] else 0)
        receipts = [reads[0]["result"]["object"]["id"]] * accepted
    with store.connect() as db:
        proof = db.execute("SELECT object_id,request,consumed FROM read_invocations")
        events = db.execute("SELECT target FROM audit WHERE action='gateway.return'")
        _require(
            {key: (request, used) for key, request, used in proof} == expected
            and [row["target"] for row in events] == receipts,
            "Invocation state and validated returns differ",
        )


def _trial(case, bound):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        app = create_app(root, testing=True)
        store = app.state.store
        with TestClient(app) as client:
            operator, agent, query = _delegate(client, root)
            reads = [_read(client, agent, query, bound) for _ in range(2 if case == "swap" else 1)]
            _check_reads(store, reads)
            first = reads[0]
            claim = first
            if case == "swap":
                claim = {**first, "result": reads[1]["result"]}
            elif case == "changed":
                content = {"region": "changed"}
                result = first["result"]
                obj = {**result["object"], "content": content, "content_hash": digest(content)}
                _require(obj != result["object"], "Content intervention had no effect")
                claim = {**first, "result": {**result, "object": obj}}
            elif case == "withdrawn":
                _withdraw(client, store, operator, first["result"]["object"])
            outcomes = _validate(client, agent, claim, case)
            accepted = sum(outcomes)
            _check_consumption(store, reads, accepted)
            return (
                len(reads),
                len(outcomes),
                {"accepted": accepted, "rejected": len(outcomes) - accepted},
            )


def study():
    # HTTP request logs can include a temporary grant identifier in the narrowing URL.
    previous = logging.root.manager.disable
    logging.disable(max(previous, logging.INFO))
    try:
        rows = []
        for case in CASES:
            reads, attempts, direct = _trial(case, False)
            other_reads, other_attempts, bound = _trial(case, True)
            _require((reads, attempts) == (other_reads, other_attempts), "Unpaired trials")
            rows.append(dict(id=case, reads=reads, attempts=attempts, direct=direct, bound=bound))
        return {"schema": "return-binding/1", "resource": RESOURCE, "fields": FIELDS, "cases": rows}
    finally:
        logging.disable(previous)


def render(report):
    return PREFIX + json.dumps(report, separators=(",", ":")) + ";\n"


def check_snapshot(report):
    raw = SNAPSHOT.read_bytes()
    start = PREFIX.encode()
    _require(raw.startswith(start) and raw.endswith(b";\n"), "Invalid snapshot wrapper")
    saved = json.loads(raw[len(start) : -2])
    _require(isinstance(saved, dict) and isinstance(saved.get("cases"), list), "Invalid snapshot")
    _require(len(saved["cases"]) == len(report["cases"]), "Wrong number of cases")
    for old, new in zip(saved["cases"], report["cases"], strict=True):
        _require(old == new, f"Changed return counts for {new['id']}")
    _require(raw == render(report).encode(), "Snapshot bytes differ from the fresh study")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = study()
    if args.build:
        write_snapshot(SNAPSHOT, render(report))
    elif args.check:
        check_snapshot(report)
    if args.check:
        print(f"Return binding: {len(report['cases'])} cases matched the snapshot")
    else:
        print(render(report), end="")


if __name__ == "__main__":
    main()
