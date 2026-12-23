"""Check the frozen matrix independently, then exercise the HTTP boundary in memory."""

import hashlib
import json
import sys
from itertools import product

import httpx
import pytest

from scripts import verify_task_policy as lab

ORIGIN = "http://127.0.0.1:8181"
POLICY = (lab.ROOT / "deploy/policies/usage.rego").read_bytes()
CLIENT = httpx.Client
KEYS = ("resource", "fields", "active", "model", "reduced", "recipient")


@pytest.fixture(autouse=True)
def evidence(tmp_path, monkeypatch):
    def offline_only(*args, **kwargs):
        pytest.fail("Offline checks must not contact a service")

    monkeypatch.setattr(httpx, "Client", offline_only)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", offline_only)
    copy = tmp_path / "policy-lab-data.js"
    copy.write_bytes(lab.SNAPSHOT.read_bytes())
    monkeypatch.setattr(lab, "SNAPSHOT", copy)
    return json.loads(copy.read_bytes().removeprefix(b"window.TASK_POLICY = ").removesuffix(b";\n"))


def test_all_conditions_once_and_independent_permissions(evidence):
    flag = (False, True)
    axes = product(
        ("kb-one", "kb-two", "kb-third"),
        (["title"], ["body"], ["title", "body"]),
        flag,
        flag,
        flag,
        ("local-agent", "local-model", "internal-case"),
    )
    for row, key in zip(evidence["cases"], axes, strict=True):
        assert tuple(row[k] for k in KEYS) == key
        resource, fields, active, model, reduced, recipient = key
        # Independent oracle of (document, column) pairs.
        columns = {"title"} if reduced else {"title", "body"}
        destinations = {"local-agent", "local-model"} if model else {"local-agent"}
        broad = set(product(("kb-one", "kb-two"), columns))
        if not active or recipient not in destinations:
            broad.clear()
        narrow = broad & {("kb-one", "title"), ("kb-two", "body")}
        query = {(resource, field) for field in fields}
        assert row["expected"] is row["opa"] is (query <= narrow)
        assert row["union_expected"] is row["union_opa"] is (query <= broad)
    assert sum(r["union_opa"] for r in evidence["cases"]) == 24
    assert lab.offline() == dict(
        conditions=216,
        allow=9,
        deny=207,
        differences=0,
        extra_allow_with_field_union=15,
        policy_sha256=hashlib.sha256(POLICY).hexdigest(),
    )


def test_damage_preserving_case_count_or_totals(evidence):
    rows = evidence["cases"]
    for damaged in (None, {}, evidence | {"policy_sha256": "0" * 64}, evidence | {"schema": "v0"}):
        with pytest.raises(ValueError):
            lab.verify_record(damaged)
    for cases in (rows[1:], rows[::-1], [rows[1], *rows[1:]]):
        with pytest.raises(ValueError):
            lab.verify_record(evidence | {"cases": cases})
    for change in [
        {"active": 0},
        {"opa": 0},
        {"union_opa": 0},
        {"fields": ["body"]},
        {"expected": True, "opa": True},
        {"union_expected": True, "union_opa": True},
        {"debug": 1},
    ]:
        lab.SNAPSHOT.write_text(lab.encode(evidence | {"cases": [rows[0] | change, *rows[1:]]}))
        with pytest.raises(ValueError):
            lab.offline()


@pytest.mark.parametrize(
    "origin",
    [ORIGIN + extra for extra in ("/", "?query", "#fragment")]
    + [
        "http://" + a
        for a in ("localhost:8181", "127.0.0.1:0", "a@127.0.0.1:8181", "192.0.2.1:8181")
    ]
    + ["https://127.0.0.1:8181"],
)
def test_only_exact_loopback_origin_before_any_http(origin):
    with pytest.raises(ValueError):
        lab.capture(origin)


