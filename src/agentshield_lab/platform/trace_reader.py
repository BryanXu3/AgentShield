"""Look up one local trace without inferring a link from actor, target or time."""

from __future__ import annotations

import json
import re

from .identity import authorize_current
from .store import Store

_TRACE = re.compile(r"[0-9a-f]{32}")
_PAIR_LIMIT = 100
_AUDIT_COLUMNS = "seq,time,actor,action,target,detail"


def recent_audit(store, identity):
    with store.connect() as db:
        authorize_current(db, identity, "analyst")
        return [
            dict(row)
            for row in db.execute(
                f"SELECT {_AUDIT_COLUMNS} FROM audit WHERE tenant=? ORDER BY seq DESC LIMIT 200",
                (identity.tenant,),
            )
        ]


def recent_spans(store, identity):
    with store.connect() as db:
        authorize_current(db, identity, "analyst")
        return Store.list(db, identity.tenant, "span")


def trace_pair(store, identity, trace_id: str):
    """Read both projections in one SQLite snapshot, including older traces."""
    identity.require("analyst")
    if not _TRACE.fullmatch(trace_id) or trace_id == "0" * 32:
        raise ValueError("Expected a nonzero, lowercase 32-digit trace ID")

    tenant, limit = identity.tenant, _PAIR_LIMIT + 1
    with store.connect() as db:
        authorize_current(db, identity, "analyst")
        audits = [
            dict(row)
            for row in db.execute(
                f"SELECT {_AUDIT_COLUMNS} FROM audit WHERE tenant=? AND "
                "CASE WHEN json_valid(detail) THEN json_extract(detail,'$.trace_id') END=? "
                "ORDER BY seq DESC LIMIT ?",
                (tenant, trace_id, limit),
            )
        ]
        # The exporter persists lowercase, fixed-width trace:span keys. Check
        # the stored identity and tenant as well as the indexed key prefix.
        records = db.execute(
            "SELECT payload,revision FROM records "
            "WHERE tenant=? AND kind='span' AND id>=? AND id<? "
            "AND length(id)=49 AND substr(id,34) NOT GLOB '*[^0-9a-f]*' "
            "AND substr(id,34)!='0000000000000000' "
            "AND CASE WHEN json_valid(payload) THEN "
            "json_extract(payload,'$.id')=id "
            "AND json_extract(payload,'$.attributes.tenant')=tenant "
            "END ORDER BY created DESC,id LIMIT ?",
            (tenant, trace_id + ":", trace_id + ";", limit),
        )
        spans = [{**json.loads(r["payload"]), "revision": r["revision"]} for r in records]

    return {
        "trace_id": trace_id,
        "audit": audits[:_PAIR_LIMIT],
        "spans": spans[:_PAIR_LIMIT],
        "truncated": {"audit": len(audits) > _PAIR_LIMIT, "spans": len(spans) > _PAIR_LIMIT},
    }
