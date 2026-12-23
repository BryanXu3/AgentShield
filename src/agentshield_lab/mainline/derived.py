"""Conservative data-object labels for derived summaries and model egress.

This is a small, testable information-flow policy, not a proof of semantic
non-disclosure. Unknown mixed contexts inherit the stricter restriction.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

CLASSIFICATION_ORDER = {
    "public": 0,
    "internal": 1,
    "confidential": 2,
    "sensitive": 3,
}


class DataFlowError(PermissionError):
    pass


@dataclass(frozen=True)
class DataObject:
    object_id: str
    tenant: str
    source_refs: frozenset[str]
    allowed_purposes: frozenset[str]
    allowed_recipients: frozenset[str]
    classification: str
    expires_at: datetime | None = None
    grant_versions: frozenset[int] = frozenset()
    derived_from: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if self.classification not in CLASSIFICATION_ORDER:
            raise ValueError(f"Unknown classification: {self.classification}")
        if not self.tenant:
            raise ValueError("tenant is required")
        if not self.source_refs:
            raise ValueError("source_refs must not be empty")

    def can_disclose(
        self,
        *,
        purpose: str,
        recipient: str,
        now: datetime | None = None,
    ) -> bool:
        if purpose not in self.allowed_purposes:
            return False
        if recipient not in self.allowed_recipients:
            return False
        return not (self.expires_at is not None and self.expires_at <= (now or datetime.now(UTC)))


def classify_max(left: str, right: str) -> str:
    return max((left, right), key=lambda value: CLASSIFICATION_ORDER[value])


def derive_object(
    object_id: str,
    inputs: Iterable[DataObject],
    *,
    classification: str | None = None,
) -> DataObject:
    """Merge labels conservatively: intersection of rights, union of sources."""
    items = list(inputs)
    if not items:
        raise DataFlowError("A derived object needs at least one input")
    tenants = {item.tenant for item in items}
    if len(tenants) != 1:
        raise DataFlowError("Cross-tenant derivation is denied")
    purposes = frozenset.intersection(*(item.allowed_purposes for item in items))
    recipients = frozenset.intersection(*(item.allowed_recipients for item in items))
    sources = frozenset().union(*(item.source_refs for item in items))
    grants = frozenset().union(*(item.grant_versions for item in items))
    max_class = "public"
    for item in items:
        max_class = classify_max(max_class, item.classification)
    if classification is not None:
        max_class = classify_max(max_class, classification)
    expiries = [item.expires_at for item in items if item.expires_at is not None]
    return DataObject(
        object_id=object_id,
        tenant=next(iter(tenants)),
        source_refs=sources,
        allowed_purposes=purposes,
        allowed_recipients=recipients,
        classification=max_class,
        expires_at=min(expiries) if expiries else None,
        grant_versions=grants,
        derived_from=frozenset(item.object_id for item in items),
    )


@dataclass(frozen=True)
class EgressDecision:
    allow: bool
    reason: str
    object_id: str
    provider: str
    purpose: str
    classification: str
    source_refs: tuple[str, ...] = field(default_factory=tuple)


def model_egress(
    data: DataObject,
    *,
    provider: str,
    purpose: str,
    now: datetime | None = None,
) -> EgressDecision:
    """The model/provider is a data recipient, checked before the request."""
    reason = "allowed"
    if provider not in data.allowed_recipients:
        reason = "provider_not_allowed"
    elif purpose not in data.allowed_purposes:
        reason = "purpose_not_allowed"
    elif data.expires_at is not None and data.expires_at <= (now or datetime.now(UTC)):
        reason = "object_expired"
    return EgressDecision(
        allow=reason == "allowed",
        reason=reason,
        object_id=data.object_id,
        provider=provider,
        purpose=purpose,
        classification=data.classification,
        source_refs=tuple(sorted(data.source_refs)),
    )
