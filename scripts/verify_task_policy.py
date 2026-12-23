"""Compare the scoped-read policy in Python and a locally started OPA with a small truth table."""

from __future__ import annotations

import argparse
import hashlib
import json
from itertools import product
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from agentshield_lab.platform.policy import PolicyEngine

ROOT = Path(__file__).resolve().parents[1]


def rows():
    for item, fields, active, uses, reduced, recipient in product(
        ("kb-one", "kb-two", "kb-third"),
        (["title"], ["body"], ["title", "body"]),
        (False, True),
        (False, True),
        (False, True),
        ("local-agent", "local-model", "internal-case"),
    ):
        # Access to title in A and body in B must not imply either cross-resource read.
        expected = (
            active
            and (
                (item == "kb-one" and fields == ["title"])
                or (item == "kb-two" and fields == ["body"] and not reduced)
            )
            and (recipient == "local-agent" or (uses and recipient == "local-model"))
        )
        request = {
            "active": active,
            "purpose": "support",
            "tool": "search_knowledge",
            "fields": fields,
            "recipient": recipient,
            "grant": {
                "purpose": "support",
                "actions": ["search_knowledge"],
                "resources": ["kb-one", "kb-two"],
                "resource_fields": {"kb-one": ["title"], "kb-two": ["body"]},
                "fields": ["title"] if reduced else ["title", "body"],
                "recipients": ["local-agent", "local-model"] if uses else ["local-agent"],
            },
            "resource": {"id": item, "purposes": ["support"]},
        }
        yield request, expected


def loopback_origin(url: str) -> str:
    address = urlsplit(url)
    if (
        address.scheme != "http"
        or address.hostname != "127.0.0.1"
        or not address.port
        or url != f"http://127.0.0.1:{address.port}"
    ):
        raise ValueError("Use the exact IPv4 loopback HTTP origin for the local policy service")
    return url


SNAPSHOT = ROOT / "web" / "policy-lab-data.js"
POLICY = ROOT / "deploy" / "policies" / "usage.rego"
PREFIX = "window.TASK_POLICY = "
SCHEMA = "scope-policy/1"


def loaded_policy(origin: str) -> str:
    """Make sure the loopback instance loaded the exact source being cited."""
    with httpx.Client(timeout=4, trust_env=False) as client:
        client.get(origin + "/health").raise_for_status()
        response = client.get(origin + "/v1/policies")
        response.raise_for_status()
        policies = response.json()["result"]
    if len(policies) != 1 or policies[0]["raw"].encode() != POLICY.read_bytes():
        raise RuntimeError("Use an isolated OPA instance loading only deploy/policies/usage.rego")
    return hashlib.sha256(policies[0]["raw"].encode()).hexdigest()


def describe(request, expected):
    grant = request["grant"]
    resource = request["resource"]["id"]
    uses = "local-model" in grant["recipients"]
    reduced = grant["fields"] == ["title"]
    destination = request["recipient"]
    union_expected = bool(
        request["active"]
        and resource in ("kb-one", "kb-two")
        and (not reduced or request["fields"] == ["title"])
        and (destination == "local-agent" or (uses and destination == "local-model"))
    )
    flat = dict(grant)
    del flat["resource_fields"]
    union = request | {"grant": flat}
    if (
        PolicyEngine.reference(request) is not expected
        or PolicyEngine.reference(union) is not union_expected
    ):
        raise RuntimeError("Python reference and the two expected results differ")
    return union, {
        "resource": resource,
        "fields": request["fields"],
        "active": request["active"],
        "model": uses,
        "reduced": reduced,
        "recipient": destination,
        "expected": expected,
        "union_expected": union_expected,
    }


def verify_record(record: dict) -> dict:
    policy_hash = hashlib.sha256(POLICY.read_bytes()).hexdigest()
    if (
        type(record) is not dict
        or record.keys() != {"schema", "policy_sha256", "cases"}
        or (record["schema"] != SCHEMA or record["policy_sha256"] != policy_hash)
    ):
        raise ValueError("Policy source or evidence format changed")
    cases = record["cases"]
    if type(cases) is not list or len(cases) != 216:
        raise ValueError("Unexpected case count")
    allowed = extra = 0
    for n, ((request, expected), row) in enumerate(zip(rows(), cases, strict=True), 1):
        _, base = describe(request, expected)
        if (
            not isinstance(row, dict)
            or set(row) != base.keys() | {"opa", "union_opa"}
            or any(row[k] != v or type(row[k]) is not type(v) for k, v in base.items())
            or row["opa"] is not expected
            or row["union_opa"] is not base["union_expected"]
        ):
            raise ValueError(f"Policy evidence differs at row {n}")
        allowed += int(expected)
        extra += int(not expected and row["union_opa"])
    if allowed != 9 or extra != 15:
        raise ValueError("Unexpected truth table")
    return {
        "conditions": len(cases),
        "allow": allowed,
        "deny": len(cases) - allowed,
        "differences": 0,
        "extra_allow_with_field_union": extra,
        "policy_sha256": policy_hash,
    }


def capture(url: str) -> dict:
    origin = loopback_origin(url)
    policy_hash = loaded_policy(origin)
    engine = PolicyEngine(origin)
    cases = []
    for number, (request, expected) in enumerate(rows(), 1):
        union, frame = describe(request, expected)
        for key, payload, goal in (
            ("opa", request, expected),
            ("union_opa", union, frame["union_expected"]),
        ):
            result = engine.decide(payload)
            if result.get("engine") != "opa" or "reason" in result or result["allow"] is not goal:
                raise RuntimeError(
                    f"Policy disagreement or service failure at input {number}, {key}"
                )
            frame[key] = result["allow"]
        cases.append(frame)
    if loaded_policy(origin) != policy_hash:
        raise RuntimeError("Loaded policy changed while collecting decisions")
    record = {"schema": SCHEMA, "policy_sha256": policy_hash, "cases": cases}
    verify_record(record)
    return record


def check(url):
    return verify_record(capture(url))


def encode(record: dict) -> str:
    return PREFIX + json.dumps(record, separators=(",", ":"), sort_keys=True) + ";\n"


def offline() -> dict:
    content = SNAPSHOT.read_bytes().decode("utf-8")
    record = json.loads(content.removeprefix(PREFIX).removesuffix(";\n"))
    if encode(record) != content:
        raise ValueError("Noncanonical policy evidence")
    return verify_record(record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opa-url", type=loopback_origin)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--write-snapshot", action="store_true")
    modes.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not args.opa_url:
        if not args.check:
            parser.error("Use --opa-url for live tests or --check for offline verification")
        report = offline()
        print(json.dumps({"mode": "offline", **report}, indent=2))
        return
    record = capture(args.opa_url)
    if args.write_snapshot:
        SNAPSHOT.write_bytes(encode(record).encode("utf-8"))
    if args.check and SNAPSHOT.read_bytes() != encode(record).encode("utf-8"):
        raise SystemExit("Live response differs from the saved decisions")
    print(json.dumps({"mode": "live", **verify_record(record)}, indent=2))


if __name__ == "__main__":
    main()
