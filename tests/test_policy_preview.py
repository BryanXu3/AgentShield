"""Dry-run decisions use the live engine, never the accumulated incident count."""

import time

import pytest
from test_platform_control import emit, grant, header, post

from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.policy_preview import policy_preview

BASE = {"bulk_rows": 100, "egress_bytes": 10000, "window_seconds": 900, "revision": 0}
PREVIEW = "/policy/preview"


def _preview(product, patch=None, user="analyst"):
    _, client, users = product
    return post(client, PREVIEW, {**BASE, **(patch or {})}, users[user])


def _snapshot(product, user="analyst"):
    return product[1].get("/api/platform/snapshot", headers=header(product[2][user])).json()


def _dataset(product, simultaneous=False):
    now = time.time() - 5

    def event(i, kind, age, **payload):
        return {
            "event_id": f"demo-event-{i}",
            "actor_id": "operator",
            "timestamp": now if simultaneous else now - age,
            "category": kind,
            "message": "local_private_log",
            "resource": "private_resource",
            **payload,
        }

    source, stats = emit(
        product,
        "application",
        [
            event(1, "login", 180, anomalous=True),
            event(2, "read", 130, rows=400),
            event(3, "export", 120, rows=110),
            event(4, "login", 110, anomalous=True),
            event(5, "egress", 0, bytes=25000, dest_ip="2fff:24:8::16"),
            event(6, "network_alert", 10),
        ],
    )
    assert stats["accepted"] == 6
    return source


def _records(product):
    with product[0].state.store.connect() as db:
        return {
            name: [tuple(r) for r in db.execute(f"SELECT * FROM {name} ORDER BY rowid")]
            for name in ("events", "records", "audit", "read_invocations")
        }


def test_no_policy_writes_or_log_disclosure_and_same_trigger_can_rebind(product):
    source = _dataset(product)
    original = _records(product)
    response = _preview(product, {"bulk_rows": 200})
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result["events"] == 6
    assert result["totals"] == {
        "before": 4,
        "after": 3,
        "added": 0,
        "removed": 1,
        "relinked": 1,
        "unchanged": 2,
    }
    rules = {r["rule"]: r for r in result["rules"]}
    chain = rules["login_bulk_external_egress"]
    assert chain["before"] == chain["after"] == chain["relinked"] == 1
    old, new = (chain["examples"]["relinked"][k] for k in ("before", "after"))
    assert old == {"bytes": 25000, "rows": 110, "elapsed_seconds": 180, "timestamp_tie": False}
    assert new == {**old, "rows": 400}
    assert rules["network_sensor_alert"]["unchanged"] == 1
    for value in (
        "operator",
        "local_private_log",
        "private_resource",
        "demo-event-",
        source["id"],
        source["token"],
    ):
        assert value not in response.text
    assert _records(product) == original


def test_current_and_proposed_recomputed_independently_of_historical_incidents(product):
    _, client, users = product
    _dataset(product)
    saved = _snapshot(product)["incidents"]
    assert len(saved) == 4
    variant = {**BASE, "window_seconds": 179, "bulk_rows": 400}
    trial = _preview(product, variant).json()
    assert trial["totals"]["removed"] == 2 and trial["totals"]["after"] == 2
    assert post(client, "/policy", variant, users["operator"]).json()["revision"] == 1
    assert _preview(product).status_code == 400
    assert _snapshot(product)["incidents"] == saved
    reverse = _preview(product, {"revision": 1}).json()
    assert reverse["totals"] == {
        "before": 2,
        "after": 4,
        "added": 2,
        "removed": 0,
        "relinked": 0,
        "unchanged": 2,
    }
    assert post(client, "/incidents/rebuild", {}, users["operator"]).json()["created"] == 1
    assert len(_snapshot(product)["incidents"]) == 5
    assert _preview(product, {"revision": 1}).json()["totals"] == reverse["totals"]


def test_only_same_tenant_and_whole_snapshot_or_refuse(product, monkeypatch):
    app, _, _ = product
    assert _preview(product).json()["events"] == 0
    _dataset(product)
    with app.state.store.connect(write=True) as db:
        db.execute(
            "INSERT INTO events SELECT 'beta',source,id,time,actor,session,category,"
            "payload,hash,raw,received FROM events WHERE tenant='alpha'"
        )
    assert _preview(product).json()["events"] == 6
    monkeypatch.setattr("agentshield_lab.platform.policy_preview.MAX_EVENTS", 5)
    assert _preview(product).status_code == 400


def test_equal_time_is_reported_not_inferred_and_lost_sources_drop_timing(product):
    app, _, _ = product
    source = _dataset(product, simultaneous=True)
    result = _preview(product, {"egress_bytes": 25001}).json()
    chain = next(r for r in result["rules"] if r["rule"] == "login_bulk_external_egress")
    example = chain["examples"]["removed"]["before"]
    assert example["timestamp_tie"] and example["elapsed_seconds"] == 0
    prior = next(i for i in _snapshot(product)["incidents"] if i["rule"] == chain["rule"])
    assert len(prior["timing"]) == 3
    assert prior["timing"][1]["rows"] == 110 and prior["timing"][2]["bytes"] == 25000
    assert all(
        not item.keys() - {"time", "rows", "bytes", "attribution"} for item in prior["timing"]
    )
    with app.state.store.connect(write=True) as db:
        db.execute(
            "DELETE FROM events WHERE tenant='alpha' AND source=? AND id=?",
            (source["id"], "demo-event-5"),
        )
    case = next(i for i in _snapshot(product)["incidents"] if i["id"] == prior["id"])
    assert case["evidence_current"] is False and "timing" not in case


def test_role_split_and_stale_viewer(product):
    app, client, users = product
    _dataset(product)
    assert _preview(product, user="reviewer").status_code == 200
    assert post(client, "/policy", BASE, users["analyst"]).status_code == 403
    agent = grant(product)["access_token"]
    assert post(client, PREVIEW, BASE, agent).status_code == 403
    assert client.post("/api/platform" + PREVIEW, json=BASE).status_code == 401
    assert (
        post(
            client, "/subjects", {"subject": "reviewer", "roles": ["approver"]}, users["operator"]
        ).status_code
        == 200
    )
    assert _preview(product, user="reviewer").status_code == 403
    assert all("timing" not in r for r in _snapshot(product, "reviewer")["incidents"])
    with pytest.raises(PermissionError):
        policy_preview(app.state.store, Identity("alpha", "reviewer", ("analyst",)), BASE)


def test_bad_values_and_supplied_fields_cannot_replace_stored_events(product):
    original = _records(product)
    for patch in (
        {"revision": False},
        {"bulk_rows": 3},
        {"window_seconds": False},
        {"events": []},
        {"egress_bytes": 10**9 + 1},
        {"revision": 2},
    ):
        assert _preview(product, patch).status_code == 400
    assert _records(product) == original


def test_capacity_recovers_after_failure(product, monkeypatch):
    from agentshield_lab.platform import api

    def fail(*args):
        raise ValueError("trial failed")

    with monkeypatch.context() as patch:
        patch.setattr(api, "policy_preview", fail)
        assert _preview(product).status_code == 400
    assert _preview(product).status_code == 200
