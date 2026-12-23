"""Live HTTP/MCP and upstream plugin SDK integration, not mocked tool execution."""

from __future__ import annotations

import asyncio
import json
import re
import socket
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import httpx2
import pytest
import uvicorn

if sys.version_info >= (3, 12):
    from cpex.framework import (
        ConfigLoader,
        GlobalContext,
        PluginConfig,
        PluginContext,
        TenantPluginManager,
        ToolPostInvokePayload,
        ToolPreInvokePayload,
    )
    from cpex.framework.extensions import Extensions, HttpExtension
    from cpex.framework.hooks.http import HttpHeaderPayload

    from agentshield_lab.platform.contextforge import AgentShieldPlugin
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from agentshield_lab.platform.api import create_app
from agentshield_lab.platform.policy import PolicyEngine
from agentshield_lab.platform.store import digest


@contextmanager
def serving(app):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.03)
    assert server.started
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive()


@pytest.fixture
def live(tmp_path):
    app = create_app(tmp_path)
    account = json.loads((tmp_path / "local-accounts.json").read_text())["accounts"][0]
    with serving(app) as url, httpx.Client(base_url=url, trust_env=False) as client:
        token = client.post(
            "/api/platform/login",
            json={"username": account["username"], "password": account["password"]},
        ).json()["access_token"]
        auth = {"Authorization": "Bearer " + token}
        delegation = client.post(
            "/api/platform/grants",
            headers=auth,
            json={"agent": "external-sdk-agent", "purpose": "support", "resources": ["C-0000001"]},
        ).json()
        yield app, client, url, auth, delegation


def arguments(delegation):
    return {
        "grant_id": delegation["grant"]["id"],
        "tool": "query_customer",
        "arguments": {"resource": "C-0000001", "fields": ["segment", "region"]},
    }


