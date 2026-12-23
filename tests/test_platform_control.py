"""Actual HTTP boundary, evidence correlation, reviewed effects and restart regressions."""

from __future__ import annotations

import concurrent.futures
import json
import time

import pytest
from cryptography.exceptions import InvalidTag

from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.store import Store


def header(token):
    return {"Authorization": "Bearer " + token}


def post(client, path, payload, token):
    return client.post("/api/platform" + path, json=payload, headers=header(token))


def grant(product, resources=None, purpose="support", user="operator"):
    _, client, tokens = product
    response = post(
        client,
        "/grants",
        {
            "agent": "support-agent",
            "purpose": purpose,
            "resources": resources or ["C-0000001", "knowledge-support"],
        },
        tokens[user],
    )
    assert response.status_code == 200, response.text
    return response.json()


def read(product, delegation, tool="query_customer", arguments=None):
    _, client, _ = product
    return post(
        client,
        "/gateway",
        {
            "grant_id": delegation["grant"]["id"],
            "tool": tool,
            "arguments": arguments or {"resource": "C-0000001", "fields": ["segment", "region"]},
        },
        delegation["access_token"],
    )


def emit(product, kind, events):
    _, client, tokens = product
    source_id = kind + "-" + str(time.time_ns())
    source = post(client, "/sources", {"id": source_id, "kind": kind}, tokens["operator"])
    assert source.status_code == 200, source.text
    source = source.json()
    response = client.post(
        "/api/platform/ingest/alpha/" + source_id,
        headers={"X-Collector-Token": source["token"]},
        json={"events": events},
    )
    assert response.status_code == 200, response.text
    return source, response.json()


def incident(product):
    _, client, tokens = product
    now = time.time()
    post(
        client,
        "/bindings",
        {"ip": "10.7.0.5", "actor": "operator", "valid_from": now - 600, "valid_until": now},
        tokens["operator"],
    )
    emit(
        product,
        "identity",
        [
            {
                "event_id": "login",
                "timestamp": now - 180,
                "category": "login",
                "actor_id": "operator",
                "anomalous": True,
            }
        ],
    )
    emit(
        product,
        "database",
        [
            {
                "event_id": "read",
                "timestamp": now - 120,
                "category": "read",
                "actor_id": "operator",
                "rows": 500,
            }
        ],
    )
    emit(
        product,
        "zeek",
        [
            {
                "event_id": "egress",
                "ts": now - 60,
                "id.orig_h": "10.7.0.5",
                "id.resp_h": "2fff:24:8::16",
                "orig_bytes": 30000,
            }
        ],
    )
    snapshot = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()
    return next(i for i in snapshot["incidents"] if i["rule"] == "login_bulk_external_egress")


def action(product, delegation, *, obj=None, incident_id=None):
    _, client, tokens = product
    payload = {
        "grant_id": delegation["grant"]["id"],
        "action": "export_report" if obj else "revoke_grant",
        "objects": [obj["id"]] if obj else [],
        "recipient": "internal-case",
        "incident_id": incident_id or "",
    }
    response = post(client, "/actions", payload, tokens["operator"])
    assert response.status_code == 200, response.text
    return response.json()


def approve(product, request):
    _, client, tokens = product
    response = post(
        client,
        f"/actions/{request['id']}/review",
        {"binding": request["binding"]},
        tokens["reviewer"],
    )
    assert response.status_code == 200, response.text


def test_read_requires_delegation_and_uses_original_pep(product):
    app, client, tokens = product
    delegation = grant(product)
    assert read(product, delegation).json()["object"]["content"] == {
        "segment": "plus",
        "region": "west",
    }
    assert (
        post(
            client,
            "/gateway",
            {
                "grant_id": delegation["grant"]["id"],
                "tool": "query_customer",
                "arguments": {"resource": "C-0000001", "fields": ["segment"]},
            },
            tokens["operator"],
        ).status_code
        == 403
    )
    assert app.state.store.page("alpha", "object")[0]["purpose"] == "support"


@pytest.mark.parametrize(
    "arguments",
    [
        {"resource": "C-0000001", "fields": ["email"]},
        {"resource": "C-0000005", "fields": ["segment"]},
        {"resource": "C-0000001", "fields": ["segment"], "tenant": "beta"},
        {"resource": "C-0000001", "fields": "segment"},
        {"resource": "C-0000001", "fields": []},
    ],
)
def test_gateway_scope_and_argument_attacks(product, arguments):
    delegation = grant(product)
    assert read(product, delegation, arguments=arguments).status_code in {400, 403}


