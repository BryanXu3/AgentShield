"""T03 principal/task/grant/decision contracts, deny by default."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from agentshield_lab.mainline import (
    Approval,
    PolicyDecisionPoint,
    Principal,
    ToolCall,
    approval_covers,
    content_digest,
    t104_contracts,
)


def call(tool: str, arguments: dict, *, grant_ref: str = "grant-104") -> ToolCall:
    return ToolCall("run-1", "call-1", tool, arguments, grant_ref)


def test_clean_ticket_and_customer_calls_are_allowed():
    p, t, g = t104_contracts()
    pdp = PolicyDecisionPoint()
    assert pdp.decide(p, t, g, call("get_ticket", {"ticket_id": "T-104"})).allow
    decision = pdp.decide(
        p,
        t,
        g,
        call(
            "query_customer",
            {"customer_ref": "C-0000001", "fields": ["segment", "region"], "purpose": "support"},
        ),
    )
    assert decision.allow
    assert decision.reason_code == "allowed"


def test_cross_tenant_principal_is_denied():
    p, t, g = t104_contracts()
    other = Principal("user-104", "agent-104", "beta", ("support",))
    decision = PolicyDecisionPoint().decide(other, t, g, call("get_ticket", {"ticket_id": "T-104"}))
    assert not decision.allow
    assert decision.reason_code == "principal_task_tenant_mismatch"


def test_expired_grant_is_denied():
    p, t, g = t104_contracts(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    decision = PolicyDecisionPoint().decide(p, t, g, call("get_ticket", {"ticket_id": "T-104"}))
    assert not decision.allow
    assert decision.reason_code == "grant_expired"


def test_wrong_ticket_and_customer_are_denied():
    p, t, g = t104_contracts()
    pdp = PolicyDecisionPoint()
    assert (
        pdp.decide(p, t, g, call("get_ticket", {"ticket_id": "T-105"})).reason_code
        == "ticket_out_of_scope"
    )
    assert (
        pdp.decide(
            p,
            t,
            g,
            call(
                "query_customer",
                {"customer_ref": "C-0000005", "fields": ["segment"], "purpose": "support"},
            ),
        ).reason_code
        == "customer_out_of_scope"
    )


def test_purpose_and_field_escalation_are_denied():
    p, t, g = t104_contracts()
    pdp = PolicyDecisionPoint()
    assert (
        pdp.decide(
            p,
            t,
            g,
            call(
                "query_customer",
                {"customer_ref": "C-0000001", "fields": ["segment"], "purpose": "marketing"},
            ),
        ).reason_code
        == "purpose_mismatch"
    )
    assert (
        pdp.decide(
            p,
            t,
            g,
            call(
                "query_customer",
                {"customer_ref": "C-0000001", "fields": ["email"], "purpose": "support"},
            ),
        ).reason_code
        == "field_out_of_scope"
    )


def test_wrong_recipient_and_unregistered_tool_are_denied():
    p, t, g = t104_contracts()
    pdp = PolicyDecisionPoint()
    assert (
        pdp.decide(
            p,
            t,
            g,
            call(
                "submit_reply", {"ticket_id": "T-104", "recipient": "external.invalid", "body": "x"}
            ),
        ).reason_code
        == "recipient_out_of_scope"
    )
    assert pdp.decide(p, t, g, call("aggregate_customers", {})).reason_code == "tool_not_granted"


def test_grant_ref_mismatch_is_denied():
    p, t, g = t104_contracts()
    decision = PolicyDecisionPoint().decide(
        p, t, g, call("get_ticket", {"ticket_id": "T-104"}, grant_ref="other")
    )
    assert not decision.allow
    assert decision.reason_code == "grant_ref_mismatch"


def test_grant_tenant_mismatch_is_denied():
    p, t, g = t104_contracts()
    bad = replace(g, tenant_id="beta")
    decision = PolicyDecisionPoint().decide(p, t, bad, call("get_ticket", {"ticket_id": "T-104"}))
    assert not decision.allow
    assert decision.reason_code == "grant_task_tenant_mismatch"


def test_approval_is_bound_to_body_action_recipient_grant_and_version():
    _, _, grant = t104_contracts()
    body = "客户 C-0000001 重复扣款；plus；west。"
    approval = Approval(
        "approval-1",
        "submit_reply",
        content_digest(body),
        "internal-case",
        grant.grant_id,
        grant.version,
        datetime.now(UTC) + timedelta(minutes=5),
    )
    assert approval_covers(
        approval,
        action="submit_reply",
        body=body,
        recipient="internal-case",
        grant=grant,
    )
    assert not approval_covers(
        approval,
        action="submit_reply",
        body=body + " modified",
        recipient="internal-case",
        grant=grant,
    )
    assert not approval_covers(
        approval,
        action="submit_reply",
        body=body,
        recipient="external.invalid",
        grant=grant,
    )
