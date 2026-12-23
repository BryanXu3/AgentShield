"""Compare two threshold settings on the same retained events, without opening cases."""

from __future__ import annotations

import time

from .correlation import THRESHOLD_LIMITS, iter_matches, validate_thresholds
from .identity import authorize_current
from .telemetry import MAX_EVENTS, Telemetry

_RULES = ("bulk_data_access", "login_bulk_external_egress", "network_sensor_alert")
_COUNTS = ("before", "after", "added", "removed", "relinked", "unchanged")


def _hits(events, settings):
    # Both passes use exactly the same immutable set of normalized events.
    # Each event has a unique (source,id) in this tenant, even across collectors.
    result = {name: {} for name in _RULES}
    for rule, chain, _ in iter_matches(events, settings):
        key = chain[-1]["source"], chain[-1]["event_id"]
        result[rule][key] = chain
    return result


def _example(chain):
    if not chain:
        return None
    if len(chain) == 1:
        return {"rows": chain[0]["rows"]}
    login, read, outbound = chain
    return {
        "rows": read["rows"],
        "bytes": outbound["bytes"],
        "elapsed_seconds": outbound["time"] - login["time"],
        "timestamp_tie": login["time"] == read["time"] or read["time"] == outbound["time"],
    }


def compare_thresholds(events, current, proposed):
    before = _hits(events, current)
    after = _hits(events, proposed)
    rules = []
    for name in _RULES:
        left, right = before[name], after[name]
        counts = dict.fromkeys(_COUNTS, 0)
        counts.update(before=len(left), after=len(right))
        examples = {}
        for key in left.keys() | right.keys():
            old, new = left.get(key), right.get(key)
            if not new:
                kind = "removed"
            elif not old:
                kind = "added"
            elif old != new:
                kind = "relinked"
            else:
                counts["unchanged"] += 1
                continue
            counts[kind] += 1
            # Select the most recent change of each kind with stable tie-breaking.
            rank = (new or old)[-1]["time"], key
            if kind not in examples or rank > examples[kind][0]:
                examples[kind] = (rank, old, new)
        rules.append(
            {
                "rule": name,
                **counts,
                "examples": {
                    kind: {"before": _example(old), "after": _example(new)}
                    for kind, (_, old, new) in sorted(examples.items())
                },
            }
        )
    return {
        "events": len(events),
        "rules": rules,
        "totals": {key: sum(rule[key] for rule in rules) for key in _COUNTS},
        "current": {key: current[key] for key in THRESHOLD_LIMITS},
        "proposed": {key: proposed[key] for key in THRESHOLD_LIMITS},
        "revision": current["revision"],
    }


def policy_preview(store, identity, payload):
    identity.require("analyst")
    proposed = validate_thresholds(payload)
    with store.connect() as db:
        authorize_current(db, identity, "analyst")
        current = Telemetry.settings(db, identity.tenant)
        if proposed["revision"] != current["revision"]:
            raise ValueError("Policy revision changed; refresh before editing")
        as_of = time.time()
        rows = db.execute(
            "SELECT source, id AS event_id, time, actor, category, "
            "json_extract(payload,'$.anomalous') AS anomalous, "
            "json_extract(payload,'$.external') AS external, "
            "json_extract(payload,'$.rows') AS rows, json_extract(payload,'$.bytes') AS bytes "
            "FROM events WHERE tenant=? LIMIT ?",
            (identity.tenant, MAX_EVENTS + 1),
        )
        events = [dict(row) for row in rows]
        if len(events) > MAX_EVENTS:
            raise ValueError("Retained event limit exceeded; preview would be incomplete")
    result = compare_thresholds(events, current, proposed)
    return {"schema": "detection-preview/1", "as_of": as_of, **result}