def test_real_presidio_before_model_and_resource_inventory(product):
    _, client, tokens = product
    delegation = grant(product)
    response = read(
        product,
        delegation,
        "search_knowledge",
        {"resource": "knowledge-support", "fields": ["title", "body"], "query": "退款"},
    )
    assert response.status_code == 200, response.text
    text = json.dumps(response.json(), ensure_ascii=False)
    assert "test@example.invalid" not in text and "13800138000" not in text
    assert "EMAIL_ADDRESS" in text and "CN_PHONE" in text
    inventory = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()
    assert all("documents" not in r for r in inventory["resources"])


def test_telemetry_dedup_collision_and_encrypted_raw(product):
    app, client, _ = product
    raw = {
        "event_id": "evt",
        "timestamp": time.time(),
        "category": "read",
        "actor_id": "operator",
        "message": "private-person@secret.invalid",
        "rows": 2,
    }
    source, first = emit(product, "database", [raw])
    endpoint = "/api/platform/ingest/alpha/" + source["id"]
    headers = {"X-Collector-Token": source["token"]}
    second = client.post(endpoint, headers=headers, json={"events": [raw]}).json()
    assert first["accepted"] == 1 and second["duplicate"] == 1
    collision = client.post(
        endpoint, headers=headers, json={"events": [{**raw, "rows": 400}]}
    ).json()
    assert collision["quarantined"] == 1
    assert (
        client.post(
            endpoint, headers={"X-Collector-Token": "wrong"}, json={"events": [raw]}
        ).status_code
        == 403
    )
    with app.state.store.connect() as db:
        row = db.execute("SELECT raw,payload FROM events").fetchone()
        assert b"private-person@secret.invalid" not in row["raw"]
        assert "private-person@secret.invalid" not in row["payload"]
        assert app.state.store.unseal("alpha", source["id"], "evt", row["raw"]) == raw
        with pytest.raises(InvalidTag):
            app.state.store.unseal("beta", source["id"], "evt", row["raw"])


def test_cross_tenant_event_and_error_text_quarantined(product):
    app, _, _ = product
    _, result = emit(
        product,
        "application",
        [
            {"event_id": "foreign", "tenant": "beta", "timestamp": time.time(), "category": "read"},
            {
                "event_id": "bad-ip",
                "timestamp": time.time(),
                "category": "egress",
                "dest_ip": "private-person@secret.invalid",
            },
        ],
    )
    assert result["quarantined"] == 2 and result["accepted"] == 0
    assert "private-person" not in json.dumps(app.state.store.page("alpha", "dead_letter"))


def test_out_of_order_events_recompute_by_event_time(product):
    app, _, _ = product
    now = time.time()
    raw = [
        {
            "event_id": "third",
            "timestamp": now - 10,
            "category": "egress",
            "actor_id": "operator",
            "dest_ip": "2fff:24:8::16",
            "bytes": 30000,
        },
        {
            "event_id": "second",
            "timestamp": now - 20,
            "category": "read",
            "actor_id": "operator",
            "rows": 300,
        },
        {
            "event_id": "first",
            "timestamp": now - 30,
            "category": "login",
            "actor_id": "operator",
            "anomalous": True,
        },
    ]
    _, result = emit(product, "application", raw)
    assert result["late"] == 2
    assert any(
        i["rule"] == "login_bulk_external_egress" for i in app.state.store.page("alpha", "incident")
    )


def test_unmapped_network_cannot_assert_identity(product):
    app, _, _ = product
    _, _ = emit(
        product,
        "zeek",
        [
            {
                "ts": time.time(),
                "uid": "unmapped",
                "actor_id": "operator",
                "id.orig_h": "10.99.0.1",
                "id.resp_h": "2fff:24:8::16",
                "orig_bytes": 30000,
            }
        ],
    )
    row = app.state.control.telemetry.query("alpha")[0]
    assert row["actor"] == "" and row["attribution"] == "unattributed"


