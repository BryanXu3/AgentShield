"""One challenge binds one delegated read to one authoritative return."""

from __future__ import annotations

import hmac
import re
from dataclasses import dataclass

from .store import Store, digest

_HEADER = "x-agentshield-invocation"
_HEX = re.compile(r"[0-9a-f]{64}")


def _valid(value):
    return isinstance(value, str) and _HEX.fullmatch(value) and value != "0" * 64


def challenge_header(headers):
    matches = [(k.lower(), v) for k, v in headers.items() if k.lower().replace("_", "-") == _HEADER]
    if not matches:
        return None
    if len(matches) != 1 or matches[0][0] != _HEADER or not _valid(matches[0][1]):
        raise PermissionError("Invalid invocation binding")
    return matches[0][1]


@dataclass(frozen=True, slots=True)
class ReadBinding:
    challenge_hash: str
    request_digest: str

    @classmethod
    def prepare(cls, challenge, payload):
        if not _valid(challenge):
            raise PermissionError("Invalid invocation binding")
        return cls(digest(["read-challenge/1", challenge]), digest([challenge, payload]))

    def reserve(self, db, tenant, grant):
        # A failed read never frees its reservation for a different request.
        row = db.execute(
            "INSERT INTO read_invocations(tenant,challenge,request,grant_id) VALUES(?,?,?,?) "
            "ON CONFLICT(tenant,challenge) DO NOTHING",
            (tenant, self.challenge_hash, self.request_digest, grant),
        )
        if row.rowcount != 1:
            raise PermissionError("Invocation already reserved")

    def attach(self, db, tenant, obj):
        row = db.execute(
            "UPDATE read_invocations SET object_id=? "
            "WHERE tenant=? AND challenge=? AND request=? AND grant_id=? AND object_id IS NULL",
            (obj["id"], tenant, self.challenge_hash, self.request_digest, obj["grant"]),
        )
        if row.rowcount != 1:
            raise PermissionError("Invocation registration failed")


def consume_return(db, identity, payload, stored):
    """Consume alongside an exact object check and current grant check in one transaction."""
    proof = db.execute(
        "SELECT challenge,request,consumed FROM read_invocations "
        "WHERE tenant=? AND grant_id=? AND object_id=?",
        (identity.tenant, stored["grant"], stored["id"]),
    ).fetchone()
    if proof is None and not {"invocation", "request_digest"}.intersection(payload):
        # A direct legacy read has object integrity only, without per-request proof.
        return {}
    denial = "Return is not bound to this invocation"
    if (
        proof is None
        or proof["consumed"]
        or not identity.agent
        or not _valid(payload.get("invocation"))
        or not _valid(payload.get("request_digest"))
        or not hmac.compare_digest(
            proof["challenge"], digest(["read-challenge/1", payload["invocation"]])
        )
        or not hmac.compare_digest(proof["request"], payload["request_digest"])
    ):
        raise PermissionError(denial)
    claim = db.execute(
        "UPDATE read_invocations SET consumed=1 WHERE tenant=? AND challenge=? AND consumed=0",
        (identity.tenant, proof["challenge"]),
    )
    if claim.rowcount != 1:
        raise PermissionError(denial)
    Store.audit(
        db,
        identity.tenant,
        identity.subject,
        "gateway.return",
        stored["id"],
        {"grant": stored["grant"], "verified": True},
    )
    return {"request_digest": proof["request"]}
