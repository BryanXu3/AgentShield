"""Investigation tool authority, case isolation and stale narrative regressions."""

import time

import pytest
from test_platform_control import emit, header, incident, post, read

from agentshield_lab.platform.store import Store


def test_case_grant_fixes_actor_and_time_window(product):
    case = incident(product)
    emit(
        product,
        "database",
        [
            {
                "event_id": "other",
                "timestamp": time.time() - 90,
                "category": "read",
                "actor_id": "reviewer",
                "rows": 1,
            },
            {
                "event_id": "old",
                "timestamp": time.time() - 7200,
                "category": "read",
                "actor_id": "operator",
                "rows": 1,
            },
        ],
    )
    _, client, tokens = product
    d = post(
        client,
        "/grants",
        {
            "agent": "investigator",
            "purpose": "investigation",
            "resources": ["security-events"],
            "incident_id": case["id"],
        },
        tokens["operator"],
    ).json()
    args = {"resource": "security-events", "fields": ["event_id", "actor"], "limit": 100}
    result = read(product, d, "query_events", args)
    assert result.status_code == 200, result.text
    assert {e["event_id"] for e in result.json()["object"]["content"]} == {
        "login",
        "read",
        "egress",
    }
    assert read(product, d, "query_events", {**args, "actor": "reviewer"}).status_code == 403


def test_agent_tool_loop_denies_mutation_and_preserves_lineage(product, monkeypatch):
    case = incident(product)
    app, client, tokens = product
    calls = iter(
        [
            {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {"function": {"name": "revoke_grant", "arguments": {}}},
                        {"function": {"name": "query_actor_events", "arguments": {"limit": 10}}},
                    ],
                }
            },
            {
                "message": {
                    "role": "assistant",
                    "content": "需要核实外发目的；test@example.invalid",
                },
                "eval_count": 9,
            },
        ]
    )

    async def ready(*_):
        return {}

    async def chat(*_, **kwargs):
        assert {t["function"]["name"] for t in kwargs["tools"]} == {
            "get_incident",
            "get_subject_status",
            "query_actor_events",
        }
        return next(calls)

    monkeypatch.setattr("agentshield_lab.platform.model_bridge.ModelService.ready", ready)
    monkeypatch.setattr("agentshield_lab.platform.model_bridge.ModelService.chat", chat)
    response = post(
        client,
        "/incidents/" + case["id"] + "/investigate",
        {"model": "qwen3:14b"},
        tokens["operator"],
    )
    assert response.status_code == 200, response.text
    record = response.json()
    assert [t["status"] for t in record["agent_tools"]] == ["denied", "allowed"]
    assert "test@example.invalid" not in record["summary"] and record["effects"] == []
    assert record["usage"]["eval_count"] == 9 and not record["narrative_verified"]
    with app.state.store.connect() as db:
        obj = Store.get(db, "alpha", "object", record["data_object_id"])
        assert len(obj["parents"]) == 2 and len(obj["source_refs"]) == 3
        assert Store.get(db, "alpha", "grant", record["agent_grant"])["active"]
    assert (
        len(client.get("/api/platform/investigations", headers=header(tokens["operator"])).json())
        == 1
    )
    post(
        client, "/grants/" + record["agent_grant"] + "/narrow", {"actions": []}, tokens["operator"]
    )
    assert (
        client.get("/api/platform/investigations", headers=header(tokens["operator"])).json() == []
    )


def test_revocation_during_agent_generation_withholds_summary(product, monkeypatch):
    case = incident(product)
    app, client, tokens = product

    async def ready(*_):
        return {}

    async def chat(*_, **__):
        with app.state.store.connect(write=True) as db:
            for grant in Store.all(db, "alpha", "grant"):
                grant["active"] = False
                Store.put(db, "alpha", "grant", grant["id"], grant)
        return {"message": {"role": "assistant", "content": "stale evidence"}}

    monkeypatch.setattr("agentshield_lab.platform.model_bridge.ModelService.ready", ready)
    monkeypatch.setattr("agentshield_lab.platform.model_bridge.ModelService.chat", chat)
    response = post(
        client,
        "/incidents/" + case["id"] + "/investigate",
        {"model": "qwen3:14b"},
        tokens["operator"],
    )
    assert response.status_code == 403
    assert app.state.store.page("alpha", "investigation") == []


def test_stale_human_identity_cannot_change_policy(product):
    app, _, tokens = product
    identity = app.state.identity.authenticate(tokens["operator"])
    with app.state.store.connect(write=True) as db:
        row = Store.get(db, "alpha", "subject", "operator")
        row["roles"] = ["analyst"]
        Store.put(db, "alpha", "subject", "operator", row)
    with pytest.raises(PermissionError):
        app.state.control.telemetry.register(identity, "stale", "database")
    assert app.state.store.page("alpha", "source") == []


def test_expired_grant_content_hidden_in_snapshot_and_disabled_subject_rejected(product):
    app, client, tokens = product
    from test_platform_control import grant

    delegation = grant(product)
    obj = read(product, delegation).json()["object"]
    with app.state.store.connect(write=True) as db:
        row = Store.get(db, "alpha", "grant", delegation["grant"]["id"])
        row["expires"] = time.time() - 1
        Store.put(db, "alpha", "grant", row["id"], row)
    snapshot = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()
    stale = next(o for o in snapshot["objects"] if o["id"] == obj["id"])
    assert not stale["valid"] and "content" not in stale
    assert (
        post(
            client,
            "/subjects",
            {"subject": "analyst", "roles": ["analyst"], "active": False},
            tokens["operator"],
        ).status_code
        == 200
    )
    assert (
        client.get("/api/platform/snapshot", headers=header(tokens["analyst"])).status_code == 401
    )


def test_empty_agent_cannot_mint_a_human_authority_token(product):
    app, client, tokens = product
    response = post(
        client,
        "/grants",
        {"agent": "", "purpose": "support", "resources": ["C-0000001"]},
        tokens["operator"],
    )
    assert response.status_code == 400
    assert "non-empty Agent identity" in response.text
    assert app.state.store.page("alpha", "grant") == []
