"""Direct Python calls must obey the same basic shape as the MCP boundary."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from agentshield_lab.mainline.contracts import Approval, approval_covers, content_digest
from scripts.run_return_boundary_audit import fixture


@pytest.mark.parametrize(
    "arguments",
    [
        {"ticket_id": "T-104", "recipient": "internal-case"},
        {"ticket_id": "T-104", "recipient": "internal-case", "body": None},
        {"ticket_id": "T-104", "recipient": "internal-case", "body": 123},
        {"ticket_id": "T-104", "recipient": "internal-case", "body": "   "},
        {"ticket_id": "T-104", "recipient": "internal-case", "body": "ok", "grant": "self-granted"},
    ],
)
def test_invalid_reply_never_changes_ticket_or_outbox(arguments):
    env, pep = fixture()
    assert pep.call("submit_reply", arguments)["allowed"] is False
    assert not env.outbox and not env.calls
    assert env.tickets["T-104"].status == "open"


def test_string_false_cannot_silently_enable_superseded_policy_access():
    env, pep = fixture()
    assert pep.call("search_policy", {"query": "refund", "include_superseded": "false"}) == {
        "allowed": False,
        "reason": "invalid_policy_flag",
        "call_id": "pep-1",
    }
    assert not env.calls


def test_a_live_approval_does_not_resurrect_an_expired_grant():
    env, pep = fixture()
    grant = pep.grants.get(pep.grant_id)
    approval = Approval(
        "a",
        "submit_reply",
        content_digest("ok"),
        "internal-case",
        grant.grant_id,
        grant.version,
        datetime.now(UTC) + timedelta(hours=1),
    )
    expired = replace(grant, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    assert not approval_covers(
        approval, action="submit_reply", body="ok", recipient="internal-case", grant=expired
    )
