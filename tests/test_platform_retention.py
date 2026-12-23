"""Source deletion must invalidate controlled copies, pending actions and racing reads."""

import time

import pytest
from test_platform_control import action, approve, emit, grant, header, post, read


def build(product):
    _, client, tokens = product
    source, _ = emit(
        product,
        "database",
        [
            {
                "event_id": "old",
                "timestamp": time.time() - 3 * 86400,
                "actor_id": "operator",
                "category": "read",
                "rows": 1,
                "message": "historical synthetic evidence",
            },
            {
                "event_id": "fresh",
                "timestamp": time.time() - 10,
                "actor_id": "reviewer",
                "category": "read",
                "rows": 1,
                "message": "unrelated fresh evidence",
            },
        ],
    )
    product[0].state.retention_source = source
    delegation = grant(product, ["security-events"], "investigation")
    args = {"resource": "security-events", "fields": ["event_id", "summary"], "actor": "operator"}
    parent = read(product, delegation, "query_events", args).json()["object"]
    derived = post(
        client,
        "/derive",
        {
            "grant_id": delegation["grant"]["id"],
            "parents": [parent["id"]],
            "text": "derived historical evidence",
        },
        delegation["access_token"],
    ).json()
    return delegation, parent, derived


def test_retention_blocks_old_derived_export_but_preserves_other_data(product):
    app, client, tokens = product
    delegation, parent, derived = build(product)
    pending = action(product, delegation, obj=derived)
    approve(product, pending)
    fresh = read(
        product,
        delegation,
        "query_events",
        {"resource": "security-events", "fields": ["event_id"], "actor": "reviewer"},
    ).json()["object"]
    expired = post(client, "/retention", {"days": 1}, tokens["operator"])
    assert expired.status_code == 200
    response = post(
        client,
        "/actions/" + pending["id"] + "/execute",
        {"binding": pending["binding"]},
        tokens["operator"],
    )
    assert response.status_code == 403
    assert app.state.store.page("alpha", "delivery") == []
    snapshot = client.get("/api/platform/snapshot", headers=header(tokens["operator"])).json()
    objects = {o["id"]: o for o in snapshot["objects"]}
    assert all(
        not objects[i]["valid"] and "content" not in objects[i]
        for i in [parent["id"], derived["id"]]
    )
    assert objects[fresh["id"]]["valid"] and objects[fresh["id"]]["content"] == [
        {"event_id": "fresh"}
    ]


def test_source_removed_outside_retention_api_still_blocks_use(product):
    app, client, _ = product
    delegation, _, derived = build(product)
    with app.state.store.connect(write=True) as db:
        db.execute("DELETE FROM events WHERE id='old'")
    response = post(
        client,
        "/derive",
        {
            "grant_id": delegation["grant"]["id"],
            "parents": [derived["id"]],
            "text": "must not resurrect expired content",
        },
        delegation["access_token"],
    )
    assert response.status_code == 403


def test_retention_between_query_and_registration_creates_no_copy(product, monkeypatch):
    app, _, _ = product
    delegation, _, _ = build(product)
    original = app.state.control.telemetry.query
    before = len(app.state.store.page("alpha", "object"))

    def racing(*args, **kwargs):
        result = original(*args, **kwargs)
        with app.state.store.connect(write=True) as db:
            db.execute("DELETE FROM events WHERE id='old'")
        return result

    monkeypatch.setattr(app.state.control.telemetry, "query", racing)
    response = read(
        product,
        delegation,
        "query_events",
        {"resource": "security-events", "fields": ["event_id"], "actor": "operator"},
    )
    assert response.status_code == 403
    assert len(app.state.store.page("alpha", "object")) == before


@pytest.mark.parametrize("value", [True, 0, 366, -1, "30"])
def test_retention_requires_bounded_days_and_current_role(product, value):
    _, client, tokens = product
    assert post(client, "/retention", {"days": value}, tokens["operator"]).status_code == 400
    assert post(client, "/retention", {"days": 1}, tokens["analyst"]).status_code == 403


@pytest.mark.parametrize("replacement", [False, True])
def test_delete_and_reuse_event_id_cannot_rebind_an_old_read(product, monkeypatch, replacement):
    app, _, tokens = product
    delegation, _, _ = build(product)
    original = app.state.control.telemetry.query
    owner = app.state.identity.authenticate(tokens["operator"])
    source = app.state.retention_source
    before = len(app.state.store.page("alpha", "object"))

    def racing(*args, **kwargs):
        rows = original(*args, **kwargs)
        with app.state.store.connect() as db:
            sealed = db.execute(
                "SELECT raw FROM events WHERE source=? AND id='old'", (source["id"],)
            ).fetchone()["raw"]
        raw = app.state.store.unseal("alpha", source["id"], "old", sealed)
        app.state.control.expire_events(owner, 1)
        if replacement:
            raw.update(
                timestamp=time.time() - 1, message="replacement content for a reused identifier"
            )
        app.state.control.telemetry.ingest("alpha", source["id"], source["token"], [raw])
        return rows

    monkeypatch.setattr(app.state.control.telemetry, "query", racing)
    response = read(
        product,
        delegation,
        "query_events",
        {"resource": "security-events", "fields": ["event_id", "summary"], "actor": "operator"},
    )
    assert response.status_code == 403
    assert len(app.state.store.page("alpha", "object")) == before


def test_independent_reviewer_cannot_approve_expired_source(product):
    app, client, tokens = product
    delegation, _, derived = build(product)
    pending = action(product, delegation, obj=derived)
    with app.state.store.connect(write=True) as db:
        db.execute("DELETE FROM events WHERE id='old'")
    response = post(
        client,
        "/actions/" + pending["id"] + "/review",
        {"binding": pending["binding"]},
        tokens["reviewer"],
    )
    assert response.status_code == 403
    assert app.state.store.page("alpha", "delivery") == []
