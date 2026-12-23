"""Only an isolated loopback demo may start a session without credentials."""

import pytest
from fastapi.testclient import TestClient

from agentshield_lab.platform.api import create_app
from agentshield_lab.platform.demo_console import demo_app

ORIGIN = "http://127.0.0.1:8770"
LOCAL = ("127.0.0.1", 12345)
HEADERS = {"Origin": ORIGIN}
SESSION = "/api/platform/demo/session"
SNAPSHOT = "/api/platform/snapshot"
STATUS = "/api/platform/status"


def session(client, subject):
    response = client.post(SESSION, headers=HEADERS, json={"subject": subject})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return {"Authorization": "Bearer " + response.json()["access_token"]}


@pytest.mark.parametrize("local_lab", [False, True])
def test_regular_console_never_issues_demo_sessions(tmp_path, local_lab):
    app = create_app(tmp_path, local_lab=local_lab)
    with TestClient(app, base_url=ORIGIN, client=LOCAL) as client:
        assert not client.get(STATUS).json().get("demo")
        response = client.post(SESSION, headers=HEADERS, json={"subject": "operator"})
        assert response.status_code in (404, 405)
        assert client.get(SNAPSHOT).status_code == 401


def test_demo_shows_seeded_cases_and_enforces_separate_roles():
    with demo_app() as app, TestClient(app, base_url=ORIGIN, client=LOCAL) as client:
        status = client.get(STATUS).json()
        assert status["demo"] is True
        assert status["local_login"] is False
        assert status["oidc"] is False
        assert client.post("/api/platform/login", json={}).status_code == 403
        assert client.get(SNAPSHOT).status_code == 401

        operator = session(client, "operator")
        reviewer = session(client, "reviewer")
        for subject, auth in [("operator", operator), ("reviewer", reviewer)]:
            response = client.get(SNAPSHOT, headers=auth)
            assert response.status_code == 200
            snapshot = response.json()
            assert snapshot["identity"]["subject"] == subject
            assert snapshot["incidents"]
            assert ("approver" in snapshot["identity"]["roles"]) == (subject == "reviewer")

        assert client.get("/api/platform/subjects", headers=operator).status_code == 200
        assert client.get("/api/platform/subjects", headers=reviewer).status_code == 403


def test_demo_requires_local_same_origin_and_fixed_subjects():
    payload = {"subject": "operator"}
    with demo_app() as app, TestClient(app, base_url=ORIGIN, client=LOCAL) as client:
        assert client.post(SESSION, json=payload).status_code == 403
        external = {"Origin": "https://example.org"}
        assert client.post(SESSION, headers=external, json=payload).status_code == 403
        for body in [{"subject": "analyst"}, payload | {"roles": ["approver"]}, {}]:
            assert client.post(SESSION, headers=HEADERS, json=body).status_code in (400, 422)
        assert client.post(SESSION + "?extra=1", headers=HEADERS, json=payload).status_code == 400

    with demo_app() as app, TestClient(app, base_url=ORIGIN, client=("192.0.2.1", 12345)) as remote:
        assert remote.post(SESSION, headers=HEADERS, json=payload).status_code == 403


def test_demo_sessions_expire_with_the_temporary_store():
    with demo_app() as app, TestClient(app, base_url=ORIGIN, client=LOCAL) as client:
        old = session(client, "operator")
        directory = app.state.store.directory
        assert client.get(SNAPSHOT, headers=old).status_code == 200
    assert not directory.exists()

    with demo_app() as app, TestClient(app, base_url=ORIGIN, client=LOCAL) as client:
        assert app.state.store.directory != directory
        assert client.get(SNAPSHOT, headers=old).status_code == 401
