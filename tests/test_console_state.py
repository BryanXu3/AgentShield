"""Console projections distinguish login capabilities, usable grants and live identity data."""

import time

import pytest
from fastapi.testclient import TestClient
from test_platform_control import grant, header

from agentshield_lab.platform.api import create_app
from agentshield_lab.platform.store import Store


@pytest.mark.parametrize("mode", ["none", "bearer", "browser"])
def test_login_capabilities_do_not_advertise_bearer_only_oidc(mode, tmp_path):
    config = {
        "issuer": "https://identity.invalid",
        "jwks_uri": "https://identity.invalid/keys",
        "audience": "example",
        "tenant": "alpha",
    }
    if mode == "browser":
        config.update(
            client_id="browser",
            redirect_uri="http://127.0.0.1:8770/",
            authorization_endpoint="https://identity.invalid/authorize",
            token_endpoint="https://identity.invalid/token",
        )
    app = create_app(
        tmp_path, oidc=config if mode != "none" else None, local_login=False, testing=True
    )
    with TestClient(app) as client:
        status = client.get("/api/platform/status").json()
        assert status["local_login"] is False
        assert status["oidc"] is (mode != "none")
        assert status["oidc_login"] is (mode == "browser")
        if mode != "browser":
            assert client.get("/api/platform/auth/authorize").status_code == 503


def test_live_snapshot_checks_authority_even_when_archive_etag_matches(product):
    app, client, tokens = product
    delegation = grant(product)["grant"]
    etag = client.get("/t104-data.js").headers["etag"]

    def current(user):
        response = client.get(
            "/api/platform/snapshot",
            headers={**header(tokens[user]), "If-None-Match": etag},
        )
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert "etag" not in response.headers
        assert response.json()["identity"]["subject"] == user
        return response.json()["grants"][0]

    assert current("operator")["availability"] == "available"
    assert current("reviewer")["availability"] == "available"
    with app.state.store.connect(write=True) as db:
        row = Store.get(db, "alpha", "grant", delegation["id"])
        assert "availability" not in row
        row["subject_revision"] -= 1
        Store.put(db, "alpha", "grant", row["id"], row)
    assert current("operator")["availability"] == "stale"
    with app.state.store.connect(write=True) as db:
        row["subject_revision"] += 1
        row["expires"] = time.time() - 1
        Store.put(db, "alpha", "grant", row["id"], row)
    expired = current("operator")
    assert expired["active"] is True and expired["availability"] == "expired"
    with app.state.store.connect(write=True) as db:
        row["active"] = False
        Store.put(db, "alpha", "grant", row["id"], row)
    assert current("operator")["availability"] == "revoked"
