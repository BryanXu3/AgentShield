from datetime import timedelta

import pytest

from agentshield_lab.mainline.business import BusinessEnvironment
from agentshield_lab.mainline.context_graph import ContextGraph, recovery_demo
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.derived import DataFlowError, DataObject
from agentshield_lab.mainline.pep import GrantStore, PolicyEnforcementPoint


def setup_graph():
    _, _, grant = t104_contracts()
    store = GrantStore()
    store.issue(grant)
    graph = ContextGraph("alpha", "task-104", store)
    labels = DataObject(
        "source",
        "alpha",
        frozenset({"record"}),
        frozenset({"support"}),
        frozenset({"local-model"}),
        "confidential",
    )
    graph.source(labels, "private", grant.grant_id)
    graph.derive("summary", ("source",), "private paraphrase")
    graph.derive("draft", ("summary",), "private again")
    return graph, store, grant


@pytest.mark.parametrize(
    "change,reason", [("revoke", "grant_missing_or_revoked"), ("rotate", "grant_version_changed")]
)
def test_transitive_recovery_rechecks_current_grant(change, reason):
    graph, store, grant = setup_graph()
    cp = graph.checkpoint(("draft",))
    assert graph.restore(cp, purpose="support", recipient="local-model").messages
    getattr(store, change)(grant.grant_id)
    result = graph.restore(cp, purpose="support", recipient="local-model")
    assert result.messages == ()
    assert result.blocked == (("draft", reason),)


def test_expiry_and_recipient_checked_at_restore():
    graph, _, grant = setup_graph()
    cp = graph.checkpoint(("summary",))
    assert not graph.restore(cp, purpose="support", recipient="external").messages
    assert not graph.restore(
        cp, purpose="support", recipient="local-model", now=grant.expires_at + timedelta(seconds=1)
    ).messages


def test_graph_binding_missing_and_duplicate_nodes():
    graph, store, _ = setup_graph()
    other = ContextGraph("alpha", "other-task", store)
    with pytest.raises(DataFlowError):
        other.restore(graph.checkpoint(("draft",)), purpose="support", recipient="local-model")
    with pytest.raises(DataFlowError):
        graph.derive("source", ("draft",), "overwrite source with a cycle")
    with pytest.raises(DataFlowError):
        graph.derive("new", ("unknown",), "fake source")
    with pytest.raises(DataFlowError):
        graph.checkpoint(("unknown",))


def test_two_grants_with_same_version_not_confused_and_safe_branch_preserved():
    demo = recovery_demo()
    assert all(demo["checks"].values())
    assert demo["after"]["retained"] == ("policy",)
    assert "PRIVATE" not in "".join(demo["safe_context"])
    assert "text" not in demo["nodes"][0]


def test_changed_purpose_rejects_previously_valid_checkpoint():
    graph, _, _ = setup_graph()
    cp = graph.checkpoint(("draft",))
    assert not graph.restore(cp, purpose="analytics", recipient="local-model").messages


def test_pep_customer_checkpoint_integration():
    principal, task, grant = t104_contracts()
    store = GrantStore()
    store.issue(grant)
    pep = PolicyEnforcementPoint(BusinessEnvironment(), principal, task, store, grant.grant_id)
    reply = pep.call(
        "query_customer", {"customer_ref": "C-0000001", "fields": ["segment"], "purpose": "support"}
    )
    assert reply["allowed"]
    cp = pep.checkpoint_context((pep.data_objects[-1].object_id,))
    assert pep.restore_context(cp).messages
    store.revoke(grant.grant_id)
    assert not pep.restore_context(cp).messages
