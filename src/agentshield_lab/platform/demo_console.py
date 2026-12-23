"""A self-contained, loopback-only console with disposable sample records."""

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException, Request

from .api import create_app
from .demo_data import seed_demo
from .identity import Identity


@contextmanager
def demo_app():
    # Keep the database, signing key and sample activity out of the user's runtime.
    with TemporaryDirectory(prefix="agentshield-showcase-") as directory:
        app = create_app(Path(directory), local_lab=True, local_login=False)
        seed_demo(app)
        app.state.demo = True

        @app.post("/api/platform/demo/session", include_in_schema=False)
        def session(request: Request, payload: dict):
            origin = str(request.base_url).rstrip("/")
            if (
                not request.client
                or request.client.host != "127.0.0.1"
                or request.url.hostname not in {"localhost", "127.0.0.1"}
                or request.headers.getlist("origin") != [origin]
            ):
                raise HTTPException(403, "Use the local demo page")
            if request.url.query or payload not in (
                {"subject": "operator"},
                {"subject": "reviewer"},
            ):
                raise HTTPException(400, "Unknown demo view")
            service = app.state.identity
            token = service.token(Identity("alpha", payload["subject"], ()))
            service.authenticate(token)  # Verify current membership, including disabled subjects.
            return {"access_token": token, "expires_in": 900}

        yield app
