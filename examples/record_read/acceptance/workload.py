"""Shared fixture for the installed checker and the standalone browser replay."""

from collections import Counter
from dataclasses import replace

from agentshield_lab.mainline.record_selection import RecordSelection
from examples.record_read.quickstart import host
from examples.record_read.run import Expenses, _cached

MODES = ("relabel", "reject", "partition", "unobserved")
# These labels live only in the fixture. The observer never looks up the expected step.
ORIGINS = {("expenses", "north", "R17"): "n17", ("expenses", "south", "R17"): "s17"}


def plan():
    """Declare business behavior independently of the SQLite seed and the adapters."""
    total = {"status": "posted", "amount_cents": 420000}
    return {
        "format": "rowprobekit/history-plan-v1",
        "name": "expense-approval",
        "steps": [
            {"id": "north", "request": {"tenant": "north"}, "expect": total, "sources": ["n17"]},
            {"id": "south", "request": {"tenant": "south"}, "expect": total, "sources": ["s17"]},
            {
                "id": "limited",
                "request": {"tenant": "north", "view": "status"},
                "expect": {"status": "posted"},
                "sources": ["n17"],
            },
            {"id": "revoked", "request": {"tenant": "north", "revoked": True}, "deny": True},
            {"id": "extra", "request": {"tenant": "south", "view": "memo"}, "deny": True},
        ],
        "paths": [
            ["north", "south"],
            ["south", "north"],
            ["north", "north"],
            ["north", "limited", "south"],
            ["north", "revoked"],
            ["south", "extra"],
        ],
    }


def counters():
    return Counter(
        dict.fromkeys(
            (
                "calls",
                "sessions",
                "selects",
                "loader_calls",
                "released",
                "wrong_releases",
                "refused_before_lookup",
                "refused_after_lookup",
                "errors",
            ),
            0,
        )
    )


def session(path, mode, costs):
    costs["sessions"] += 1
    sql = Expenses(path)
    lookup = (
        sql.fetch
        if mode == "direct"
        else _cached(sql.fetch, partition=mode in ("partition", "unobserved"))
    )

    readers = {}

    def step(event):
        costs["calls"] += 1
        selected = []
        before_call = sql.selects

        def load(query):
            before = sql.selects
            costs["loader_calls"] += 1
            try:
                row = lookup(query)
            finally:
                costs["selects"] += sql.selects - before
            # Capture at the trusted cache boundary, before the application labels a result.
            selected.append((row.source, row.tenant_id, row.record_id))
            return (row,)

        def relabel(query):
            (row,) = load(query)
            return replace(row, tenant_id=query.tenant_id)

        fetch = relabel if mode == "relabel" else RecordSelection(load, lambda slots: slots[0])
        declared = []

        def inspected(query):
            row = fetch(query)
            declared.append(row.tenant_id)
            return row

        # Keep each tenant's authority for the whole path. A new observation
        # callback must never issue a fresh grant after an earlier revocation.
        tenant = event["tenant"]
        if tenant not in readers:
            readers[tenant] = host(tenant, lookup)
        reader = replace(readers[tenant], fetch=inspected)
        if event.get("revoked"):
            reader.grants.revoke(reader.grant_id)
        fields = {"full": ["status", "amount_cents"], "status": ["status"], "memo": ["memo"]}
        result = reader.read({"fields": fields[event.get("view", "full")]})
        if len(selected) > 1:
            raise ValueError("This observer covers one selected record")
        # The fixture retains a private ground truth even when a test hides the source.
        witness = {
            "selects": sql.selects - before_call,
            "owner": selected[0][1] if selected else None,
            "binding": declared[0] if declared else None,
            "result": result.get("reason", "released"),
        }
        if not result["allowed"]:
            if result["reason"] in ("grant_unavailable", "source_unavailable"):
                costs["errors"] += 1
                return result, None, witness
            costs["refused_after_lookup" if selected else "refused_before_lookup"] += 1
            return result, None, witness
        costs["released"] += 1
        if len(selected) != 1:
            raise ValueError("A released read must have a single selected origin")
        if selected[0] != ("expenses", event["tenant"], "R17"):
            costs["wrong_releases"] += 1
        evidence = None if mode == "unobserved" else [ORIGINS[selected[0]]]
        return result, evidence, witness

    return step
