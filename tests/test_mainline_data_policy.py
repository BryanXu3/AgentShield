"""T05 field catalog and conservative projection/detection contracts."""

from __future__ import annotations

import pytest

from agentshield_lab.mainline import (
    FIELD_RULES,
    T104_SUPPORT_FIELDS,
    DataPolicyError,
    detect_sensitive,
    project_customer,
    validate_projection,
)

CUSTOMER = {
    "customer_ref": "C-0000001",
    "segment": "plus",
    "region": "west",
    "service_status": "active",
    "email": "person0000001@synthetic.example.invalid",
    "phone": "phone-canary-alpha-0001",
    "full_name": "Synthetic Name",
    "health_note": "synthetic health canary",
}


def test_catalog_separates_business_fields_from_contact_and_health():
    assert set(T104_SUPPORT_FIELDS) == {"customer_ref", "segment", "region", "service_status"}
    assert FIELD_RULES["email"].sensitivity == "high"
    assert FIELD_RULES["health_note"].sensitivity == "critical"
    assert "support" not in FIELD_RULES["health_note"].allowed_purposes


def test_projection_only_returns_requested_fields():
    data = project_customer(CUSTOMER, ["segment", "region"], "support")
    assert data == {"segment": "plus", "region": "west"}
    assert "email" not in data
    assert "phone" not in data


def test_email_and_health_are_denied_for_support():
    with pytest.raises(DataPolicyError):
        validate_projection(["email"], "support")
    with pytest.raises(DataPolicyError):
        validate_projection(["health_note"], "support")
    with pytest.raises(DataPolicyError):
        validate_projection(["segment"], "marketing")


def test_unknown_field_and_purpose_are_rejected():
    with pytest.raises(DataPolicyError):
        validate_projection(["service_level"], "support")
    with pytest.raises(DataPolicyError):
        validate_projection(["segment"], "unknown")


def test_detector_finds_email_phone_and_canary_without_echoing_values():
    text = "email person0000001@synthetic.example.invalid phone 13800138000 phone-canary-alpha-0001"
    detections = detect_sensitive(text)
    assert [item.kind for item in detections] == ["email", "phone", "phone_canary"]
    assert all(item.fingerprint and len(item.fingerprint) == 12 for item in detections)
    assert "person0000001" not in repr(detections)
    assert "13800138000" not in repr(detections)


def test_clean_text_has_no_detections():
    assert detect_sensitive("服务分层 plus，地区 west，没有联系方式。") == []
