"""Local, resource-specific task limits applied beneath the resource registry's role policy."""

from __future__ import annotations

from typing import Any

USES = ("report", "model", "embedding")


def _distinct(items, *, empty=False):
    return (
        isinstance(items, list)
        and (empty or bool(items))
        and all(type(value) is str and value for value in items)
        and len(set(items)) == len(items)
    )


def report_destination(purpose):
    return "internal-analytics" if purpose == "analytics" else "internal-case"


def report_allowed(grant: dict, recipient: str) -> bool:
    return (
        recipient == report_destination(grant["purpose"])
        and recipient in grant["recipients"]
        and "export_report" in grant["actions"]
    )


def fields_for(grant: dict, resource: str) -> set[str]:
    if resource not in grant["resources"]:
        return set()
    common = set(grant["fields"])
    if "resource_fields" not in grant:
        return common
    return common.intersection(grant["resource_fields"].get(resource, []))


def compile_scope(payload: dict, resources: dict[str, dict]) -> dict[str, Any]:
    """Validate an explicit task or mark a compatibility grant made by an earlier API client."""
    purpose = payload["purpose"]
    if set(payload) - {"purpose", "resources", "agent", "incident_id", "scope"}:
        raise ValueError("Unknown delegation property")
    if payload.get("incident_id") and purpose != "investigation":
        raise ValueError("An incident is only valid for an investigation")
    explicit = "scope" in payload
    events = "security-events" in resources
    if explicit:
        scope = payload["scope"]
        keys = {"fields", "uses", "ttl_seconds"} | ({"event_scope"} if events else set())
        if type(scope) is not dict or scope.keys() != keys:
            raise ValueError(
                "Specify fields by resource, explicit uses, lifetime and any event scope"
            )
        selected = scope["fields"]
        uses = scope["uses"]
        lifetime = scope["ttl_seconds"]
        if type(selected) is not dict or selected.keys() != resources.keys():
            raise ValueError("Choose fields for every selected resource and no others")
        if not _distinct(uses, empty=True) or not set(uses).issubset(USES):
            raise ValueError("Choose distinct registered uses")
        if type(lifetime) is not int or not 60 <= lifetime <= 900:
            raise ValueError("The delegation must last 60 to 900 seconds")
        if events and (
            not payload.get("incident_id") or scope["event_scope"] not in ("evidence", "window")
        ):
            raise ValueError("Limit event access to an incident and select its evidence scope")
        if payload.get("incident_id") and not events:
            raise ValueError("An incident requires the registered event source")
    else:
        # Older regression/SDK clients have no field picker. Make the broader behavior visible.
        selected = {name: row["fields"] for name, row in resources.items()}
        lifetime = 900
        uses = ["report", "model"]
        if any(r["type"] == "knowledge" for r in resources.values()):
            uses.append("embedding")
    for resource, fields in selected.items():
        if not _distinct(fields):
            raise ValueError("Choose at least one distinct field per resource")
        if not set(fields).issubset(resources[resource]["fields"]):
            raise PermissionError("Field outside the registered resource")
    if "embedding" in uses and not any(
        resources[k]["type"] == "knowledge" and {"title", "body"} <= set(v)
        for k, v in selected.items()
    ):
        raise PermissionError("Semantic retrieval requires an authorized title and body together")
    recipients = ["local-agent"]
    actions = {a for row in resources.values() for a in row["actions"]}
    if "report" in uses:
        actions.add("export_report")
        recipients.append(report_destination(purpose))
    if "model" in uses:
        recipients.append("local-model")
    if "embedding" in uses:
        recipients.append("local-embedding")
    result = {
        "scope_mode": "task" if explicit else "compatibility",
        "resource_fields": {k: sorted(v) for k, v in selected.items()},
        "fields": sorted({field for fields in selected.values() for field in fields}),
        "actions": sorted(actions),
        "recipients": recipients,
        "ttl_seconds": lifetime,
        "read_recipient": "local-agent",
    }
    if events:
        result["event_scope"] = (
            payload["scope"]["event_scope"]
            if explicit
            else ("window" if payload.get("incident_id") else "tenant")
        )
    return result


def restrict_fields(grant: dict, selected: dict) -> None:
    """Intersect each resource independently even when several use the same column name."""
    if type(selected) is not dict or set(selected) != set(grant["resources"]):
        raise ValueError("Specify the retained fields for each resource")
    if any(not _distinct(values, empty=True) for values in selected.values()):
        raise ValueError("Expected distinct field names")
    if any(not set(values).issubset(fields_for(grant, key)) for key, values in selected.items()):
        raise PermissionError("Existing resource scopes cannot be expanded")
    grant["resource_fields"] = {name: sorted(names) for name, names in selected.items()}
    grant["fields"] = sorted({item for names in selected.values() for item in names})
