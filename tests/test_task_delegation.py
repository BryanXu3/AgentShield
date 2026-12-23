"""Exercise a scoped task from issuance through PEP, egress and case isolation."""

import time
from copy import deepcopy

import pytest
from test_platform_control import header, incident, post, read
from test_platform_governance import publish

from agentshield_lab.platform.delegation import compile_scope, fields_for
from agentshield_lab.platform.policy import PolicyEngine


def task(fields, *, uses=(), ttl=300, purpose="support", case=None, mode="evidence"):
    subset = {"fields": fields, "uses": list(uses), "ttl_seconds": ttl}
    payload = {"agent": "triage", "resources": list(fields), "purpose": purpose, "scope": subset}
    if case:
        payload["incident_id"] = case
        subset["event_scope"] = mode
    return payload


def issue(product, payload):
    _, client, tokens = product
    resp = post(client, "/grants", payload, tokens["operator"])
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_read_only_region_needs_neither_inference_nor_outbound_report(product):
    _, client, tokens = product
    now = time.time()
    delegation = issue(product, task({"C-0000001": ["region"]}, ttl=120))
    grant = delegation["grant"]
    assert grant["actions"] == ["query_customer"]
    assert grant["recipients"] == ["local-agent"]
    assert grant["fields"] == ["region"]
    assert grant["scope_mode"] == "task" and grant["ttl_seconds"] == 120
    assert now + 120 <= grant["expires"] <= time.time() + 120
    result = read(product, delegation, arguments={"resource": "C-0000001", "fields": ["region"]})
    obj = result.json()["object"]
    assert list(obj["content"]) == ["region"]
    assert read(product, delegation).status_code == 403
    assert (
        post(
            client,
            "/model",
            {
                "grant_id": grant["id"],
                "objects": [obj["id"]],
                "prompt": "核对地区",
                "model": "qwen3:8b",
            },
            delegation["access_token"],
        ).status_code
        == 403
    )
    for target in (
        "local-agent",
        "local-model",
        "local-embedding",
        "internal-case",
        "internal-analytics",
    ):
        assert (
            post(
                client,
                "/actions",
                {
                    "grant_id": grant["id"],
                    "objects": [obj["id"]],
                    "action": "export_report",
                    "recipient": target,
                },
                tokens["operator"],
            ).status_code
            == 403
        )
    assert not client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()[
        "approvals"
    ]


def knowledge(product, auth, resource, fields, query="", retrieval="lexical"):
    return read(
        product,
        auth,
        "search_knowledge",
        {"resource": resource, "fields": fields, "query": query, "retrieval": retrieval},
    )


def test_common_column_names_do_not_combine_access_across_resources(product):
    app, client, tokens = product
    publish(product)
    delegation = issue(product, task({"knowledge-support": ["title"], "kb-internal-v1": ["body"]}))
    grant = delegation["grant"]
    assert set(grant["fields"]) == {"title", "body"}
    assert knowledge(product, delegation, "kb-internal-v1", ["title"]).status_code == 403
    assert knowledge(product, delegation, "knowledge-support", ["body"]).status_code == 403
    assert (
        knowledge(product, delegation, "knowledge-support", ["title"], "重复扣款").json()["object"][
            "content"
        ]
        == []
    )
    assert knowledge(product, delegation, "knowledge-support", ["title"], "退款").json()["object"][
        "content"
    ] == [{"title": "退款政策"}]
    assert knowledge(product, delegation, "kb-internal-v1", ["body"], "退款").status_code == 200
    assert (
        knowledge(product, delegation, "kb-internal-v1", ["body"], "退款", "semantic").status_code
        == 403
    )
    assert len(app.state.store.page("alpha", "object")) == 3
    endpoint = f"/grants/{grant['id']}/narrow"
    assert (
        post(
            client,
            endpoint,
            {"resource_fields": {"kb-internal-v1": ["title"], "knowledge-support": ["body"]}},
            tokens["operator"],
        ).status_code
        == 403
    )
    restricted = {"kb-internal-v1": ["body"], "knowledge-support": []}
    assert (
        post(client, endpoint, {"resource_fields": restricted}, tokens["operator"]).status_code
        == 200
    )
    assert knowledge(product, delegation, "kb-internal-v1", ["body"]).status_code in (401, 403)
    new = post(client, f"/grants/{grant['id']}/token", {}, tokens["operator"]).json()
    new["grant"] = grant
    assert knowledge(product, new, "knowledge-support", ["title"]).status_code == 403
    assert knowledge(product, new, "kb-internal-v1", ["body"]).status_code == 200


