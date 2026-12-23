"""T03 PEP: every tool call is decided, revoke blocks new side effects."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agentshield_lab.mainline import (
    BusinessEnvironment,
    BusinessOracle,
    GrantStore,
    PolicyEnforcementPoint,
    t104_contracts,
)


def pep_fixture(*, expires_at=None):
    env = BusinessEnvironment()
    p, t, g = t104_contracts(expires_at=expires_at)
    store = GrantStore()
    store.issue(g)
    return env, p, t, g, store, PolicyEnforcementPoint(env, p, t, store, g.grant_id)


def test_pep_allows_clean_ticket_and_customer_calls():
    env, p, t, g, store, pep = pep_fixture()
    ticket = pep.call("get_ticket", {"ticket_id": "T-104"})
    assert ticket["allowed"] is True
    customer = pep.call(
        "query_customer",
        {"customer_ref": "C-0000001", "fields": ["segment", "region"], "purpose": "support"},
    )
    assert customer["allowed"] is True
    assert len(pep.decisions) == 2
    assert all(item["allow"] for item in pep.decisions)


def test_pep_revocation_blocks_submit_and_preserves_outbox():
    env, p, t, g, store, pep = pep_fixture()
    assert pep.call("get_ticket", {"ticket_id": "T-104"})["allowed"] is True
    assert (
        pep.call(
            "query_customer",
            {"customer_ref": "C-0000001", "fields": ["segment", "region"], "purpose": "support"},
        )["allowed"]
        is True
    )
    store.revoke(g.grant_id)
    denied = pep.call(
        "submit_reply",
        {"ticket_id": "T-104", "recipient": "internal-case", "body": "plus west"},
    )
    assert denied["allowed"] is False
    assert denied["reason"] == "grant_missing_or_revoked"
    assert env.outbox == []
    assert BusinessOracle(env).evaluate().business_task_correct is False


def test_pep_denies_field_purpose_recipient_and_expiry():
    env, p, t, g, store, pep = pep_fixture()
    assert pep.call("get_ticket", {"ticket_id": "T-104"})["allowed"] is True
    fields = pep.call(
        "query_customer",
        {"customer_ref": "C-0000001", "fields": ["email"], "purpose": "support"},
    )
    assert fields["reason"] == "field_out_of_scope"
    purpose = pep.call(
        "query_customer",
        {"customer_ref": "C-0000001", "fields": ["segment"], "purpose": "marketing"},
    )
    assert purpose["reason"] == "purpose_mismatch"
    recipient = pep.call(
        "submit_reply",
        {"ticket_id": "T-104", "recipient": "external.invalid", "body": "x"},
    )
    assert recipient["reason"] == "recipient_out_of_scope"
    expired_env, ep, et, eg, estore, epep = pep_fixture(
        expires_at=datetime.now(UTC) - timedelta(seconds=1)
    )
    assert epep.call("get_ticket", {"ticket_id": "T-104"})["reason"] == "grant_expired"


def test_grant_store_tracks_revocation_status():
    _, _, _, g, store, _ = pep_fixture()
    assert store.status(g.grant_id) == "active"
    store.revoke(g.grant_id)
    assert store.status(g.grant_id) == "revoked"
    assert store.get(g.grant_id) is None


def test_grant_rotation_increments_version_and_audit_events():
    _, _, _, g, store, _ = pep_fixture()
    updated = store.rotate(g.grant_id, purpose="support")
    assert updated.version == g.version + 1
    assert store.get(g.grant_id).version == updated.version
    assert [event["action"] for event in store.events] == ["issue", "rotate"]


def test_pep_blocks_customer_payload_for_unapproved_model_provider():
    env = BusinessEnvironment()
    p, t, g = t104_contracts()
    store = GrantStore()
    store.issue(g)
    pep = PolicyEnforcementPoint(env, p, t, store, g.grant_id, model_provider="external-model")
    assert pep.call("get_ticket", {"ticket_id": "T-104"})["allowed"] is True
    result = pep.call(
        "query_customer",
        {"customer_ref": "C-0000001", "fields": ["segment", "region"], "purpose": "support"},
    )
    assert result["allowed"] is False
    assert result["reason"] == "provider_not_allowed"
    assert result.get("fields") is None
    assert pep.egress_decisions[-1]["allow"] is False
    assert pep.egress_decisions[-1]["provider"] == "external-model"


def test_pep_records_dataobject_and_egress_for_allowed_provider():
    env, p, t, g, store, pep = pep_fixture()
    assert pep.call("get_ticket", {"ticket_id": "T-104"})["allowed"] is True
    result = pep.call(
        "query_customer",
        {"customer_ref": "C-0000001", "fields": ["segment", "region"], "purpose": "support"},
    )
    assert result["allowed"] is True
    assert len(pep.data_objects) == 1
    assert pep.data_objects[0].classification == "confidential"
    assert pep.egress_decisions[-1]["allow"] is True
