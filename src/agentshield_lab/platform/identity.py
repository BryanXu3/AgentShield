"""Pinned-issuer RS256 authentication and bounded, versioned Agent delegation."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from .store import Store, file_lock, private_file


@dataclass(frozen=True)
class Identity:
    tenant: str
    subject: str
    roles: tuple[str, ...]
    agent: str = ""
    grant: str = ""
    grant_revision: int = 0

    def require(self, *roles):
        if self.agent or not set(roles).intersection(self.roles):
            raise PermissionError("Role not authorized for this operation")


def authorize_current(db, identity, *roles):
    """Recheck human authority inside the transaction that changes protected state."""
    identity.require(*roles)
    subject = Store.get(db, identity.tenant, "subject", identity.subject)
    if not subject or not subject["active"] or not set(roles).intersection(subject["roles"]):
        raise PermissionError("Current subject role or active state changed")
    return subject


class IdentityService:
    def __init__(self, store: Store, *, issuer="http://127.0.0.1:8770", oidc=None):
        self.store, self.issuer = store, issuer.rstrip("/")
        self.audience = "agentshield-control"
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.key = private_file(
            store.directory / "issuer.key",
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        )
        self.public = serialization.load_pem_private_key(self.key, None).public_key()
        self.oidc = oidc
        self.jwks = jwt.PyJWKClient(oidc["jwks_uri"], timeout=5) if oidc else None
        self._bootstrap()

    def _bootstrap(self):
        with file_lock(self.store.directory / ".identity-init.lock"):
            self._bootstrap_locked()

    def _bootstrap_locked(self):
        path = self.store.directory / "local-accounts.json"
        if path.exists():
            return
        accounts = []
        with self.store.connect(write=True) as db:
            for user, roles in [
                ("operator", ["admin", "analyst", "requester"]),
                ("reviewer", ["approver", "analyst"]),
                ("analyst", ["analyst"]),
            ]:
                password, salt = secrets.token_urlsafe(18), secrets.token_hex(16)
                hashed = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1)
                Store.put(
                    db,
                    "alpha",
                    "subject",
                    user,
                    {
                        "id": user,
                        "active": True,
                        "roles": roles,
                        "password_hash": hashed.hex(),
                        "salt": salt,
                    },
                )
                accounts.append({"tenant": "alpha", "username": user, "password": password})
        private_file(
            path, json.dumps({"mode": "local-development", "accounts": accounts}, indent=2).encode()
        )

    def token(self, identity, *, lifetime=900):
        now = int(time.time())
        return jwt.encode(
            {
                "iss": self.issuer,
                "aud": self.audience,
                "sub": identity.subject,
                "tenant": identity.tenant,
                "iat": now,
                "nbf": now,
                "exp": now + min(lifetime, 900),
                "jti": secrets.token_hex(16),
                "act": identity.agent,
                "grant": identity.grant,
                "grant_revision": identity.grant_revision,
            },
            self.key,
            algorithm="RS256",
        )

    def login(self, username, password):
        with self.store.connect() as db:
            row = Store.get(db, "alpha", "subject", username)
        salt = row.get("salt", "invalid-account-salt") if row else "invalid-account-salt"
        candidate = hashlib.scrypt(str(password).encode(), salt=salt.encode(), n=16384, r=8, p=1)
        if (
            not row
            or not hmac.compare_digest(candidate.hex(), row.get("password_hash", ""))
            or not row["active"]
        ):
            raise PermissionError("Invalid credentials")
        return self.token(Identity("alpha", username, tuple(row["roles"])))

    def authenticate(self, token):
        # Decode the issuer only to select a fixed allowlisted verifier. No token-supplied URLs.
        unverified = jwt.decode(token, options={"verify_signature": False})
        issuer = unverified.get("iss")
        kwargs = {
            "algorithms": ["RS256"],
            "options": {"require": ["exp", "iat", "sub", "iss", "aud"]},
        }
        if issuer == self.issuer:
            claims = jwt.decode(
                token, self.public, audience=self.audience, issuer=self.issuer, **kwargs
            )
            tenant = claims.get("tenant")
        elif self.oidc and issuer == self.oidc["issuer"]:
            key = self.jwks.get_signing_key_from_jwt(token).key
            claims = jwt.decode(token, key, audience=self.oidc["audience"], issuer=issuer, **kwargs)
            tenant = self.oidc["tenant"]
            # External identity must be provisioned by an administrator; token roles are ignored.
        else:
            raise PermissionError("Untrusted identity issuer")
        with self.store.connect() as db:
            subject = Store.get(db, tenant, "subject", claims["sub"])
        if not subject or not subject["active"]:
            raise PermissionError("Identity disabled or not provisioned")
        return Identity(
            tenant,
            claims["sub"],
            tuple(subject["roles"]),
            claims.get("act", "") if issuer == self.issuer else "",
            claims.get("grant", "") if issuer == self.issuer else "",
            claims.get("grant_revision", 0) if issuer == self.issuer else 0,
        )