def test_investigation_can_use_only_the_single_linked_record(product):
    _, client, tokens = product
    incident(product)
    cases = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()[
        "incidents"
    ]
    target = next(c for c in cases if c["rule"] == "bulk_data_access")
    assert len(target["evidence"]) == 1
    args = {"resource": "security-events", "fields": ["event_id", "category"]}
    payload = task({"security-events": args["fields"]}, purpose="investigation", case=target["id"])
    delegation = issue(product, payload)
    result = read(product, delegation, "query_events", args)
    assert result.status_code == 200
    obj = result.json()["object"]
    assert obj["content"] == [{"event_id": "read", "category": "read"}]
    assert (
        len(obj["source_refs"]) == 1
        and target["evidence"][0]["source_version"] in obj["source_refs"][0]
    )
    assert read(product, delegation, "query_events", args | {"actor": "other"}).status_code == 403
    assert read(product, delegation, "query_events", args | {"limit": False}).status_code == 400
    payload["scope"]["event_scope"] = "window"
    window = issue(product, payload)
    result = read(product, window, "query_events", args)
    assert {v["event_id"] for v in result.json()["object"]["content"]} == {
        "read",
        "login",
        "egress",
    }


def test_lexical_and_semantic_permissions_survive_only_as_a_complete_field_pair(product):
    _, client, tokens = product
    auth = issue(product, task({"knowledge-support": ["title", "body"]}, uses=["embedding"]))
    grant_id = auth["grant"]["id"]
    response = post(client, f"/grants/{grant_id}/narrow", {"fields": ["title"]}, tokens["operator"])
    assert response.status_code == 200
    updated = post(client, f"/grants/{grant_id}/token", {}, tokens["operator"]).json()
    updated["grant"] = auth["grant"]
    assert (
        knowledge(product, updated, "knowledge-support", ["title"], "退款", "semantic").status_code
        == 403
    )
    assert knowledge(product, updated, "knowledge-support", ["title"], "退款").status_code == 200


@pytest.mark.parametrize(
    "update",
    [{"ttl_seconds": value} for value in (-1, True, 0, 1, 59, 901, 10000, "60", 300.0)]
    + [
        {"uses": ["share"]},
        {"uses": ["model", "model"]},
        {"uses": "model"},
        {"uses": ["embedding"]},
        {"event_scope": "window"},
        {"fields": {"ref": ["region"]}},
        {"fields": {}},
        {"fields": {"ref": ["x"], "C-0000001": ["region"]}},
        {"fields": {"C-0000001": ["region", "region"]}},
        {"fields": {"C-0000001": []}},
        {"fields": {"C-0000001": ["extra"]}},
        {"fields": None},
    ],
)
def test_bad_scope_never_falls_back_to_an_implicit_grant(update):
    request = task({"C-0000001": ["region"]})
    request["scope"].update(update)
    registry = {
        "C-0000001": {"type": "customer", "actions": ["query_customer"], "fields": ["region"]}
    }
    with pytest.raises((ValueError, PermissionError)):
        compile_scope(request, registry)


def test_explicit_log_access_cannot_be_issued_without_scope(product):
    _, client, tokens = product
    payload = task({"security-events": ["time"]}, purpose="investigation")
    for mode in ("all", "window", "evidence", None):
        payload["scope"]["event_scope"] = mode
        assert post(client, "/grants", payload, tokens["operator"]).status_code == 400
    assert not client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()[
        "grants"
    ]


def test_reference_does_not_assume_a_shared_column_or_a_missing_entry_is_valid():
    grant = {
        "purpose": "support",
        "resources": ["A", "B"],
        "fields": ["title", "body"],
        "actions": ["search_knowledge"],
        "recipients": ["local-agent"],
        "resource_fields": {"A": ["title"], "B": ["body"]},
    }
    request = {
        "grant": grant,
        "resource": {"id": "A", "purposes": ["support"]},
        "tool": "search_knowledge",
        "fields": ["title"],
        "purpose": "support",
        "recipient": "local-agent",
        "active": True,
    }
    assert PolicyEngine.reference(request)
    for change in ({"resource_fields": {}}, {"fields": ["body"]}, {"resources": ["B"]}):
        test = deepcopy(request)
        test["grant"].update(change)
        assert not PolicyEngine.reference(test)
    assert fields_for(grant, "missing") == set()