def test_standard_mcp_client_uses_real_authenticated_http(live):
    app, client, url, auth, delegation = live
    assert client.post("/mcp/", json={}).status_code == 401

    async def request():
        async with (
            create_mcp_http_client(
                {"Authorization": "Bearer " + delegation["access_token"]}
            ) as http,
            streamable_http_client(url + "/mcp/", http_client=http) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            assert [t.name for t in tools.tools] == ["governed_read"]
            result = await session.call_tool("governed_read", arguments(delegation))
            assert not result.is_error, result
            data = result.structured_content
            assert data["object"]["content"] == {"segment": "plus", "region": "west"}
            assert data["object"]["grant"] == delegation["grant"]["id"]

    asyncio.run(request())
    assert len(app.state.store.page("alpha", "object")) == 1


@pytest.mark.skipif(sys.version_info < (3, 12), reason="CPEX requires Python 3.12")
@pytest.mark.parametrize("legacy", [False, True], ids=["extensions", "legacy"])
def test_contextforge_hooks_preflight_read_then_validate_authoritative_return(live, legacy):
    app, client, url, auth, delegation = live
    path = Path(__file__).resolve().parents[1] / "deploy/contextforge-plugin.yaml"
    config = ConfigLoader.load_config(str(path))
    (entry,) = config.plugins
    assert entry.capabilities == {"write_headers"}
    assert entry.mode == "sequential" and entry.on_error == "fail"
    entry.config["control_url"] = url
    headers = {
        "X-AgentShield-Delegation": delegation["access_token"],
        "aUthORIZATION": "Bearer obsolete",
        "X-Request-ID": "test-cf",
    }
    args = arguments(delegation)
    if legacy:
        with pytest.warns(DeprecationWarning, match=r"ToolPreInvokePayload\.headers"):
            payload = ToolPreInvokePayload(
                name="governed_read", args=args, headers=HttpHeaderPayload(headers)
            )
        extensions = None
    else:
        payload = ToolPreInvokePayload(name="governed_read", args=args)
        extensions = Extensions(http=HttpExtension(headers=headers), custom={"trace": "test-cf"})

    manager = TenantPluginManager(config)
    challenges = set()

    async def read(request_id):
        count = len(app.state.store.page("alpha", "object"))
        context = GlobalContext(request_id=request_id)
        before, contexts = await manager.invoke_hook(
            "tool_pre_invoke", payload, context, extensions=extensions
        )
        assert before.continue_processing
        assert len(app.state.store.page("alpha", "object")) == count
        if legacy:
            assert before.modified_extensions is None
            forwarded = before.modified_payload.headers.root
            assert payload.headers.root == headers
        else:
            assert before.modified_payload is None
            assert before.modified_extensions.custom == extensions.custom
            forwarded = before.modified_extensions.http.headers
            assert extensions.http.headers == headers
        challenge = forwarded["X-AgentShield-Invocation"]
        assert re.fullmatch(r"[0-9a-f]{64}", challenge) and challenge not in challenges
        challenges.add(challenge)
        assert forwarded == {
            "Authorization": "Bearer " + delegation["access_token"],
            "X-AgentShield-Invocation": challenge,
            "X-Request-ID": "test-cf",
        }
        async with (
            httpx2.AsyncClient(headers=forwarded, trust_env=False) as http,
            streamable_http_client(url + "/mcp/", http_client=http) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()
            reply = await session.call_tool("governed_read", args)
            assert not reply.is_error
        assert len(app.state.store.page("alpha", "object")) == count + 1
        result = reply.model_dump(mode="json", by_alias=True, exclude_none=True)
        assert challenge not in json.dumps(result)
        assert "request_digest" not in result["structuredContent"]["object"]
        return (context, contexts), result, digest([challenge, args])

    async def validate(link, result):
        post = ToolPostInvokePayload(name="governed_read", result=result)
        after, contexts = await manager.invoke_hook("tool_post_invoke", post, *link)
        assert all("agentshield" not in c.state for c in contexts.values())
        return after

    async def check():
        await manager.initialize()
        try:
            assert manager.plugin_count == 1
            link, result, request_digest = await read("original")
            after = await validate(link, result)
            assert after.continue_processing
            validated = after.modified_payload.result
            assert validated["object"] == result["structuredContent"]["object"]
            assert validated["policy"] == {
                "engine": "authoritative-return-validation",
                "request_digest": request_digest,
            }
            assert not (await validate(link, result)).continue_processing

            link, result, _ = await read("tampered")
            changed = result["structuredContent"]
            changed["object"]["content"]["region"] = "substituted"
            assert not (await validate(link, changed)).continue_processing

            first, a, _ = await read("first")
            second, b, _ = await read("second")
            obj_a, obj_b = a["structuredContent"]["object"], b["structuredContent"]["object"]
            assert obj_a["id"] != obj_b["id"] and obj_a["content"] == obj_b["content"]
            assert not (await validate(first, b)).continue_processing
            assert not (await validate(second, a)).continue_processing

            audits = client.get("/api/platform/audit", headers=auth).json()
            (verified,) = [row for row in audits if row["action"] == "gateway.return"]
            assert verified["target"] == validated["object"]["id"]
            trace_id = json.loads(verified["detail"])["trace_id"]
            trace = client.get("/api/platform/traces/" + trace_id, headers=auth).json()
            assert trace["audit"] == [verified]
            assert any(s["attributes"]["operation"] == "gateway.return" for s in trace["spans"])
            assert all(secret not in json.dumps([audits, trace]) for secret in challenges)
        finally:
            await manager.shutdown()

    asyncio.run(check())


@pytest.mark.skipif(sys.version_info < (3, 12), reason="CPEX requires Python 3.12")
def test_contextforge_missing_identity_and_wrong_tool_fail_closed(live):
    _, _, url, _, _ = live
    plugin = AgentShieldPlugin(
        PluginConfig(name="AgentShield", kind="test", config={"control_url": url})
    )

    async def check():
        for name in ["governed_read", "arbitrary_tool"]:
            result = await plugin.tool_pre_invoke(
                ToolPreInvokePayload(name=name),
                PluginContext(global_context=GlobalContext(request_id="deny")),
            )
            assert not result.continue_processing

    asyncio.run(check())


def test_opa_unavailable_and_wrong_result_never_fall_back():
    engine = PolicyEngine("http://127.0.0.1:1")
    assert engine.decide({}) == {
        "allow": False,
        "engine": "opa",
        "version": "usage-v1",
        "reason": "policy_unavailable",
    }
