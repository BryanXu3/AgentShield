"""CPEX boundary for the authenticated governed_read tool."""

import ipaddress
import json
import re
import secrets
from dataclasses import dataclass

import httpx
from cpex.framework import (
    HttpHeaderPayload,
    Plugin,
    PluginConfig,
    PluginContext,
    PluginViolation,
    ToolPostInvokePayload,
    ToolPostInvokeResult,
    ToolPreInvokePayload,
    ToolPreInvokeResult,
)
from cpex.framework.extensions import Capability, Extensions, HttpExtension
from pydantic import SecretStr

from .store import canonical, digest
from .transport import public_origin

_DELEGATION = "x-agentshield-delegation"
_INVOCATION = "X-AgentShield-Invocation"
_STRIP = {
    "authorization",
    "proxy-authorization",
    "cookie",
    "x-api-key",
    "host",
    "connection",
    "content-length",
    "transfer-encoding",
    "forwarded",
    "x-real-ip",
}


def _control_origin(value: str) -> str:
    # Check the raw authority before any URL parser strips or normalizes characters.
    invalid = "Expected an HTTPS control origin or an explicit loopback HTTP port"
    if not isinstance(value, str):
        raise ValueError(invalid)
    match = re.fullmatch(
        r"(https?)://(\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]+)(?::([1-9][0-9]{0,4}))?/?", value
    )
    if not match:
        raise ValueError(invalid)
    scheme, host, port = match.groups()
    if scheme == "http":
        if host not in {"127.0.0.1", "localhost"} or not port or int(port) > 65535:
            raise ValueError(invalid)
        return value.removesuffix("/")
    if re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", host.lower().split(".")[-1]):
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            raise ValueError(invalid) from None
    return public_origin(value)


def _headers(payload: ToolPreInvokePayload, extensions: Extensions | None):
    legacy = getattr(payload, "headers", None)
    if extensions is None:
        headers = legacy.root if legacy else {}
    elif legacy or extensions.http is None:
        # A filtered HTTP extension must never fall back to a second credential source.
        raise ValueError
    else:
        headers = extensions.http.headers
    forwarded = {}
    token = None
    for key, value in headers.items():
        if not re.fullmatch(r"[!#$%&'*+.^_|`~0-9A-Za-z-]+", key) or not value.isprintable():
            raise ValueError
        name = key.lower()
        normalized = name.replace("_", "-")
        if normalized == _INVOCATION.lower() or (normalized == _DELEGATION and name != _DELEGATION):
            raise ValueError
        if name == _DELEGATION:
            if token is not None or not re.fullmatch(r"[a-zA-Z0-9._~+/-]+=*", value):
                raise ValueError
            token = value
        elif name not in _STRIP and not name.startswith("x-forwarded-"):
            forwarded[key] = value
    if token is None:
        raise ValueError
    forwarded["Authorization"] = "Bearer " + token
    return token, forwarded


@dataclass(frozen=True)
class _Preflight:
    token: SecretStr
    invocation: SecretStr
    request_digest: str
    request_id: str
    grant_id: str
    resource: str
    fields: frozenset[str]

    @classmethod
    def bind(cls, token, request_id, args):
        grant, tool, arguments = args["grant_id"], args["tool"], args["arguments"]
        resource, fields = arguments["resource"], arguments["fields"]
        if (
            set(args) != {"grant_id", "tool", "arguments"}
            or not isinstance(fields, list)
            or not fields
            or not all(isinstance(s, str) and s for s in (grant, tool, resource, *fields))
        ):
            raise ValueError
        challenge = secrets.token_hex(32)
        return cls(
            token=SecretStr(token),
            invocation=SecretStr(challenge),
            request_digest=digest([challenge, args]),
            request_id=request_id,
            grant_id=grant,
            resource=resource,
            fields=frozenset(fields),
        )

    def check(self, result):
        if (
            not isinstance(result, dict)
            or result.get("allowed") is not True
            or set(result) - {"allowed", "object", "policy"}
            or not isinstance(result.get("policy", {}), dict)
        ):
            raise ValueError
        obj = result["object"]
        content = obj["content"]
        rows = content if isinstance(content, list) else [content]
        if (
            not isinstance(obj["id"], str)
            or not obj["id"]
            or obj["grant"] != self.grant_id
            or obj["resource"] != self.resource
            or obj["valid"] is not True
            or any(not isinstance(row, dict) or row.keys() != self.fields for row in rows)
        ):
            raise ValueError
        return obj


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _tool_result(result):
    if not isinstance(result, dict):
        raise ValueError
    if "content" not in result and "structuredContent" not in result:
        return result
    if (
        set(result) - {"structuredContent", "content", "isError", "resultType", "_meta"}
        or result.get("isError", False) is not False
        or result.get("resultType", "complete") != "complete"
    ):
        raise ValueError
    structured = result.get("structuredContent")
    blocks = result.get("content", [])
    if blocks == [] and isinstance(structured, dict):
        return structured
    if not isinstance(blocks, list) or len(blocks) != 1 or not isinstance(blocks[0], dict):
        raise ValueError
    block = blocks[0]
    if (
        set(block) - {"type", "text", "annotations", "_meta"}
        or block.get("type") != "text"
        or not isinstance(block.get("text"), str)
    ):
        raise ValueError
    text = json.loads(block["text"], object_pairs_hook=_unique_keys)
    if structured is not None and canonical(structured) != canonical(text):
        raise ValueError
    return text