def test_event_correlation_readonly_investigation_and_reviewed_revocation(product):
    app, client, tokens = product
    delegation = grant(product)
    obj = read(product, delegation).json()["object"]
    derived = post(
        client,
        "/derive",
        {"grant_id": delegation["grant"]["id"], "parents": [obj["id"]], "text": "summary"},
        tokens["operator"],
    )
    assert derived.status_code == 200
    case = incident(product)
    investigation = post(client, f"/incidents/{case['id']}/investigate", {}, tokens["analyst"])
    assert investigation.status_code == 200, investigation.text
    assert (
        investigation.json()["effects"] == [] and investigation.json()["framework"] == "langgraph"
    )
    request = action(product, delegation, incident_id=case["id"])
    assert (
        post(
            client,
            f"/actions/{request['id']}/execute",
            {"binding": request["binding"]},
            tokens["operator"],
        ).status_code
        == 403
    )
    approve(product, request)
    result = post(
        client,
        f"/actions/{request['id']}/execute",
        {"binding": request["binding"]},
        tokens["operator"],
    )
    assert result.status_code == 200, result.text
    assert len(result.json()["invalidated"]) == 2
    assert read(product, delegation).status_code == 403
    snapshot = app.state.control.snapshot(app.state.identity.authenticate(tokens["operator"]))
    assert all(not o["valid"] and "content" not in o for o in snapshot["objects"])


def test_changed_approval_binding_never_executes(product):
    _, client, tokens = product
    delegation = grant(product)
    obj = read(product, delegation).json()["object"]
    request = action(product, delegation, obj=obj)
    assert (
        post(
            client, f"/actions/{request['id']}/review", {"binding": "changed"}, tokens["reviewer"]
        ).status_code
        == 403
    )
    approve(product, request)
    assert (
        post(
            client, f"/actions/{request['id']}/review", {"binding": "changed"}, tokens["reviewer"]
        ).status_code
        == 403
    )
    assert (
        post(
            client, f"/actions/{request['id']}/execute", {"binding": "changed"}, tokens["operator"]
        ).status_code
        == 403
    )


