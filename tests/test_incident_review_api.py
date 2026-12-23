"""Exercise the read-only comparison and its admission limit at the HTTP boundary."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

from test_platform_control import grant, header, incident

from agentshield_lab.platform import api
from agentshield_lab.platform.store import Store


def path(case):
    return f"/api/platform/incidents/{case['id']}/egress-review"


def test_comparison_checks_current_human_and_role_on_every_request(product):
    app, client, tokens = product
    case = incident(product)
    url = path(case)
    headers = header(tokens["reviewer"])
    assert client.get(url).status_code == 401
    assert client.post(url, headers=headers, json={}).status_code == 405
    assert client.get(url, headers=header(grant(product)["access_token"])).status_code == 403
    before = client.get("/api/platform/snapshot", headers=headers).json()
    for user in ("reviewer", "operator", "analyst"):
        response = client.get(url, headers=header(tokens[user]))
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        data = response.json()
        assert data["match_status"] == "same" and data["current_case_exists"] is True
        assert (
            data["recorded"]
            == data["current"]
            == {
                "rows": 500,
                "bytes": 30_000,
                "elapsed_seconds": 120,
                "read_to_egress_seconds": 60,
            }
        )
        assert not {"actor", "evidence", "source", "tenant", "payload"}.intersection(data)
    after = client.get("/api/platform/snapshot", headers=headers).json()
    for key in ("incidents", "grants", "objects", "approvals", "detection_policy"):
        assert before[key] == after[key]
    with app.state.store.connect(write=True) as db:
        subject = Store.get(db, "alpha", "subject", "reviewer")
        subject["roles"] = ["approver"]
        Store.put(db, "alpha", "subject", "reviewer", subject)
    for check in (url, path({"id": "unknown"})):
        assert client.get(check, headers=headers).status_code == 403


def test_wrong_incident_and_missing_id_look_alike_and_release_slot(product):
    _, client, tokens = product
    url = path(incident(product))
    headers = header(tokens["analyst"])
    cases = client.get("/api/platform/snapshot", headers=headers).json()["incidents"]
    bulk = next(c for c in cases if c["rule"] == "bulk_data_access")
    for check in (path(bulk), path({"id": "unknown"})):
        response = client.get(check, headers=headers)
        assert response.status_code == 404 and response.headers["Cache-Control"] == "no-store"
        assert response.json() == {"error": "Resource not found"}
    assert client.get(url, headers=headers).status_code == 200


def test_simultaneous_rebuild_of_comparison_returns_retry_after(product, monkeypatch):
    _, client, tokens = product
    url = path(incident(product))
    headers = header(tokens["analyst"])
    original = api.review_egress
    started, resume = Event(), Event()

    def paused(*args):
        started.set()
        assert resume.wait(timeout=10)
        return original(*args)

    monkeypatch.setattr(api, "review_egress", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.get, url, headers=headers)
        try:
            assert started.wait(timeout=8)
            busy = client.get(url, headers=headers)
            assert busy.status_code == 429 and busy.headers["Retry-After"] == "60"
            assert busy.headers["Cache-Control"] == "no-store"
            assert client.get("/api/platform/snapshot", headers=headers).status_code == 200
        finally:
            resume.set()
        assert pending.result(timeout=8).status_code == 200
    assert client.get(url, headers=headers).status_code == 200
