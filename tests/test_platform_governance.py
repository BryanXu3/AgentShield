"""Versioned policy management, encrypted knowledge and ACL-before-embedding."""

import json
import time

from test_platform_control import emit, grant, header, post, read


def publish(product, roles=None):
    _, client, tokens = product
    response = post(
        client,
        "/resources/knowledge",
        {
            "id": "kb-internal-v1",
            "classification": "confidential",
            "roles": roles or ["requester"],
            "purposes": ["support"],
            "documents": [
                {
                    "id": "policy",
                    "title": "退款流程",
                    "body": "请复核退款。联系 private-knowledge@secret.invalid",
                },
                {"id": "other", "title": "工单更新", "body": "记录业务处理状态。"},
            ],
        },
        tokens["operator"],
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_detection_policy_revision_and_role_boundary(product):
    _, client, tokens = product
    payload = {"revision": 0, "bulk_rows": 250, "egress_bytes": 20000, "window_seconds": 600}
    assert post(client, "/policy", payload, tokens["analyst"]).status_code == 403
    result = post(client, "/policy", payload, tokens["operator"])
    assert result.status_code == 200 and result.json()["revision"] == 1
    assert post(client, "/policy", payload, tokens["operator"]).status_code == 400
    assert (
        post(
            client, "/policy", {**payload, "revision": 1, "bulk_rows": True}, tokens["operator"]
        ).status_code
        == 400
    )
    emit(
        product,
        "application",
        [{"timestamp": time.time(), "category": "read", "actor_id": "operator", "rows": 200}],
    )
    snapshot = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()
    assert snapshot["incidents"] == []


def test_collector_rotation_and_disable_invalidate_old_credential(product):
    _, client, tokens = product
    raw = {"timestamp": time.time(), "category": "read", "event_id": "once"}
    source, _ = emit(product, "application", [raw])
    endpoint = "/api/platform/ingest/alpha/" + source["id"]
    rotated = post(client, f"/sources/{source['id']}/rotate", {}, tokens["operator"])
    assert rotated.status_code == 200
    assert (
        client.post(
            endpoint, json={"events": [raw]}, headers={"X-Collector-Token": source["token"]}
        ).status_code
        == 403
    )
    token = rotated.json()["token"]
    assert (
        client.post(endpoint, json={"events": [raw]}, headers={"X-Collector-Token": token}).json()[
            "duplicate"
        ]
        == 1
    )
    assert (
        post(
            client, f"/sources/{source['id']}/rotate", {"active": False}, tokens["operator"]
        ).status_code
        == 200
    )
    assert (
        client.post(
            endpoint, json={"events": [raw]}, headers={"X-Collector-Token": token}
        ).status_code
        == 403
    )


def test_knowledge_encrypted_and_inventory_cannot_copy_documents(product):
    app, client, tokens = product
    resource = publish(product)
    assert "documents" not in resource and "sealed_documents" not in resource
    record = app.state.store.page("alpha", "resource")
    assert "private-knowledge" not in json.dumps(record)
    snapshot = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).text
    assert "private-knowledge" not in snapshot and "sealed_documents" not in snapshot
    delegation = grant(product, ["kb-internal-v1"])
    result = read(
        product,
        delegation,
        "search_knowledge",
        {"resource": "kb-internal-v1", "fields": ["body"], "query": "退款"},
    )
    assert result.status_code == 200 and "private-knowledge" not in result.text
    assert "EMAIL_ADDRESS" in result.text


def test_semantic_search_filters_and_redacts_before_embedding(product, monkeypatch):
    publish(product)
    delegation = grant(product, ["kb-internal-v1"])
    calls = []

    async def embed(_self, *, model, inputs):
        calls.append(inputs)
        return [[1.0, 0.0] for _ in inputs]

    monkeypatch.setattr("agentshield_lab.platform.model_bridge.ModelService.embed", embed)
    result = read(
        product,
        delegation,
        "search_knowledge",
        {
            "resource": "kb-internal-v1",
            "fields": ["title", "body"],
            "query": "退款",
            "retrieval": "semantic",
        },
    )
    assert result.status_code == 200, result.text
    assert len(calls) == 1 and len(calls[0]) == 3
    assert "private-knowledge" not in json.dumps(calls)
    forbidden = read(
        product,
        delegation,
        "search_knowledge",
        {
            "resource": "knowledge-support",
            "fields": ["body"],
            "query": "退款",
            "retrieval": "semantic",
        },
    )
    assert forbidden.status_code == 403 and len(calls) == 1


def test_retiring_resource_revokes_tokens_and_derived_context(product):
    app, client, tokens = product
    publish(product)
    delegation = grant(product, ["kb-internal-v1"])
    obj = read(
        product,
        delegation,
        "search_knowledge",
        {"resource": "kb-internal-v1", "fields": ["body"], "query": "退款"},
    ).json()["object"]
    derived = post(
        client,
        "/derive",
        {"grant_id": delegation["grant"]["id"], "parents": [obj["id"]], "text": "derived"},
        tokens["operator"],
    )
    assert derived.status_code == 200
    result = post(client, "/resources/kb-internal-v1/retire", {}, tokens["operator"])
    assert (
        result.status_code == 200 and delegation["grant"]["id"] in result.json()["revoked_grants"]
    )
    assert (
        read(
            product,
            delegation,
            "search_knowledge",
            {"resource": "kb-internal-v1", "fields": ["body"], "query": "退款"},
        ).status_code
        == 403
    )
    assert all(not obj["valid"] for obj in app.state.store.page("alpha", "object"))
