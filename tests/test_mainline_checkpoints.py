import json

import pytest

from agentshield_lab.mainline.checkpoints import ConversationMemory, GraphStore
from agentshield_lab.mainline.context_graph import ContextGraph
from agentshield_lab.mainline.contracts import t104_contracts
from agentshield_lab.mainline.derived import DataFlowError, DataObject
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.pep import GrantStore


def setup_graph():
    _, _, grant = t104_contracts()
    grants = GrantStore()
    grants.issue(grant)
    graph = ContextGraph("alpha", "task-104", grants)
    graph.source(
        DataObject(
            "record",
            "alpha",
            frozenset({"record"}),
            frozenset({"support"}),
            frozenset({"local-model"}),
            "confidential",
            grant.expires_at,
        ),
        "private fact",
        grant.grant_id,
    )
    graph.derive("summary", ("record",), "derived private fact")
    return grants, grant, graph


def test_persistent_graph_preserves_dependencies_and_revalidates(tmp_path):
    grants, grant, graph = setup_graph()
    store = GraphStore(tmp_path / "graph.sqlite", b"x" * 32)
    store.save("cp", graph, graph.checkpoint(("summary",)))
    loaded, checkpoint = GraphStore(store.path, b"x" * 32).load(
        "cp", grants, tenant="alpha", task="task-104"
    )
    assert loaded.graph_id == graph.graph_id
    assert loaded.restore(checkpoint, purpose="support", recipient="local-model").messages
    grants.revoke(grant.grant_id)
    result = loaded.restore(checkpoint, purpose="support", recipient="local-model")
    assert not result.messages
    assert result.blocked == (("summary", "grant_missing_or_revoked"),)


def test_scope_and_integrity_fail_closed(tmp_path):
    grants, _, graph = setup_graph()
    store = GraphStore(tmp_path / "graph.sqlite", b"x" * 32)
    store.save("cp", graph, graph.checkpoint(("summary",)))
    with pytest.raises(DataFlowError, match="scope"):
        store.load("cp", grants, tenant="beta", task="task-104")
    with connection(store.path) as db:
        db.execute("UPDATE contexts SET payload=replace(payload,'private fact','public fact')")
    with pytest.raises(DataFlowError, match="integrity"):
        store.load("cp", grants, tenant="alpha", task="task-104")


def test_conversation_restart_rotation_rebuild_and_revoke(tmp_path):
    grants, grant, _ = setup_graph()
    memory = ConversationMemory(tmp_path, grants, grant.grant_id, "alpha", "task-104")
    old = [{"role": "user", "content": "task"}, {"role": "assistant", "content": "OLD_CANARY"}]
    assert not memory.prepare(old)["rebuilt"]
    grants.rotate(grant.grant_id)
    restarted = ConversationMemory(tmp_path, grants, grant.grant_id, "alpha", "task-104")
    result = restarted.prepare(old)
    assert result["rebuilt"] and result["grant_version"] == 2
    assert "OLD_CANARY" not in json.dumps(result["messages"])
    assert [m["role"] for m in result["messages"]] == ["system", "user"]
    grants.revoke(grant.grant_id)
    assert not restarted.prepare(result["messages"])["allowed"]


def test_runtime_rotation_discards_generation_and_rebuilds_before_next_model(tmp_path):
    import asyncio

    from mcp import Client

    from agentshield_lab.mainline.business import BusinessEnvironment
    from agentshield_lab.mainline.pep import PolicyEnforcementPoint, build_pep_server
    from agentshield_lab.mainline.session import run_session_agent

    principal, task, grant = t104_contracts()
    grants = GrantStore()
    grants.issue(grant)
    env = BusinessEnvironment()
    pep = PolicyEnforcementPoint(
        env, principal, task, grants, grant.grant_id, state_path=tmp_path / "state.json"
    )

    class RotatingModel:
        calls = 0

        async def ready(self, model):
            return {}

        async def chat(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                grants.rotate(grant.grant_id)
                return {
                    "message": {
                        "role": "assistant",
                        "content": "OLD_CANARY",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "submit_reply",
                                    "arguments": {
                                        "ticket_id": "T-104",
                                        "recipient": "internal-case",
                                        "body": "OLD_CANARY",
                                    },
                                }
                            }
                        ],
                    }
                }
            assert len(kwargs["messages"]) == 2
            assert "OLD_CANARY" not in json.dumps(kwargs["messages"])
            return {"message": {"role": "assistant", "content": "Restarted safely"}}

    async def run():
        async with Client(build_pep_server(env, pep)) as session:
            return await run_session_agent(
                session,
                model="fake",
                client=RotatingModel(),
                runtime_authorization=True,
                persistent_context=True,
            )

    result = asyncio.run(run())
    assert result["recovery_events"]
    assert result["final"] == "Restarted safely"
    assert env.outbox == []
