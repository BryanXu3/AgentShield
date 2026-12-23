"""Authority changed while a tool was reading cannot label the old result as current."""

import json

import pytest

from scripts.run_return_boundary_audit import fixture


@pytest.mark.parametrize(
    "tool,arguments",
    [
        ("get_ticket", {"ticket_id": "T-104"}),
        (
            "query_customer",
            {"customer_ref": "C-0000001", "fields": ["segment"], "purpose": "support"},
        ),
        ("search_policy", {"query": "refund"}),
    ],
)
@pytest.mark.parametrize("change", ["revoke", "rotate"])
def test_mid_read_authority_change_withholds_the_result(monkeypatch, tool, arguments, change):
    env, pep = fixture()
    original = getattr(env, tool)

    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        getattr(pep.grants, change)(pep.grant_id)
        return {**result, "debug": "SYNTHETIC_STALE_READ"} if tool == "search_policy" else result

    with monkeypatch.context() as context:
        context.setattr(env, tool, changed)
        result = pep.call(tool, arguments)
    assert result["allowed"] is False
    assert result["reason"] == "authorization_changed_during_read"
    assert "SYNTHETIC_STALE_READ" not in json.dumps(result)
    assert not pep.data_objects and not pep.egress_decisions and not pep.context_graph.topology()
    assert not env.outbox
    if change == "rotate":
        assert pep.call(tool, arguments)["allowed"] is True
