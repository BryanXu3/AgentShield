"""Trace lookup is anchored in an exact ID, never inferred from a clock or an actor."""

import json

import pytest
from test_platform_control import grant, header, post, read

from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.store import Store
from agentshield_lab.platform.trace_reader import recent_audit, recent_spans, trace_pair

PREFIX = "/api/platform/"
TRACE = "a32f" * 8


def _span(db, tenant, trace_id, seq=1, **override):
    key = f"{trace_id}:{seq:016x}"
    Store.put(
        db,
        tenant,
        "span",
        key,
        {
            "id": key,
            "attributes": {"tenant": tenant, "status": "ok"},
            "name": "grant.issue",
            **override,
        },
    )


def _get(product, path, role="analyst"):
    _, client, tokens = product
    return client.get(PREFIX + path, headers=header(tokens[role]))


def test_platform_trace_of_actual_grant_and_gateway_are_separate(product):
    delegation = grant(product)
    assert read(product, delegation).json()["allowed"]
    records = _get(product, "audit").json()
    keys = set()
    for action, operation in [("grant.issue", "grant.issue"), ("gateway.allow", "gateway.call")]:
        row = next(a for a in records if a["action"] == action)
        trace_id = json.loads(row["detail"])["trace_id"]
        keys.add(trace_id)
        response = _get(product, "traces/" + trace_id)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        result = response.json()
        assert result["trace_id"] == trace_id
        assert result["audit"] == [row]
        assert result["truncated"] == {"audit": False, "spans": False}
        assert [s["name"] for s in result["spans"]] == [operation]
        assert result["spans"][0]["id"].startswith(trace_id + ":")
        assert "segment" not in response.text and delegation["access_token"] not in response.text
    assert len(keys) == 2


def test_trace_beyond_recent_windows_exact_by_tenant_and_key(product):
    app, _, _ = product
    with app.state.store.connect(write=True) as db:
        for tenant in ("alpha", "beta"):
            Store.audit(db, tenant, "operator", "grant.issue", "g", {"trace_id": TRACE})
            _span(db, tenant, TRACE)
        # Same tenant and text, but never an exact trace reference.
        Store.audit(db, "alpha", "operator", "note", TRACE, {"note": TRACE})
        Store.audit(db, "alpha", "operator", "note", "g", {"trace_id": TRACE + "f"})
        db.execute(
            "INSERT INTO audit(tenant,time,actor,action,target,detail) VALUES(?,?,?,?,?,?)",
            ("alpha", 0, "operator", "note", "g", "invalid"),
        )
        _span(db, "alpha", TRACE, 0)
        _span(db, "alpha", TRACE, 3, id=f"{TRACE}:0000000000000001")
        _span(db, "alpha", TRACE, 4, attributes={"tenant": "beta"})
        _span(db, "alpha", TRACE + "f")
        for i in range(201):
            current = f"{i + 1:032x}"
            Store.audit(db, "alpha", "operator", "other", "g", {"trace_id": current})
            _span(db, "alpha", current)
    assert len(_get(product, "audit").json()) == 200
    assert len(_get(product, "spans").json()) == 100
    result = _get(product, "traces/" + TRACE).json()
    assert [a["action"] for a in result["audit"]] == ["grant.issue"]
    assert [s["id"] for s in result["spans"]] == [TRACE + ":0000000000000001"]
    assert result["spans"][0]["attributes"]["tenant"] == "alpha"


def test_pair_bounds_are_independent_and_missing_counterparts_remain_empty(product):
    app, _, _ = product
    other = "1" * 32
    with app.state.store.connect(write=True) as db:
        for i in range(1, 102):
            Store.audit(db, "alpha", "operator", "note", str(i), {"trace_id": TRACE})
            _span(db, "alpha", other, i)
    audit_only = _get(product, "traces/" + TRACE).json()
    span_only = _get(product, "traces/" + other).json()
    assert audit_only["truncated"] == {"audit": True, "spans": False}
    assert span_only["truncated"] == {"audit": False, "spans": True}
    assert not audit_only["spans"] and not span_only["audit"]
    assert len(audit_only["audit"]) == len(span_only["spans"]) == 100
    assert [a["target"] for a in audit_only["audit"]] == [str(i) for i in range(101, 1, -1)]
    missing = _get(product, "traces/" + "3" * 32).json()
    assert missing["audit"] == missing["spans"] == []
    assert not any(missing["truncated"].values())


def test_trace_id_validation_and_current_role_checks(product):
    app, client, tokens = product
    for bad in ("0" * 32, "x" * 32, TRACE.upper(), TRACE + "0", TRACE[:-1], TRACE + "%0A"):
        assert _get(product, "traces/" + bad).status_code == 400
    stale = Identity("alpha", "reviewer", ("analyst",))
    agent = grant(product)["access_token"]
    assert (
        post(
            client,
            "/subjects",
            {"subject": "reviewer", "roles": ["requester"], "active": True},
            tokens["operator"],
        ).status_code
        == 200
    )
    for endpoint in ("audit", "spans", "traces/" + TRACE):
        assert client.get(PREFIX + endpoint).status_code == 401
        assert client.get(PREFIX + endpoint, headers=header(agent)).status_code == 403
        assert _get(product, endpoint, role="reviewer").status_code == 403
    for method, args in [(recent_audit, ()), (recent_spans, ()), (trace_pair, (TRACE,))]:
        with pytest.raises(PermissionError):
            method(app.state.store, stale, *args)
