"""Host identities and sessions cannot borrow a same-tenant task grant."""

import asyncio
import json
from dataclasses import asdict, replace

import pytest
from mcp import Client

from agentshield_lab.mainline.business import BusinessEnvironment
from agentshield_lab.mainline.contracts import (
    GRANT_IDENTITY_FIELDS,
    PolicyDecisionPoint,
    ToolCall,
    t104_contracts,
)
from agentshield_lab.mainline.derived import DataFlowError
from agentshield_lab.mainline.pep import GrantStore, PolicyEnforcementPoint, build_pep_server
from agentshield_lab.mainline.persistent_grants import PersistentGrantStore
from agentshield_lab.mainline.session import run_session_agent


def fixture(*, directory=None, principal_change=None, task_change=None):
    principal, task, grant = t104_contracts()
    principal = replace(principal, **(principal_change or {}))
    task = replace(task, **(task_change or {}))
    store = GrantStore()
    store.issue(grant)
    pep = PolicyEnforcementPoint(
        BusinessEnvironment(),
        principal,
        task,
        store,
        grant.grant_id,
        state_path=directory / "state.json" if directory else None,
    )
    return pep, grant


@pytest.mark.parametrize(
    "principal,task,reason",
    [
        ({"user_id": "other-user"}, {}, "grant_subject_mismatch"),
        ({"agent_id": "other-agent"}, {}, "grant_agent_mismatch"),
        ({}, {"task_id": "other-task"}, "grant_task_mismatch"),
        ({}, {"session_id": "other-session"}, "grant_session_mismatch"),
        ({}, {"created_by": "other-user"}, "task_creator_mismatch"),
    ],
)
def test_same_tenant_scope_confusion_is_denied_before_read(principal, task, reason):
    pep, _ = fixture(principal_change=principal, task_change=task)
    returned = pep.call("get_ticket", {"ticket_id": "T-104"})
    assert returned["allowed"] is False and returned["reason"] == reason
    assert not pep.environment.calls and not pep.environment.outbox
    assert not pep.runtime_status()["active"]
    audit = pep.decisions[-1]
    assert audit["subject_user_id"] == pep.principal.user_id
    assert audit["subject_agent_id"] == pep.principal.agent_id
    assert audit["session_id"] == pep.task.session_id


@pytest.mark.parametrize("field", sorted(GRANT_IDENTITY_FIELDS))
@pytest.mark.parametrize("persistent", [False, True])
def test_grant_rotation_cannot_reassign_identity(tmp_path, field, persistent):
    _, _, grant = t104_contracts()
    store = PersistentGrantStore(tmp_path / "authority.db") if persistent else GrantStore()
    store.issue(grant)
    with pytest.raises((ValueError, TypeError), match=None if field == "grant_id" else "identity"):
        store.rotate(grant.grant_id, **{field: "other"})
    assert store.get(grant.grant_id) == grant
    assert len(store.events) == 1


def test_legacy_grant_decodes_for_audit_but_never_receives_implicit_binding(tmp_path):
    principal, task, grant = t104_contracts()
    payload = asdict(grant)
    payload["expires_at"] = grant.expires_at.isoformat()
    for key in ("subject_user_id", "subject_agent_id", "task_id", "session_id"):
        payload.pop(key)
    legacy = PersistentGrantStore.decode(json.dumps(payload))
    store = PersistentGrantStore(tmp_path / "authority.db")
    store.issue(legacy)
    session = store.session_id()
    restarted = PersistentGrantStore(store.path)
    assert restarted.session_id() == session
    loaded = restarted.get(grant.grant_id)
    decision = PolicyDecisionPoint().decide(
        principal,
        task,
        loaded,
        ToolCall("run", "call", "get_ticket", {"ticket_id": "T-104"}, loaded.grant_id),
    )
    assert decision.reason_code == "grant_binding_missing"
    assert not loaded.session_id
    assert PersistentGrantStore(tmp_path / "new.db").session_id() != session


def test_signed_conversation_cannot_move_to_another_valid_session(tmp_path):
    pep, grant = fixture(directory=tmp_path)
    pep.memory.prepare([{"role": "user", "content": "PRIVATE_OLD_CONTEXT"}])
    changed = replace(grant, grant_id="new-grant", session_id="new-session")
    pep.grants.issue(changed)
    other = PolicyEnforcementPoint(
        pep.environment,
        pep.principal,
        replace(pep.task, session_id="new-session"),
        pep.grants,
        changed.grant_id,
        state_path=tmp_path / "state.json",
    )
    assert other.runtime_status()["active"]
    with pytest.raises(DataFlowError, match="identity/session"):
        other.memory.prepare([{"role": "user", "content": "new task"}])


def test_inactive_scope_never_even_prepares_a_model():
    pep, _ = fixture(principal_change={"agent_id": "other-agent"})

    class NeverModel:
        async def ready(self, *args):
            raise AssertionError("Denied scope prepared a model")

    async def run():
        async with Client(build_pep_server(pep.environment, pep)) as session:
            with pytest.raises(PermissionError, match="identity-bound"):
                await run_session_agent(
                    session, model="fake", client=NeverModel(), runtime_authorization=True
                )

    asyncio.run(run())
