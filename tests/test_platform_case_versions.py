"""A recycled event ID must not restore old cases, investigations or responses."""

import time

import pytest
from test_platform_control import action, approve, emit, grant, header, post, read

from agentshield_lab.platform.store import Store
from agentshield_lab.platform.workflows import StateGraph


def case(product):
    raw = {
        "event_id": "case-event",
        "timestamp": time.time() - 20,
        "category": "read",
        "actor_id": "operator",
        "rows": 500,
        "message": "original",
    }
    source, _ = emit(product, "database", [raw])
    app, _, _ = product
    incident = app.state.store.page("alpha", "incident")[0]
    return incident, source, raw


def replace(product, source, raw, changed=False):
    app, _, _ = product
    with app.state.store.connect(write=True) as db:
        db.execute(
            "DELETE FROM events WHERE tenant=? AND source=? AND id=?",
            ("alpha", source["id"], raw["event_id"]),
        )
    payload = {**raw, "message": "replacement"} if changed else raw
    app.state.control.telemetry.ingest("alpha", source["id"], source["token"], [payload])


@pytest.mark.parametrize("changed", [False, True])
def test_cached_deterministic_investigation_cannot_reappear_after_same_id_reingest(
    product, changed
):
    incident, source, raw = case(product)
    _, client, tokens = product
    first = post(client, f"/incidents/{incident['id']}/investigate", {}, tokens["analyst"])
    assert first.status_code == 200
    old_id = first.json()["id"]
    replace(product, source, raw, changed)
    records = client.get("/api/platform/investigations", headers=header(tokens["analyst"])).json()
    assert old_id not in {r["id"] for r in records}


def test_old_case_cannot_investigate_new_generation(product):
    incident, source, raw = case(product)
    _, client, tokens = product
    replace(product, source, raw)
    response = post(client, f"/incidents/{incident['id']}/investigate", {}, tokens["analyst"])
    assert response.status_code == 403


def test_old_case_cannot_issue_new_delegation(product):
    incident, source, raw = case(product)
    app, client, tokens = product
    replace(product, source, raw)
    before = len(app.state.store.page("alpha", "grant"))
    response = post(
        client,
        "/grants",
        {
            "agent": "case-agent",
            "purpose": "investigation",
            "resources": ["security-events"],
            "incident_id": incident["id"],
        },
        tokens["operator"],
    )
    assert response.status_code == 403
    assert len(app.state.store.page("alpha", "grant")) == before


def test_existing_case_delegation_is_not_rebound_to_reused_ids(product):
    incident, source, raw = case(product)
    _, client, tokens = product
    response = post(
        client,
        "/grants",
        {
            "agent": "case-agent",
            "purpose": "investigation",
            "resources": ["security-events"],
            "incident_id": incident["id"],
        },
        tokens["operator"],
    )
    assert response.status_code == 200
    delegation = response.json()
    replace(product, source, raw)
    result = read(
        product, delegation, "query_events", {"resource": "security-events", "fields": ["event_id"]}
    )
    assert result.status_code == 403


def test_source_replacement_during_analysis_prevents_record_commit(product, monkeypatch):
    incident, source, raw = case(product)
    app, client, tokens = product
    original = StateGraph.compile

    def compile_then_replace(*args, **kwargs):
        graph = original(*args, **kwargs)

        class RacingGraph:
            def invoke(self, *args, **kwargs):
                result = graph.invoke(*args, **kwargs)
                replace(product, source, raw)
                return result

        return RacingGraph()

    monkeypatch.setattr(StateGraph, "compile", compile_then_replace)
    response = post(client, f"/incidents/{incident['id']}/investigate", {}, tokens["analyst"])
    assert response.status_code == 403
    assert app.state.store.page("alpha", "investigation") == []


@pytest.mark.parametrize("stage", ["request", "review", "execute"])
def test_response_evidence_must_still_be_the_approved_generation(product, stage):
    incident, source, raw = case(product)
    app, client, tokens = product
    delegation = grant(product)
    if stage == "request":
        replace(product, source, raw)
        result = post(
            client,
            "/actions",
            {
                "grant_id": delegation["grant"]["id"],
                "action": "revoke_grant",
                "incident_id": incident["id"],
            },
            tokens["operator"],
        )
    else:
        pending = action(product, delegation, incident_id=incident["id"])
        if stage == "execute":
            approve(product, pending)
        replace(product, source, raw)
        result = post(
            client,
            "/actions/" + pending["id"] + ("/review" if stage == "review" else "/execute"),
            {"binding": pending["binding"], "approve": True},
            tokens["reviewer" if stage == "review" else "operator"],
        )
    assert result.status_code == 403
    stored = app.state.store.page("alpha", "grant")[0]
    assert stored["active"]
    assert app.state.store.page("alpha", "receipt") == []


def test_explicit_admin_rebuild_restores_current_cases_without_upgrading_legacy_records(product):
    incident, _, _ = case(product)
    app, client, tokens = product
    old_id = incident["id"]
    with app.state.store.connect(write=True) as db:
        db.execute(
            "DELETE FROM records WHERE tenant='alpha' AND kind='incident' AND id=?", (old_id,)
        )
        legacy = {
            **incident,
            "id": "legacy-case",
            "evidence": [
                {"source": r["source"], "event_id": r["event_id"]} for r in incident["evidence"]
            ],
        }
        Store.put(db, "alpha", "incident", "legacy-case", legacy)
    assert (
        post(client, "/incidents/legacy-case/investigate", {}, tokens["analyst"]).status_code == 403
    )
    assert post(client, "/incidents/rebuild", {}, tokens["analyst"]).status_code == 403
    rebuilt = post(client, "/incidents/rebuild", {}, tokens["operator"])
    assert rebuilt.status_code == 200 and rebuilt.json()["created"] == 1
    snapshot = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()
    cases = {c["id"]: c for c in snapshot["incidents"]}
    assert cases["legacy-case"]["evidence_current"] is False
    assert cases[old_id]["evidence_current"] is True
    assert (
        post(client, f"/incidents/{old_id}/investigate", {}, tokens["analyst"]).status_code == 200
    )
