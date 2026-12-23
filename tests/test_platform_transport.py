"""Configured HTTPS origins are authority; untrusted proxy headers are not."""

import json

import pytest
from fastapi.testclient import TestClient

from agentshield_lab.platform.api import create_app
from agentshield_lab.platform.transport import public_origin


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, None),
        ("https://localhost:18443/", "https://localhost:18443"),
        ("https://GW.Example:443", "https://gw.example"),
        ("https://[::1]:18443", "https://[::1]:18443"),
    ],
)
def test_explicit_public_origin_canonicalization(value, expected):
    assert public_origin(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "http://localhost:18443",
        "https://user:secret@gw.example",
        "https://gw.example/path",
        "https://gw.example?scope=admin",
        "https://gw.example#callback",
        "https://gw.example:",
        "https://gw.example:0",
        "https://gw.example:65536",
        "https://*.example",
        "https://bad_host.example",
        "https://gw.example\n",
        "",
        "https://例子.example",
    ],
)
def test_ambiguous_or_non_https_public_origin_rejected(value):
    with pytest.raises(ValueError):
        public_origin(value)


def test_secure_origin_survives_http_proxy_without_trusting_forwarded_identity(tmp_path):
    app = create_app(tmp_path, testing=True, public_origin="https://localhost:18443")
    account = json.loads((tmp_path / "local-accounts.json").read_text())["accounts"][0]
    with TestClient(app) as client:
        headers = {"Origin": "https://localhost:18443"}
        response = client.post("/api/platform/login", json=account, headers=headers)
        assert response.status_code == 200
        token = response.json()["access_token"]
        assert (
            client.get(
                "/api/platform/snapshot",
                headers={
                    **headers,
                    "Authorization": "Bearer " + token,
                },
            ).status_code
            == 200
        )
        spoofed = {
            "X-Forwarded-User": "operator",
            "X-SSL-Client-Verify": "SUCCESS",
            "X-SSL-Client-DN": "CN=operator",
            "Forwarded": "proto=https;host=evil.example",
        }
        assert client.get("/api/platform/snapshot", headers=spoofed).status_code == 401
        bad_origin = {**spoofed, "Origin": "https://evil.example", "X-Forwarded-Proto": "https"}
        assert (
            client.post("/api/platform/login", json=account, headers=bad_origin).status_code == 403
        )
        # An origin cannot be enabled by reflecting a matching Host header either.
        assert (
            client.get(
                "/api/platform/status",
                headers={
                    "Host": "localhost:18444",
                    "Origin": "https://localhost:18444",
                },
            ).status_code
            == 403
        )


def test_oidc_callback_must_follow_configured_origin_before_initialization(tmp_path):
    state = tmp_path / "new-state"
    with pytest.raises(ValueError, match="HTTPS|public origin"):
        create_app(
            state,
            public_origin="https://localhost:18443",
            oidc={
                "redirect_uri": "http://127.0.0.1:8770/",
            },
        )
    assert not state.exists()
