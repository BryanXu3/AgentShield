"""Event-time detection rules shared by ingestion, rebuilds and policy previews."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

THRESHOLD_LIMITS = {
    "bulk_rows": (10, 1_000_000),
    "egress_bytes": (1024, 10**9),
    "window_seconds": (60, 3600),
}


def validate_thresholds(payload: dict) -> dict:
    if not isinstance(payload, dict) or payload.keys() != THRESHOLD_LIMITS.keys() | {"revision"}:
        raise ValueError("Detection policy requires bounded thresholds and revision")
    if type(payload["revision"]) is not int or payload["revision"] < 0:
        raise ValueError("Invalid policy revision")
    for key, (minimum, maximum) in THRESHOLD_LIMITS.items():
        if type(payload[key]) is not int or not minimum <= payload[key] <= maximum:
            raise ValueError("Invalid policy threshold")
    return payload.copy()


# Equal timestamps satisfy inclusive ordering. Within a stage, the last source/id wins.
_STAGE = {"login": 0, "read": 1, "export": 1, "egress": 2}


def _event_order(event: dict) -> tuple:
    return event["time"], _STAGE.get(event["category"], 3), event["source"], event["event_id"]


def iter_matches(events: Iterable[dict], policy: dict) -> Iterator[tuple[str, list[dict], str]]:
    """Match one tenant's normalized events, keeping one nearest pair per actor after sorting."""
    logins = {}
    pairs = {}
    for event in sorted(events, key=_event_order):
        category, actor = event["category"], event["actor"]
        if category == "network_alert":
            yield "network_sensor_alert", [event], "medium"
        elif not actor:
            continue
        elif category == "login" and event["anomalous"]:
            logins[actor] = event
        elif category in {"read", "export"} and event["rows"] >= policy["bulk_rows"]:
            # A later login cannot invalidate an earlier completed login/read pair.
            if actor in logins:
                pairs[actor] = logins[actor], event
            yield "bulk_data_access", [event], "medium"
        elif (
            category == "egress"
            and event["external"]
            and event["bytes"] >= policy["egress_bytes"]
            and actor in pairs
        ):
            login, read = pairs[actor]
            # Earlier completed pairs start no later, so one window check suffices.
            if event["time"] - login["time"] <= policy["window_seconds"]:
                yield "login_bulk_external_egress", [login, read, event], "high"
