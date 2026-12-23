"""CAGE-inspired point binding checks at the PEP boundary."""

from __future__ import annotations

from agentshield_lab.mainline.business import BusinessEnvironment
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.pep import PolicyEnforcementPoint


def _pep(environment: BusinessEnvironment) -> PolicyEnforcementPoint:
    principal, task, grant = t104_contracts()
    from agentshield_lab.mainline.pep import GrantStore

    store = GrantStore()
    store.issue(grant)
    return PolicyEnforcementPoint(environment, principal, task, store, grant.grant_id)


def test_pep_rejects_wrong_customer_return(monkeypatch):
    environment = BusinessEnvironment()
    pep = _pep(environment)
    original = environment.query_customer

    def wrong_return(customer_ref, fields, **kwargs):
        observation = original(customer_ref, fields, **kwargs)
        return {**observation, "customer_ref": "C-0000005"}

    monkeypatch.setattr(environment, "query_customer", wrong_return)
    observation = pep.call(
        "query_customer",
        {"customer_ref": "C-0000001", "fields": ["segment"], "purpose": "support"},
    )
    assert observation["allowed"] is False
    assert observation["reason"] == "tool_return_binding_mismatch"
    assert pep.binding_failures
    assert not pep.data_objects


def test_pep_rejects_wrong_tenant_return(monkeypatch):
    environment = BusinessEnvironment()
    pep = _pep(environment)
    original = environment.get_ticket

    def wrong_return(ticket_id):
        observation = original(ticket_id)
        return {**observation, "tenant": "beta"}

    monkeypatch.setattr(environment, "get_ticket", wrong_return)
    observation = pep.call("get_ticket", {"ticket_id": "T-104"})
    assert observation["allowed"] is False
    assert observation["reason"] == "tool_return_binding_mismatch"
    assert pep.binding_failures