def test_concurrent_execution_has_one_local_receipt(product):
    app, _, tokens = product
    delegation = grant(product)
    obj = read(product, delegation).json()["object"]
    request = action(product, delegation, obj=obj)
    approve(product, request)
    actor = app.state.identity.authenticate(tokens["operator"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(
            pool.map(
                lambda _: app.state.control.execute(actor, request["id"], request["binding"]),
                range(12),
            )
        )
    assert all(r == outcomes[0] for r in outcomes)
    assert len({r["id"] for r in outcomes}) == 1
    assert len(app.state.store.page("alpha", "delivery")) == 1
    assert len(app.state.store.page("alpha", "receipt")) == 1


def test_narrow_invalidates_old_token_and_pending_approval(product):
    _, client, tokens = product
    delegation = grant(product)
    obj = read(product, delegation).json()["object"]
    request = action(product, delegation, obj=obj)
    response = post(
        client,
        f"/grants/{delegation['grant']['id']}/narrow",
        {"fields": ["segment"]},
        tokens["operator"],
    )
    assert response.status_code == 200
    assert read(product, delegation).status_code == 403
    assert (
        post(
            client,
            f"/actions/{request['id']}/review",
            {"binding": request["binding"]},
            tokens["reviewer"],
        ).status_code
        == 403
    )


def test_roles_and_source_secrets_not_trusted_from_token_or_inventory(product):
    app, client, tokens = product
    assert (
        post(client, "/sources", {"id": "forbidden", "kind": "zeek"}, tokens["analyst"]).status_code
        == 403
    )
    emit(product, "application", [{"timestamp": time.time(), "category": "read"}])
    snap = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).text
    assert "token_hash" not in snap and "password_hash" not in snap
    with app.state.store.connect(write=True) as db:
        subject = Store.get(db, "alpha", "subject", "operator")
        subject["roles"] = ["requester"]
        Store.put(db, "alpha", "subject", "operator", subject)
    assert (
        post(
            client, "/sources", {"id": "removed-role", "kind": "zeek"}, tokens["operator"]
        ).status_code
        == 403
    )


def test_existing_delegation_invalid_after_subject_role_change(product):
    app, client, tokens = product
    delegation = grant(product)
    post(
        client,
        "/subjects",
        {"subject": "operator", "roles": ["requester", "admin"]},
        tokens["operator"],
    )
    assert read(product, delegation).status_code == 403


def test_jwt_corruption_origin_and_body_limits(product):
    _, client, tokens = product
    assert client.get("/api/platform/snapshot").status_code == 401
    assert (
        client.get(
            "/api/platform/snapshot", headers=header(tokens["operator"][:-4] + "xxxx")
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/api/platform/snapshot",
            headers={**header(tokens["operator"]), "Origin": "https://evil.invalid"},
        ).status_code
        == 403
    )
    assert client.post("/api/platform/login", content=b"x" * 2_000_001).status_code == 413
    assert client.get("/../issuer.key").status_code == 404


def test_approval_checkpoint_survives_restart(product):
    app, client, tokens = product
    delegation = grant(product)
    obj = read(product, delegation).json()["object"]
    request = action(product, delegation, obj=obj)
    from agentshield_lab.platform.workflows import Workflows

    restarted = Workflows(app.state.control)
    reviewer = app.state.identity.authenticate(tokens["reviewer"])
    assert restarted.review(reviewer, request["id"], request["binding"])["status"] == "approved"


def test_tenant_isolation_in_api_and_collector(product):
    app, client, tokens = product
    with app.state.store.connect(write=True) as db:
        Store.put(
            db,
            "beta",
            "subject",
            "foreign",
            {"id": "foreign", "active": True, "roles": ["analyst"]},
        )
    token = app.state.identity.token(Identity("beta", "foreign", ("analyst",)))
    incident(product)
    assert client.get("/api/platform/events", headers=header(token)).json() == []
    assert client.get("/api/platform/snapshot", headers=header(token)).json()["incidents"] == []


def test_traces_do_not_store_request_content(product):
    app, _, _ = product
    delegation = grant(product)
    read(product, delegation)
    spans = app.state.store.page("alpha", "span")
    assert any(s["name"] == "gateway.call" for s in spans)
    assert all(set(s["attributes"]) <= {"tenant", "operation", "status"} for s in spans)


def _pending_report(product):
    delegation = grant(product)
    return action(product, delegation, obj=read(product, delegation).json()["object"])


def _change_person(product, subject, roles, *, active=True):
    _, client, tokens = product
    response = post(
        client,
        "/subjects",
        {"subject": subject, "roles": roles, "active": active},
        tokens["operator"],
    )
    assert response.status_code == 200, response.text


def _participant_status(product, request):
    _, client, tokens = product
    data = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()
    return next(a["participant_status"] for a in data["approvals"] if a["id"] == request["id"])


def _execute_report(product, request):
    _, client, tokens = product
    return post(
        client,
        f"/actions/{request['id']}/execute",
        {"binding": request["binding"]},
        tokens["operator"],
    )


@pytest.mark.parametrize("change", ("disabled", "transferred", "restored", "legacy"))
def test_execute_requires_reviewers_current_authority(product, change):
    app, _, _ = product
    request = _pending_report(product)
    approve(product, request)
    assert _participant_status(product, request) == "current"
    if change == "legacy":
        with app.state.control.store.connect(write=True) as db:
            old = Store.get(db, "alpha", "approval", request["id"])
            old.pop("approver_revision")
            Store.put(db, "alpha", "approval", request["id"], old)
    elif change == "disabled":
        _change_person(product, "reviewer", ["approver"], active=False)
    else:
        _change_person(product, "reviewer", ["requester"])
        if change == "restored":
            _change_person(product, "reviewer", ["approver"])
    assert _participant_status(product, request) == "approver_changed"
    assert _execute_report(product, request).status_code == 403
    with app.state.control.store.connect() as db:
        for table in ("receipt", "delivery"):
            assert Store.get(db, "alpha", table, request["id"]) is None


def test_changed_reviewer_cannot_restore_old_approval_by_retry(product):
    _, client, tokens = product
    request = _pending_report(product)
    approve(product, request)
    _change_person(product, "reviewer", ["approver", "requester"])
    assert (
        post(
            client,
            f"/actions/{request['id']}/review",
            {"binding": request["binding"]},
            tokens["reviewer"],
        ).status_code
        == 403
    )
    assert _execute_report(product, request).status_code == 403
    fresh = _pending_report(product)
    approve(product, fresh)
    assert _execute_report(product, fresh).json()["state"] == "delivered"


def test_completed_report_has_one_receipt_across_reviewer_change(product):
    app, _, _ = product
    request = _pending_report(product)
    approve(product, request)
    before = _execute_report(product, request)
    assert before.status_code == 200
    _change_person(product, "reviewer", ["requester"])
    assert _participant_status(product, request) == "closed"
    assert _execute_report(product, request).json() == before.json()
    with app.state.control.store.connect() as db:
        assert len(Store.all(db, "alpha", "delivery")) == 1


def test_requester_change_prevents_first_approval(product):
    _, client, tokens = product
    request = _pending_report(product)
    _change_person(product, "operator", ["admin", "requester"])
    assert _participant_status(product, request) == "requester_changed"
    assert (
        post(
            client,
            f"/actions/{request['id']}/review",
            {"binding": request["binding"]},
            tokens["reviewer"],
        ).status_code
        == 403
    )
