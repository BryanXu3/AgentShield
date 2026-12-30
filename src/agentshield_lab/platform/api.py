"""Authenticated product API and standard Streamable HTTP MCP endpoint."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
import stat
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .control import ControlPlane
from .identity import IdentityService
from .incident_review import review_egress
from .invocation import challenge_header
from .model_bridge import ModelUnavailable
from .observability import tracer_for
from .otlp import MAX_BYTES, error_response, receive
from .policy_preview import policy_preview
from .store import Store
from .subject_review import StaleSubjectError, apply_subject, inspect_subject, preview_subject
from .trace_reader import recent_audit, recent_spans, trace_pair
from .transport import public_origin as validate_public_origin
from .workflows import Workflows
from .worklist import build_worklist

ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT_ASSETS = {
    "t104-data.js",
    "read-data.js",
    "orders-data.js",
    "delivery-data.js",
    "renewal-data.js",
    "renewal-audit-data.js",
    "witness-data.js",
    "project-data.js",
    "continuity-data.js",
    "joint-data.js",
    "grant-data.js",
    "verification-data.js",
    "recovery-data.js",
    "policy-lab-data.js",
    "return-binding-data.js",
    "arrival-data.js",
    "resolution-data.js",
}
_ENTITY_TAG = r'(?:W/)?"[\x21\x23-\x7e\x80-\xff]*"'


def _matches_etag(values: list[str], etag: str) -> bool:
    condition = ",".join(values).strip(" \t")
    if condition == "*":
        return True
    if not re.fullmatch(rf"(?:{_ENTITY_TAG})?(?:[ \t]*+,[ \t]*+(?:{_ENTITY_TAG})?)*", condition):
        return False
    return any(tag.removeprefix("W/") == etag for tag in re.findall(_ENTITY_TAG, condition))


def create_app(
    directory: Path,
    *,
    opa_url=None,
    oidc=None,
    local_login=True,
    testing=False,
    model_bridge=None,
    internal_hosts=(),
    public_origin=None,
    local_lab=False,
):
    public_origin = validate_public_origin(public_origin)
    if local_lab and (public_origin or internal_hosts):
        raise ValueError("Local exercises require a loopback-only console")
    if public_origin and oidc and "redirect_uri" in oidc:
        redirect = urlsplit(oidc["redirect_uri"])
        if validate_public_origin(f"{redirect.scheme}://{redirect.netloc}") != public_origin:
            raise ValueError("OIDC redirect URI must use the configured public origin")
    public_host = urlsplit(public_origin).hostname if public_origin else None
    store = Store(directory)
    identities = IdentityService(store, oidc=oidc)
    oidc_login = bool(oidc) and all(
        oidc.get(key)
        for key in (
            "authorization_endpoint",
            "token_endpoint",
            "client_id",
            "redirect_uri",
            "issuer",
            "jwks_uri",
            "audience",
            "tenant",
        )
    )
    control = ControlPlane(store, identities, opa_url=opa_url, model_bridge=model_bridge)
    workflows = Workflows(control)
    provider, tracer = tracer_for(store)
    mcp = MCPServer("AgentShield-Enterprise-Gateway")

    @mcp.tool(structured_output=True)
    def governed_read(grant_id: str, tool: str, arguments: dict, ctx: Context) -> dict[str, Any]:
        """Use tenant-bound delegated tools. Tool results remain subject to data-use policy."""
        request = ctx.request_context.request
        if request is None:
            raise PermissionError("Authenticated HTTP transport required")
        identity = bearer(request)
        payload = {"grant_id": grant_id, "tool": tool, "arguments": arguments}
        return operation(
            identity,
            "gateway.call",
            lambda: control.gateway(
                identity, payload, invocation=challenge_header(request.headers)
            ),
        )

    @asynccontextmanager
    async def lifespan(_app):
        async with mcp.session_manager.run():
            yield
        provider.shutdown()

    if any(
        not h or h != h.lower() or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in h)
        for h in internal_hosts
    ):
        raise ValueError("Internal hosts must be explicit DNS service names")
    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=([urlsplit(public_origin).netloc] if public_origin else [])
            + ["127.0.0.1:*", "localhost:*"]
            + [h + ":*" for h in internal_hosts]
            + (["testserver"] if testing else []),
            allowed_origins=[public_origin]
            if public_origin
            else ["http://127.0.0.1:*", "http://localhost:*"],
        ),
    )
    app = FastAPI(title="AgentShield", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.control = control
    app.state.identity = identities
    app.state.workflows = workflows
    app.state.store = store
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", *internal_hosts]
        + ([public_host] if public_host else [])
        + (["testserver"] if testing else []),
    )
    attempts = defaultdict(deque)

    def bearer(request: Request):
        value = request.headers.get("Authorization", "")
        if not value.startswith("Bearer ") or len(value) > 16000:
            raise HTTPException(401, "Bearer identity required")
        try:
            return identities.authenticate(value[7:])
        except (jwt.PyJWTError, PermissionError, ValueError, KeyError):
            raise HTTPException(401, "Identity verification failed") from None

    auth = Depends(bearer)

    @app.middleware("http")
    async def boundary(request, call_next):
        def reject_body():
            if request.url.path.startswith("/api/platform/otlp/"):
                content_type = request.headers.get("content-type", "").split(";")[0].lower()
                if content_type != "application/x-protobuf":
                    content_type = "application/json"
                status, body = error_response(413, "Request exceeds 2 MB", content_type)
                return Response(body, status_code=status, media_type=content_type)
            return JSONResponse({"error": "Request exceeds 2 MB"}, 413)

        origin = request.headers.get("Origin")
        expected_origin = public_origin or str(request.base_url).rstrip("/")
        if origin and origin != expected_origin:
            return JSONResponse({"error": "Cross-origin request rejected"}, 403)
        if request.method in {"POST", "PUT", "PATCH"}:
            length = request.headers.get("Content-Length", "0")
            if not length.isdigit() or int(length) > MAX_BYTES:
                return reject_body()
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BYTES:
                    return reject_body()
                chunks.append(chunk)
            # Starlette's cached request replays _body to downstream routing.
            # Bound the streaming body before joining, including chunked requests.
            request._body = b"".join(chunks)
        if request.url.path.startswith("/mcp"):
            try:
                identity = bearer(request)
                if not identity.agent:
                    return JSONResponse({"error": "Agent delegation required"}, 403)
            except HTTPException:
                return JSONResponse({"error": "MCP authentication required"}, 401)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": (
                    "no-cache"
                    if request.url.path.removeprefix("/") in SNAPSHOT_ASSETS
                    and response.status_code in (200, 206, 304)
                    else "no-store"
                ),
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; "
                "style-src 'self'; "
                "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                "object-src 'none'; base-uri 'none'; form-action 'self'",
            }
        )
        return response

    @app.exception_handler(PermissionError)
    async def forbidden(_request, error):
        return JSONResponse({"error": str(error)}, 403)

    @app.exception_handler(StaleSubjectError)
    async def stale_subject(_request, _error):
        return JSONResponse({"error": "Subject version changed. Read current roles again."}, 409)

    @app.exception_handler(ValueError)
    async def invalid(_request, error):
        return JSONResponse({"error": str(error)[:200]}, 400)

    @app.exception_handler(KeyError)
    async def missing(_request, _error):
        return JSONResponse({"error": "Resource not found"}, 404)

    @app.exception_handler(OverflowError)
    async def backpressure(_request, error):
        return JSONResponse(
            {"error": str(error), "retry_after": 60}, 429, headers={"Retry-After": "60"}
        )

    def operation(identity, name, function):
        with tracer.start_as_current_span(
            name, record_exception=False, set_status_on_exception=False
        ) as span:
            span.set_attribute("tenant", identity.tenant)
            span.set_attribute("operation", name)
            try:
                result = function()
            except Exception:
                span.set_attribute("status", "error")
                raise
            span.set_attribute("status", "ok")
            return result

    @app.exception_handler(ModelUnavailable)
    async def local_model_unavailable(_request, _error):
        return JSONResponse({"error": "Inference is disabled in the offline console"}, 503)

    @app.get("/api/platform/status")
    def status():
        return {
            "status": "ready",
            **({"demo": True} if getattr(app.state, "demo", False) else {}),
            "local_login": local_login,
            "oidc": bool(oidc),
            "oidc_login": oidc_login,
            "policy": "opa" if opa_url else "python-reference",
            "mcp": "/mcp/",
            "public_origin": public_origin,
        }

    @app.post("/api/platform/login")
    def login(payload: dict, request: Request):
        if not local_login:
            raise HTTPException(403, "Local development login disabled")
        key = request.client.host
        now = time.monotonic()
        queue = attempts[key]
        while queue and now - queue[0] > 60:
            queue.popleft()
        if len(queue) >= 10:
            raise HTTPException(429, "Login rate limited")
        queue.append(now)
        token = identities.login(
            str(payload.get("username", ""))[:100], str(payload.get("password", ""))[:200]
        )
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": 900,
            "mode": "local-development-identity",
        }

    @app.get("/api/platform/auth/authorize")
    def authorize():
        if not oidc_login:
            raise HTTPException(503, "OIDC authorization code flow is not configured")
        import base64

        state, nonce, verifier = (
            secrets.token_urlsafe(24),
            secrets.token_urlsafe(24),
            secrets.token_urlsafe(40),
        )
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        with store.connect(write=True) as db:
            encrypted = store.seal(
                "__auth__", "pkce", state, {"verifier": verifier, "nonce": nonce}
            )
            Store.put(
                db,
                "__auth__",
                "pkce",
                state,
                {
                    "id": state,
                    "secret": encrypted.hex(),
                    "expires": time.time() + 300,
                    "used": False,
                },
            )
        url = (
            oidc["authorization_endpoint"]
            + "?"
            + urlencode(
                {
                    "client_id": oidc["client_id"],
                    "response_type": "code",
                    "scope": "openid",
                    "redirect_uri": oidc["redirect_uri"],
                    "state": state,
                    "nonce": nonce,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            )
        )
        return {"url": url, "state": state}

    @app.post("/api/platform/auth/exchange")
    def exchange(payload: dict):
        if not oidc_login:
            raise HTTPException(503, "OIDC not configured")
        state = str(payload.get("state", ""))
        with store.connect(write=True) as db:
            saved = Store.get(db, "__auth__", "pkce", state)
            if not saved or saved["used"] or saved["expires"] <= time.time():
                raise PermissionError("OIDC state invalid, expired or replayed")
            saved["used"] = True
            Store.put(db, "__auth__", "pkce", state, saved)
        secret = store.unseal("__auth__", "pkce", state, bytes.fromhex(saved["secret"]))
        with httpx.Client(timeout=8, trust_env=False) as client:
            reply = client.post(
                oidc["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "client_id": oidc["client_id"],
                    "redirect_uri": oidc["redirect_uri"],
                    "code": str(payload.get("code", "")),
                    "code_verifier": secret["verifier"],
                },
            )
            if reply.status_code != 200:
                raise PermissionError("OIDC code exchange rejected")
            tokens = reply.json()
        try:
            id_token = tokens["id_token"]
            signing_key = identities.jwks.get_signing_key_from_jwt(id_token).key
            claims = jwt.decode(
                id_token,
                signing_key,
                algorithms=["RS256"],
                issuer=oidc["issuer"],
                audience=oidc["client_id"],
                options={"require": ["exp", "sub", "nonce"]},
            )
            identity = identities.authenticate(tokens["access_token"])
            if claims["nonce"] != secret["nonce"] or claims["sub"] != identity.subject:
                raise PermissionError("OIDC nonce or subject mismatch")
        except (jwt.PyJWTError, KeyError):
            raise PermissionError("OIDC token verification rejected") from None
        return {"access_token": tokens["access_token"], "token_type": "Bearer", "mode": "oidc"}

    @app.get("/health/live")
    def live():
        return {"status": "alive"}

    @app.get("/health/ready")
    def ready():
        healthy = False
        try:
            with store.connect() as db:
                db.execute("SELECT 1").fetchone()
            decision = control.policy.decide(
                {
                    "active": False,
                    "purpose": "health",
                    "tool": "health",
                    "fields": [],
                    "recipient": "none",
                    "grant": {
                        "purpose": "health",
                        "actions": [],
                        "resources": [],
                        "fields": [],
                        "recipients": [],
                    },
                    "resource": {"id": "none", "purposes": []},
                }
            )
            healthy = decision.get("reason") != "policy_unavailable"
        except Exception:
            pass  # Public probe never returns DB paths, credentials or dependency exceptions.
        return JSONResponse(
            {"status": "ready" if healthy else "unavailable"}, 200 if healthy else 503
        )

    @app.get("/api/platform/snapshot")
    def snapshot(identity=auth):
        current = control.snapshot(identity)
        current["worklist"] = build_worklist(current, now=time.time())
        return current

    @app.get("/api/platform/subjects")
    def subjects(identity=auth):
        return control.subjects(identity)

    @app.post("/api/platform/subjects/inspect")
    def inspect_person(payload: dict, identity=auth):
        if set(payload) != {"subject"}:
            raise ValueError("Expected only a subject identifier")
        return inspect_subject(control, identity, payload["subject"])

    @app.post("/api/platform/subjects/preview")
    def preview_person(payload: dict, identity=auth):
        return preview_subject(control, identity, payload)

    @app.post("/api/platform/subjects")
    def provision(payload: dict, identity=auth):
        return apply_subject(control, identity, payload)

    @app.post("/api/platform/bindings")
    def bind(payload: dict, identity=auth):
        return control.bind_ip(identity, payload)

    @app.post("/api/platform/sources")
    def register(payload: dict, identity=auth):
        return control.telemetry.register(identity, payload["id"], payload["kind"])

    @app.post("/api/platform/sources/{source_id}/rotate")
    def rotate_source(source_id: str, payload: dict, identity=auth):
        return control.telemetry.rotate(identity, source_id, payload.get("active", True))

    @app.post("/api/platform/policy")
    def policy(payload: dict, identity=auth):
        return control.telemetry.configure(identity, payload)

    preview_slot = BoundedSemaphore(1)

    @app.post("/api/platform/policy/preview")
    def preview(payload: dict, identity=auth):
        identity.require("analyst")
        if not preview_slot.acquire(blocking=False):
            raise OverflowError("Policy preview in progress")
        try:
            return policy_preview(store, identity, payload)
        finally:
            preview_slot.release()

    @app.post("/api/platform/resources/knowledge")
    def knowledge(payload: dict, identity=auth):
        return control.register_knowledge(identity, payload)

    @app.post("/api/platform/resources/{resource_id}/retire")
    def retire(resource_id: str, identity=auth):
        return control.retire_resource(identity, resource_id)

    @app.post("/api/platform/ingest/{tenant}/{source}")
    def ingest(tenant: str, source: str, payload: dict, request: Request):
        return control.telemetry.ingest(
            tenant, source, request.headers.get("X-Collector-Token", ""), payload["events"]
        )

    @app.post("/api/platform/otlp/{tenant}/{source}/v1/logs")
    async def otlp_logs(tenant: str, source: str, request: Request):
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        status, body = await run_in_threadpool(
            receive,
            control.telemetry,
            tenant,
            source,
            request.headers.get("X-Collector-Token", ""),
            await request.body(),
            content_type,
            request.headers.get("content-encoding", "").strip().lower(),
        )
        media_type = (
            content_type
            if content_type in {"application/json", "application/x-protobuf"}
            else "application/json"
        )
        return Response(
            body,
            status_code=status,
            media_type=media_type,
            headers={"Retry-After": "5"} if status in {429, 503} else None,
        )

    @app.get("/api/platform/events")
    def events(actor: str | None = None, limit: int = 100, identity=auth):
        identity.require("analyst")
        return control.telemetry.query(identity.tenant, actor=actor, limit=limit)

    @app.post("/api/platform/grants")
    def issue(payload: dict, identity=auth):
        return operation(identity, "grant.issue", lambda: control.issue(identity, payload))

    @app.post("/api/platform/grants/{grant_id}/narrow")
    def narrow(grant_id: str, payload: dict, identity=auth):
        return control.narrow(identity, grant_id, payload)

    @app.post("/api/platform/grants/{grant_id}/token")
    def delegation(grant_id: str, identity=auth):
        from .identity import Identity

        identity.require("requester", "analyst")
        with store.connect() as db:
            grant = control.active_grant(db, identity, grant_id)
        token = identities.token(
            Identity(
                identity.tenant,
                identity.subject,
                identity.roles,
                grant["agent"],
                grant_id,
                grant["revision"],
            ),
            lifetime=max(1, min(900, int(grant["expires"] - time.time()))),
        )
        return {"access_token": token}

    @app.post("/api/platform/gateway")
    def gateway(payload: dict, request: Request, identity=auth):
        return operation(
            identity,
            "gateway.call",
            lambda: control.gateway(
                identity, payload, invocation=challenge_header(request.headers)
            ),
        )

    @app.post("/api/platform/policy/evaluate")
    def preflight(payload: dict, identity=auth):
        return control.preflight(identity, payload)

    @app.post("/api/platform/data/validate-return")
    def validate_return(payload: dict, identity=auth):
        return operation(
            identity, "gateway.return", lambda: control.validate_return(identity, payload)
        )

    @app.post("/api/platform/model")
    def model_request(payload: dict, identity=auth):
        return operation(identity, "model.egress", lambda: control.model_request(identity, payload))

    @app.post("/api/platform/derive")
    def derive(payload: dict, identity=auth):
        return control.derive(identity, payload["grant_id"], payload["parents"], payload["text"])

    @app.post("/api/platform/actions")
    def request_action(payload: dict, identity=auth):
        return operation(identity, "approval.request", lambda: workflows.request(identity, payload))

    @app.post("/api/platform/actions/{approval_id}/review")
    def review(approval_id: str, payload: dict, identity=auth):
        if not isinstance(payload.get("approve", True), bool):
            raise ValueError("approve must be boolean")
        return operation(
            identity,
            "approval.review",
            lambda: workflows.review(
                identity, approval_id, payload["binding"], payload.get("approve", True)
            ),
        )

    @app.post("/api/platform/actions/{approval_id}/execute")
    def execute(approval_id: str, payload: dict, identity=auth):
        return operation(
            identity,
            "response.execute",
            lambda: control.execute(identity, approval_id, payload["binding"]),
        )

    egress_slot = BoundedSemaphore(1)

    @app.get("/api/platform/incidents/{incident_id}/egress-review")
    def egress_review(incident_id: str, identity=auth):
        identity.require("analyst")
        if not egress_slot.acquire(blocking=False):
            raise OverflowError("Egress review in progress")
        try:
            return review_egress(control, identity, incident_id)
        finally:
            egress_slot.release()

    @app.post("/api/platform/incidents/rebuild")
    def rebuild_cases(identity=auth):
        return operation(identity, "incident.rebuild", lambda: control.telemetry.rebuild(identity))

    @app.post("/api/platform/incidents/{incident_id}/investigate")
    def investigate(incident_id: str, payload: dict, identity=auth):
        return operation(
            identity,
            "incident.investigate",
            lambda: workflows.investigate(identity, incident_id, payload.get("model", "none")),
        )

    @app.get("/api/platform/investigations")
    def investigations(identity=auth):
        identity.require("analyst")
        return workflows.visible_investigations(identity)

    @app.get("/api/platform/audit")
    def audit(identity=auth):
        return recent_audit(store, identity)

    @app.get("/api/platform/spans")
    def spans(identity=auth):
        return recent_spans(store, identity)

    @app.get("/api/platform/traces/{trace_id}")
    def trace_lookup(trace_id: str, identity=auth):
        return trace_pair(store, identity, trace_id)

    @app.post("/api/platform/retention")
    def retention(payload: dict, identity=auth):
        return control.expire_events(identity, payload.get("days"))

    if local_lab:
        from agentshield_lab.mainline.reply_experiment import CASE_IDS, run_case

        slots = BoundedSemaphore(2)

        @app.post("/api/lab/reply-check/{case_id}", include_in_schema=False)
        async def check_reply(case_id: str, request: Request):
            """Recompute a fixed synthetic pair in fresh temporary stores, isolated from tenants."""
            try:
                local = request.client and ipaddress.ip_address(request.client.host).is_loopback
            except ValueError:
                local = False
            origin = str(request.base_url).rstrip("/")
            if (
                not local
                or request.url.hostname not in {"localhost", "127.0.0.1"}
                or request.headers.getlist("origin") != [origin]
                or request.headers.getlist("x-local-experiment") != ["reply-check"]
            ):
                raise HTTPException(403, "Use the loopback exercise page")
            if request.url.query or await request.body() or case_id not in CASE_IDS:
                raise HTTPException(400, "Choose a predefined exercise only")
            if not slots.acquire(blocking=False):
                raise HTTPException(429, "Exercise busy", headers={"Retry-After": "1"})
            try:
                return await run_in_threadpool(run_case, case_id)
            finally:
                slots.release()

    app.mount("/mcp", mcp_app)

    @app.get("/")
    @app.get("/index.html", include_in_schema=False)
    def homepage():
        html = (ROOT / "web/index.html").read_text()
        return HTMLResponse(
            html.replace("<head>", '<head><meta name="agentshield-app" content="control-plane">', 1)
        )

    @app.get("/docs/reproduction.md", include_in_schema=False)
    def reproduction():
        guide = ROOT / "docs" / "reproduction.md"
        if guide.is_symlink() or not guide.is_file() or guide.resolve() != guide:
            raise HTTPException(404)
        return FileResponse(guide, media_type="text/plain")

    @app.get("/{asset:path}")
    def asset(asset: str, request: Request):
        # Fixed allowlist, no source directory or generated secrets are served.
        allowed = {
            "style.css",
            "platform.js",
            "platform.css",
            "platform-tasks.js",
            "platform-tasks.css",
            "platform-overview.js",
            "platform-overview.css",
            "platform-audit.js",
            "platform-audit.css",
            "platform-policy.js",
            "platform-policy.css",
            "platform-sources.js",
            "platform-sources.css",
            "platform-subjects.js",
            "platform-subjects.css",
            "platform-egress.js",
            "platform-egress.css",
            "policy-lab.html",
            "policy-lab.js",
            "policy-lab.css",
            "return-binding.html",
            "return-binding.js",
            "return-binding.css",
            "resolution.html",
            "resolution.js",
            "resolution.css",
            "arrival.html",
            "arrival.js",
            "arrival.css",
            "orders.html",
            "orders.js",
            "orders.css",
            "orders-handoff.js",
            "orders-handoff.css",
            "delivery.html",
            "delivery.css",
            "delivery.js",
            "renewal.html",
            "renewal.css",
            "renewal.js",
            "witness.html",
            "witness.css",
            "witness.js",
            "project.html",
            "project.css",
            "project.js",
            "continuity.html",
            "continuity.css",
            "continuity.js",
            "joint.html",
            "joint.css",
            "joint.js",
            "grant.html",
            "grant.css",
            "grant.js",
            "read.html",
            "read.css",
            "read.js",
            "t104.html",
            "t104.css",
            "t104.js",
            "verification.html",
            "verification.js",
            "verification.css",
            "recovery.js",
            "recovery.css",
            "assets/zhiyu-mark.svg",
            "assets/zhiyu-favicon.svg",
        }
        path = ROOT / "web" / asset
        if asset in SNAPSHOT_ASSETS:
            try:
                metadata = path.stat()
            except OSError as error:
                raise HTTPException(404) from error
            if not stat.S_ISREG(metadata.st_mode):
                raise HTTPException(404)
            # Track same-size replacements even when the modification time is preserved.
            revision = (
                f"{metadata.st_dev}-{metadata.st_ino}-{metadata.st_size}-"
                f"{metadata.st_mtime_ns}-{metadata.st_ctime_ns}"
            )
            etag = f'"{hashlib.sha256(revision.encode()).hexdigest()}"'
            headers = {"ETag": etag}
            if _matches_etag(request.headers.getlist("if-none-match"), etag):
                return Response(status_code=304, headers=headers)
            return FileResponse(path, headers=headers, stat_result=metadata)
        if asset not in allowed:
            raise HTTPException(404)
        return FileResponse(path)

    return app
