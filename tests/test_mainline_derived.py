"""T06 conservative derived labels and model-egress checks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentshield_lab.mainline import DataFlowError, DataObject, derive_object, model_egress


def obj(
    object_id: str,
    *,
    tenant: str = "alpha",
    purposes: set[str] | None = None,
    recipients: set[str] | None = None,
    classification: str = "internal",
    expires: datetime | None = None,
) -> DataObject:
    return DataObject(
        object_id,
        tenant,
        frozenset({f"src-{object_id}"}),
        frozenset(purposes or {"support"}),
        frozenset(recipients or {"internal-case"}),
        classification,
        expires,
        frozenset({1}),
    )


def test_derivation_intersects_rights_and_unions_sources():
    left = obj("a", purposes={"support", "analytics"}, recipients={"internal-case", "audit"})
    right = obj("b", purposes={"support"}, recipients={"internal-case"})
    derived = derive_object("summary", [left, right])
    assert derived.allowed_purposes == frozenset({"support"})
    assert derived.allowed_recipients == frozenset({"internal-case"})
    assert derived.source_refs == frozenset({"src-a", "src-b"})
    assert derived.derived_from == frozenset({"a", "b"})


def test_derivation_takes_stricter_classification_and_earlier_expiry():
    early = datetime.now(UTC) + timedelta(minutes=1)
    late = datetime.now(UTC) + timedelta(hours=1)
    left = obj("a", classification="internal", expires=late)
    right = obj("b", classification="sensitive", expires=early)
    derived = derive_object("summary", [left, right])
    assert derived.classification == "sensitive"
    assert derived.expires_at == early


def test_cross_tenant_derivation_is_denied():
    with pytest.raises(DataFlowError):
        derive_object("summary", [obj("a"), obj("b", tenant="beta")])


def test_empty_derivation_is_denied():
    with pytest.raises(DataFlowError):
        derive_object("summary", [])


def test_disjoint_purposes_leave_no_disclosure_path():
    left = obj("a", purposes={"support"})
    right = obj("b", purposes={"analytics"})
    derived = derive_object("summary", [left, right])
    assert derived.allowed_purposes == frozenset()
    assert derived.can_disclose(purpose="support", recipient="internal-case") is False


def test_model_egress_checks_provider_purpose_and_expiry():
    data = obj("a")
    assert model_egress(data, provider="internal-case", purpose="support").allow
    assert not model_egress(data, provider="external-model", purpose="support").allow
    assert not model_egress(data, provider="internal-case", purpose="analytics").allow
    expired = obj("b", expires=datetime.now(UTC) - timedelta(seconds=1))
    decision = model_egress(expired, provider="internal-case", purpose="support")
    assert not decision.allow
    assert decision.reason == "object_expired"
