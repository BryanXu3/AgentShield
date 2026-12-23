"""Isolated product API fixtures; no live services or model calls are required."""

import json

import pytest
from fastapi.testclient import TestClient

from agentshield_lab.platform.api import create_app


@pytest.fixture
def product(tmp_path):
    app = create_app(tmp_path, testing=True)
    credentials = json.loads((tmp_path / "local-accounts.json").read_text())["accounts"]
    with TestClient(app) as client:
        tokens = {}
        for account in credentials:
            response = client.post(
                "/api/platform/login",
                json={"username": account["username"], "password": account["password"]},
            )
            assert response.status_code == 200
            tokens[account["username"]] = response.json()["access_token"]
        yield app, client, tokens
