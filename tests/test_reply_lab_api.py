"""The public exercise accepts only one predefined case and never touches a live tenant."""

import json

import pytest
from fastapi.testclient import TestClient

from agentshield_lab.mainline.reply_experiment import CASE_IDS
from agentshield_lab.platform.api import ROOT, create_app

ORIGIN = "http://127.0.0.1:8770"
PATH = "/api/lab/reply-check/"
HEADERS = {"Origin": ORIGIN, "X-Local-Experiment": "reply-check"}


def test_sandbox_is_opt_in_and_incompatible_with_external_hosts(tmp_path):
    with TestClient(create_app(tmp_path), base_url=ORIGIN, client=("127.0.0.1", 1234)) as client:
        assert client.post(PATH + "west", headers=HEADERS).status_code in (404, 405)
    with pytest.raises(ValueError, match="loopback"):
        create_app(tmp_path, local_lab=True, public_origin="https://enterprise.example")
    with pytest.raises(ValueError, match="loopback"):
        create_app(tmp_path, local_lab=True, internal_hosts=["internal"])


def test_snapshot_is_a_reproducible_projection_not_a_submitted_payload(tmp_path):
    app = create_app(tmp_path, local_lab=True)
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 5678)) as client:
        data = client.get("/verification-data.js")
        assert data.content == (ROOT / "web/verification-data.js").read_bytes()
        assert (
            client.get(
                "/verification-data.js", headers={"If-None-Match": data.headers["etag"]}
            ).status_code
            == 304
        )
        snapshot = json.loads(data.text.split("window.REPLY_VERIFICATION =", 1)[1].strip()[:-1])
        assert [row["id"] for row in snapshot["cases"]] == list(CASE_IDS)
        for row in snapshot["cases"]:
            resp = client.post(PATH + row["id"], headers=HEADERS)
            assert resp.status_code == 200
            assert resp.json() == row
            assert resp.headers["cache-control"] == "no-store"
        assert client.get("/api/platform/snapshot").status_code == 401
        assert client.post(PATH + "west").status_code == 403
        assert client.post(PATH + "west", headers={"Origin": ORIGIN}).status_code == 403
        external = HEADERS | {"Origin": "https://example.org"}
        assert client.post(PATH + "west", headers=external).status_code == 403
        assert client.post(PATH + "unknown", headers=HEADERS).status_code == 400
        assert client.post(PATH + "west?extra=1", headers=HEADERS).status_code == 400
        assert client.post(PATH + "west", headers=HEADERS, json={}).status_code == 400
    with TestClient(
        create_app(tmp_path, local_lab=True), base_url=ORIGIN, client=("192.0.2.1", 5678)
    ) as remote:
        assert remote.post(PATH + "west", headers=HEADERS).status_code == 403