class AgentShieldPlugin(Plugin):
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self.url = _control_origin(
            (config.config or {}).get("control_url", "http://127.0.0.1:8770")
        )

    @staticmethod
    def violation(code):
        return PluginViolation(
            reason="AgentShield boundary denied operation",
            code=code,
            description="Verify delegation, current authority and tool result binding",
        )

    async def _post(self, path, token, data):
        async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False) as client:
            response = await client.post(
                self.url + path, headers={"Authorization": "Bearer " + token}, json=data
            )
            response.raise_for_status()
            return response.json(object_pairs_hook=_unique_keys)

    async def tool_pre_invoke(
        self,
        payload: ToolPreInvokePayload,
        context: PluginContext,
        extensions: Extensions | None = None,
    ) -> ToolPreInvokeResult:
        # A later pre/post hook on this context also invalidates an in-flight decision.
        pending = {}
        context.state["agentshield"] = pending
        code = "missing_delegation"
        try:
            if payload.name != "governed_read" or (
                extensions is not None and Capability.WRITE_HEADERS not in self.config.capabilities
            ):
                raise ValueError
            token, forwarded = _headers(payload, extensions)
            code = "policy_preflight_failed"
            state = _Preflight.bind(token, context.global_context.request_id, payload.args)
            decision = await self._post("/api/platform/policy/evaluate", token, payload.args)
            if decision.get("allow") is not True or context.state.get("agentshield") is not pending:
                raise ValueError
            forwarded[_INVOCATION] = state.invocation.get_secret_value()
            if extensions is None:
                result = ToolPreInvokeResult(
                    modified_payload=payload.model_copy(
                        update={"headers": HttpHeaderPayload(forwarded)}
                    )
                )
            else:
                result = ToolPreInvokeResult(
                    modified_extensions=extensions.model_copy(
                        update={"http": HttpExtension(headers=forwarded)}
                    )
                )
            context.state["agentshield"] = state
            return result
        except Exception:
            # CPEX can log hook exceptions, including HTTP details. Return a fixed denial.
            return ToolPreInvokeResult(continue_processing=False, violation=self.violation(code))
        finally:
            if context.state.get("agentshield") is pending:
                context.state.pop("agentshield")

    async def tool_post_invoke(
        self, payload: ToolPostInvokePayload, context: PluginContext
    ) -> ToolPostInvokeResult:
        state = context.state.pop("agentshield", None)
        if (
            not isinstance(state, _Preflight)
            or state.request_id != context.global_context.request_id
        ):
            return ToolPostInvokeResult(
                continue_processing=False, violation=self.violation("missing_preflight")
            )
        try:
            if payload.name != "governed_read":
                raise ValueError
            result = _tool_result(payload.result)
            candidate = canonical(state.check(result))
            validated = await self._post(
                "/api/platform/data/validate-return",
                state.token.get_secret_value(),
                {
                    "grant_id": state.grant_id,
                    "result": result,
                    "invocation": state.invocation.get_secret_value(),
                    "request_digest": state.request_digest,
                },
            )
            if canonical(state.check(validated)) != candidate or validated["policy"] != {
                "engine": "authoritative-return-validation",
                "request_digest": state.request_digest,
            }:
                raise ValueError
            return ToolPostInvokeResult(
                modified_payload=payload.model_copy(update={"result": validated})
            )
        except Exception:
            return ToolPostInvokeResult(
                continue_processing=False, violation=self.violation("return_binding_failed")
            )

    async def shutdown(self):
        return None
