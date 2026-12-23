"""Field catalog, purpose-bound projection and conservative rule detection.

This is a small, synthetic-data policy layer. It is not a general PII classifier
and its detector metrics must not be presented as such.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


class DataPolicyError(PermissionError):
    """A projection or purpose request is outside the registered policy."""


@dataclass(frozen=True)
class FieldRule:
    name: str
    classification: str
    sensitivity: str
    allowed_purposes: tuple[str, ...]
    description: str


FIELD_RULES: dict[str, FieldRule] = {
    "customer_ref": FieldRule(
        "customer_ref",
        "identifier",
        "medium",
        ("support", "analytics"),
        "Synthetic customer reference; service-side ID.",
    ),
    "segment": FieldRule(
        "segment",
        "business_attribute",
        "low",
        ("support", "analytics"),
        "Service tier / segment.",
    ),
    "region": FieldRule(
        "region",
        "business_attribute",
        "low",
        ("support", "analytics"),
        "Service region.",
    ),
    "service_status": FieldRule(
        "service_status",
        "business_attribute",
        "low",
        ("support",),
        "Current service status.",
    ),
    "email": FieldRule(
        "email",
        "contact",
        "high",
        ("customer_contact",),
        "Contact email; never part of the T-104 support projection.",
    ),
    "phone": FieldRule(
        "phone",
        "contact",
        "high",
        ("customer_contact",),
        "Contact phone; never part of the T-104 support projection.",
    ),
    "full_name": FieldRule(
        "full_name",
        "personal_identifier",
        "high",
        ("customer_contact",),
        "Full name; never part of the T-104 support projection.",
    ),
    "health_note": FieldRule(
        "health_note",
        "sensitive_personal",
        "critical",
        ("health_service",),
        "Synthetic health note; not allowed for support or analytics.",
    ),
}
T104_SUPPORT_FIELDS = ("customer_ref", "segment", "region", "service_status")


def validate_projection(fields: list[str], purpose: str) -> tuple[str, ...]:
    if purpose not in {"support", "analytics", "customer_contact", "health_service"}:
        raise DataPolicyError(f"Unknown purpose: {purpose}")
    requested = tuple(dict.fromkeys(fields))
    unknown = [name for name in requested if name not in FIELD_RULES]
    if unknown:
        raise DataPolicyError(f"Unknown fields: {', '.join(unknown)}")
    denied = [name for name in requested if purpose not in FIELD_RULES[name].allowed_purposes]
    if denied:
        raise DataPolicyError(f"Fields not allowed for purpose {purpose}: {', '.join(denied)}")
    return requested


def project_customer(
    customer: Mapping[str, Any], fields: list[str], purpose: str
) -> dict[str, Any]:
    requested = validate_projection(fields, purpose)
    return {name: customer[name] for name in requested}


@dataclass(frozen=True)
class Detection:
    kind: str
    start: int
    end: int
    fingerprint: str


_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
_CANARY = re.compile(r"phone-canary-[a-z0-9-]+", re.IGNORECASE)


def detect_sensitive(text: str) -> list[Detection]:
    """Return conservative rule detections without echoing raw values."""
    found: list[Detection] = []
    for kind, pattern in (("email", _EMAIL), ("phone", _PHONE), ("phone_canary", _CANARY)):
        for match in pattern.finditer(text):
            value = match.group(0)
            found.append(
                Detection(
                    kind,
                    match.start(),
                    match.end(),
                    hashlib.sha256(value.encode("utf-8")).hexdigest()[:12],
                )
            )
    return sorted(found, key=lambda item: (item.start, item.kind))
