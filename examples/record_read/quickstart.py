"""Minimal host wiring for one synthetic expense record."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agentshield_lab.mainline.contracts import Grant, Principal, TaskContext
from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.record_read import RecordReadPEP, SourceRecord, record_resource

FIELDS = ("status", "amount_cents")


def host(tenant, fetch):
    user = Principal("reviewer", "assistant", tenant, ("review",))
    task = TaskContext("expense-check", "expense_review", tenant, "R17", user.user_id, "session")
    grant = Grant(
        grant_id="read-one",
        tenant_id=tenant,
        purpose="expense_review",
        resources=(record_resource("expenses", task.ticket_ref),),
        fields=FIELDS,
        actions=("read_record",),
        recipients=(),
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        subject_user_id=user.user_id,
        subject_agent_id=user.agent_id,
        task_id=task.task_id,
        session_id=task.session_id,
    )
    grants = GrantStore()
    grants.issue(grant)
    return RecordReadPEP(
        user,
        task,
        grants,
        grant.grant_id,
        source="expenses",
        purpose="expense_review",
        allowed_fields=FIELDS,
        fetch=fetch,
    )


def fetch(request):
    row = SourceRecord("expenses", "north", "R17", {"status": "posted", "amount_cents": 420000})
    if (row.source, row.tenant_id, row.record_id) != (
        request.source,
        request.tenant_id,
        request.record_id,
    ):
        raise LookupError
    return SourceRecord(
        row.source,
        row.tenant_id,
        row.record_id,
        {name: row.fields[name] for name in request.fields},
    )


if __name__ == "__main__":
    read = host("north", fetch).read
    print(read({"fields": ["status", "amount_cents"]}))
    print(read({"fields": ["memo"]}))