def mock_service(monkeypatch, *, policies=None, fault=None):
    """Replay through the real PolicyEngine. Inspect both POSTs even on identical denies."""
    posted = []
    checks = []

    def route(request):
        assert str(request.url) == ORIGIN + request.url.path
        if request.method == "GET":
            if request.url.path == "/health":
                return httpx.Response(200, json={})
            assert request.url.path == "/v1/policies"
            checks.append(len(posted))
            sources = next(policies) if policies else [POLICY]
            return httpx.Response(200, json={"result": [{"raw": s.decode()} for s in sources]})
        assert request.method == "POST" and request.url.path == "/v1/data/zhiyu/allow"
        data = json.loads(request.content)["input"]
        posted.append(data)
        if fault is not None and len(posted) == 2:
            return fault
        grant = data["grant"]
        resource = data["resource"]["id"]
        defaults = {resource: grant["fields"]}
        fields = grant.get("resource_fields", defaults).get(resource, [])
        allowed = (
            data["active"]
            and resource in grant["resources"]
            and data["recipient"] in grant["recipients"]
            and set(data["fields"]) <= set(fields) & set(grant["fields"])
        )
        return httpx.Response(200, json={"result": allowed})

    def isolated(*, timeout, trust_env):
        assert trust_env is False
        return CLIENT(transport=httpx.MockTransport(route), timeout=timeout, trust_env=False)

    monkeypatch.setattr(httpx, "Client", isolated)
    return posted, checks


def test_live_pair_changes_only_per_resource_binding(evidence, monkeypatch):
    posted, checks = mock_service(monkeypatch)
    assert lab.capture(ORIGIN) == evidence
    assert checks == [0, 432]
    for row, scoped, control in zip(evidence["cases"], posted[::2], posted[1::2], strict=True):
        grant = scoped["grant"]
        assert grant.pop("resource_fields") == {"kb-one": ["title"], "kb-two": ["body"]}
        assert scoped == control
        assert scoped["resource"] == {"id": row["resource"], "purposes": ["support"]}
        assert scoped["purpose"] == grant["purpose"] == "support"
        assert scoped["tool"] == "search_knowledge" and grant["actions"] == [scoped["tool"]]
        assert grant["resources"] == ["kb-one", "kb-two"]
        assert grant["fields"] == (["title"] if row["reduced"] else ["title", "body"])
        assert grant["recipients"] == ["local-agent"] + (["local-model"] if row["model"] else [])
        assert all(scoped[k] == row[k] for k in ("fields", "recipient", "active"))


def test_matching_python_answer_is_not_opa_evidence(monkeypatch):
    posted, _ = mock_service(monkeypatch)
    local = lab.PolicyEngine()
    monkeypatch.setattr(lab.PolicyEngine, "decide", local.decide)
    with pytest.raises(RuntimeError, match="input 1, opa"):
        lab.capture(ORIGIN)
    assert not posted


def test_noncanonical_bytes_on_both_check_paths(monkeypatch):
    original = lab.SNAPSHOT.read_bytes()
    lab.SNAPSHOT.write_bytes(original.replace(b'{"cases":', b'{"cases":[],"cases":', 1))
    with pytest.raises(ValueError):
        lab.offline()
    lab.SNAPSHOT.write_bytes(original.replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError):
        lab.offline()
    mock_service(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["verify_task_policy", "--opa-url", ORIGIN, "--check"])
    with pytest.raises(SystemExit, match="Live response differs"):
        lab.main()


@pytest.mark.parametrize("policies", [[], [POLICY, POLICY], [POLICY + b"\n"]])
def test_unexpected_policy_sources(monkeypatch, policies):
    posted, _ = mock_service(monkeypatch, policies=iter([policies]))
    with pytest.raises(RuntimeError):
        lab.capture(ORIGIN)
    assert not posted


@pytest.mark.parametrize(
    "fault",
    [
        httpx.Response(503),
        httpx.Response(307, headers={"Location": ORIGIN + "/other"}),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"result": 0}),
        httpx.Response(200, json={"result": True}),
        None,
    ],
)
def test_failures_do_not_publish_a_deny_or_a_partial_capture(monkeypatch, fault):
    # The first control decision should be false. An unavailable service can also return false.
    before = b"previous capture"
    lab.SNAPSHOT.write_bytes(before)
    posted, _ = mock_service(monkeypatch, policies=iter([[POLICY], []]), fault=fault)
    monkeypatch.setattr(
        sys, "argv", ["verify_task_policy", "--opa-url", ORIGIN, "--write-snapshot"]
    )
    with pytest.raises(RuntimeError):
        lab.main()
    assert len(posted) == (2 if fault is not None else 432)
    assert lab.SNAPSHOT.read_bytes() == before
