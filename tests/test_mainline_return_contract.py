"""Untrusted tool outputs must not acquire trusted lineage before validation."""

from __future__ import annotations

import json

import pytest

from scripts.run_return_boundary_audit import ARGS, FAULTS, MARKER, finish_clean, fixture, mutate


@pytest.mark.parametrize("fault", (*FAULTS, "backend_exception"))
def test_customer_return_faults_are_contained_and_clean_work_still_completes(monkeypatch, fault):
    env, pep = fixture()
    original = env.query_customer

    def broken(*args, **kwargs):
        return mutate(original(*args, **kwargs), fault)

    with monkeypatch.context() as context:
        context.setattr(env, "query_customer", broken)
        returned = pep.call("query_customer", ARGS)
    assert returned["allowed"] is False
    assert MARKER not in json.dumps(returned)
    assert not pep.data_objects
    assert not pep.egress_decisions
    assert not pep.context_graph.topology()
    assert env.tickets["T-104"].status == "open"
    assert not env.outbox
    assert finish_clean(env, pep)


def test_service_pep_metadata_is_compatible_with_gateway_projection_checks(monkeypatch):
    env, pep = fixture()
    original = env.query_customer

    def remote(*args, **kwargs):
        return {**original(*args, **kwargs), "allowed": True, "call_id": "service-123"}

    monkeypatch.setattr(env, "query_customer", remote)
    returned = pep.call("query_customer", ARGS)
    assert returned["allowed"] is True
    assert returned["call_id"] == "pep-1"
    assert len(pep.data_objects) == 1


@pytest.mark.parametrize("fields", [[{}], [["segment"]], [None], [True], [], "segment"])
def test_malformed_field_requests_are_denied_before_tool_execution(fields):
    env, pep = fixture()
    returned = pep.call("query_customer", {**ARGS, "fields": fields})
    assert returned["allowed"] is False
    assert returned["reason"] == "field_out_of_scope"
    assert not env.calls
    assert not pep.data_objects


@pytest.mark.parametrize(
    "tool,arguments",
    [
        ("get_ticket", {"ticket_id": "T-104"}),
        ("query_customer", ARGS),
        ("search_policy", {"query": "refund"}),
        ("submit_reply", {"ticket_id": "T-104", "recipient": "internal-case", "body": "ok"}),
    ],
)
def test_explicit_upstream_denial_is_not_misreported_as_binding_error(monkeypatch, tool, arguments):
    env, pep = fixture()
    reason = "business_rejected:PermissionError"
    monkeypatch.setattr(
        env,
        tool,
        lambda *a, **k: {"allowed": False, "reason": reason, "debug": MARKER, "message": MARKER},
    )
    returned = pep.call(tool, arguments)
    assert returned == {"allowed": False, "reason": reason, "call_id": "pep-1"}
    assert not pep.binding_failures and not pep.data_objects
