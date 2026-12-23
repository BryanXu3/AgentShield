"""Cryptographic identity, authorization races, model egress and lifecycle limits."""

from __future__ import annotations

import concurrent.futures
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from test_platform_control import (  # noqa: F401
    action,
    approve,
    grant,
    incident,
    post,
    read,
)

from agentshield_lab.platform.identity import IdentityService
from agentshield_lab.platform.store import Store


@pytest.fixture
def oidc_identity(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    public.update(kid="test-issuer-key", use="sig", alg="RS256")

    class Keys(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"keys": [public]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Keys)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    issuer = f"http://127.0.0.1:{server.server_port}"
    store = Store(tmp_path)
    service = IdentityService(
        store,
        oidc={
            "issuer": issuer,
            "jwks_uri": issuer + "/keys",
            "audience": "corporate-api",
            "tenant": "alpha",
        },
    )
    with store.connect(write=True) as db:
        Store.put(
            db,
            "alpha",
            "subject",
            "employee",
            {"id": "employee", "active": True, "roles": ["analyst"]},
        )

    def token(**changes):
        claims = {
            "iss": issuer,
            "aud": "corporate-api",
            "sub": "employee",
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
            **changes,
        }
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test-issuer-key"})

    try:
        yield service, store, token
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_oidc_jwks_identity_ignores_self_asserted_roles_tenant_and_agent(oidc_identity):
    service, _, token = oidc_identity
    identity = service.authenticate(token(tenant="beta", roles=["admin"], act="powerful-agent"))
    assert identity.tenant == "alpha" and identity.roles == ("analyst",) and identity.agent == ""


@pytest.mark.parametrize(
    "changes",
    [{"aud": "other-api"}, {"exp": 1}, {"sub": "unknown"}, {"iss": "https://evil.invalid"}],
)
def test_oidc_rejects_wrong_audience_expiry_subject_and_issuer(oidc_identity, changes):
    service, _, token = oidc_identity
    with pytest.raises((jwt.PyJWTError, PermissionError)):
        service.authenticate(token(**changes))


def test_oidc_disabled_account_and_signature_corruption(oidc_identity):
    service, store, token = oidc_identity
    good = token()
    with pytest.raises(jwt.PyJWTError):
        service.authenticate(good[:-10] + "aaaaaaaaaa")
    with store.connect(write=True) as db:
        row = Store.get(db, "alpha", "subject", "employee")
        row["active"] = False
        Store.put(db, "alpha", "subject", "employee", row)
    with pytest.raises(PermissionError):
        service.authenticate(good)


def test_model_proxy_redacts_context_and_prompt(product, monkeypatch):
    _, client, _ = product
    delegation = grant(product)
    obj = read(product, delegation).json()["object"]
    captured = []

    async def ready(_self, _model):
        return {}

    async def chat(_self, **kwargs):
        captured.append(kwargs)
        return {
            "message": {"content": "答复请联系 response-person@private.invalid"},
            "prompt_eval_count": 20,
            "eval_count": 8,
        }

    monkeypatch.setattr("agentshield_lab.platform.model_bridge.ModelService.ready", ready)
    monkeypatch.setattr("agentshield_lab.platform.model_bridge.ModelService.chat", chat)
    response = post(
        client,
        "/model",
        {
            "grant_id": delegation["grant"]["id"],
            "objects": [obj["id"]],
            "prompt": "请联系 prompt-person@private.invalid",
            "model": "qwen3:14b",
        },
        delegation["access_token"],
    )
    assert response.status_code == 200, response.text
    assert "prompt-person" not in json.dumps(captured)
    assert "response-person" not in response.text
    assert response.json()["usage"]["eval_count"] == 8


def test_model_output_withheld_after_revocation_during_generation(product, monkeypatch):
    app, client, _ = product
    delegation = grant(product)
    obj = read(product, delegation).json()["object"]

    async def ready(_self, _model):
        return {}

    async def chat(_self, **_kwargs):
        with app.state.store.connect(write=True) as db:
            current = Store.get(db, "alpha", "grant", delegation["grant"]["id"])
            current["active"] = False
            Store.put(db, "alpha", "grant", current["id"], current)
        return {"message": {"content": "withhold-this-output"}}

    monkeypatch.setattr("agentshield_lab.platform.model_bridge.ModelService.ready", ready)
    monkeypatch.setattr("agentshield_lab.platform.model_bridge.ModelService.chat", chat)
    response = post(
        client,
        "/model",
        {
            "grant_id": delegation["grant"]["id"],
            "objects": [obj["id"]],
            "prompt": "draft",
            "model": "qwen3:14b",
        },
        delegation["access_token"],
    )
    assert response.status_code == 403 and "withhold-this-output" not in response.text
    assert len(app.state.store.page("alpha", "object")) == 1


def test_read_revalidated_before_creating_trusted_data_object(product, monkeypatch):
    app, _, _ = product
    delegation = grant(product)
    original = app.state.control._mainline_customer

    def revoked_read(*args):
        result = original(*args)
        with app.state.store.connect(write=True) as db:
            current = Store.get(db, "alpha", "grant", delegation["grant"]["id"])
            current["active"] = False
            Store.put(db, "alpha", "grant", current["id"], current)
        return result

    monkeypatch.setattr(app.state.control, "_mainline_customer", revoked_read)
    assert read(product, delegation).status_code == 403
    assert app.state.store.page("alpha", "object") == []


def test_revocation_invalidates_more_than_one_thousand_objects(product):
    app, client, tokens = product
    delegation = grant(product)
    with app.state.store.connect(write=True) as db:
        for n in range(1101):
            Store.put(
                db,
                "alpha",
                "object",
                str(n),
                {
                    "id": str(n),
                    "grant": delegation["grant"]["id"],
                    "valid": True,
                    "owner": "operator",
                    "content": {},
                },
            )
    case = incident(product)
    request = action(product, delegation, incident_id=case["id"])
    approve(product, request)
    result = post(
        client,
        f"/actions/{request['id']}/execute",
        {"binding": request["binding"]},
        tokens["operator"],
    )
    assert result.status_code == 200 and len(result.json()["invalidated"]) == 1101
    with app.state.store.connect() as db:
        assert all(not obj["valid"] for obj in Store.all(db, "alpha", "object"))


def test_data_change_after_approval_blocks_local_delivery(product):
    app, client, tokens = product
    delegation = grant(product)
    obj = read(product, delegation).json()["object"]
    request = action(product, delegation, obj=obj)
    approve(product, request)
    with app.state.store.connect(write=True) as db:
        obj["content"] = {"segment": "changed-after-review"}
        Store.put(db, "alpha", "object", obj["id"], obj)
    result = post(
        client,
        f"/actions/{request['id']}/execute",
        {"binding": request["binding"]},
        tokens["operator"],
    )
    assert result.status_code == 403
    assert app.state.store.page("alpha", "delivery") == []


def test_rule_alert_without_mapping_cannot_authorize_account_response(product):
    app, client, tokens = product
    from test_platform_control import emit

    emit(
        product,
        "suricata",
        [
            {
                "event_type": "alert",
                "timestamp": time.time(),
                "src_ip": "10.1.1.1",
                "dest_ip": "2fff:24:8::16",
                "flow_id": 1234,
            }
        ],
    )
    case = app.state.store.page("alpha", "incident")[0]
    delegation = grant(product)
    result = post(
        client,
        "/actions",
        {
            "action": "revoke_grant",
            "grant_id": delegation["grant"]["id"],
            "incident_id": case["id"],
        },
        tokens["operator"],
    )
    assert result.status_code == 403


def test_concurrent_identity_bootstrap_keeps_one_key_and_matching_credentials(tmp_path):
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        services = list(pool.map(lambda _: IdentityService(Store(tmp_path)), range(4)))
    account = json.loads((tmp_path / "local-accounts.json").read_text())["accounts"][0]
    token = services[0].login(account["username"], account["password"])
    assert all(service.authenticate(token).subject == "operator" for service in services)
    assert len({service.key for service in services}) == 1
    assert list(tmp_path.glob("*.pending")) == []


def test_model_budget_is_shared_and_released_after_failure(product):
    app, _, _ = product
    with (
        app.state.control.model_slot(),
        pytest.raises(OverflowError),
        app.state.control.model_slot(),
    ):
        raise AssertionError("Concurrent model request entered")
    with app.state.control.model_slot():
        pass
