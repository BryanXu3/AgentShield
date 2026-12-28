"""One trusted E101 support task. The host supplies the connection and exposes only read()."""

from datetime import UTC, datetime, timedelta

from agentshield_lab.mainline.contracts import Grant, Principal, TaskContext
from agentshield_lab.mainline.pep import GrantStore
from agentshield_lab.mainline.record_read import RecordReadPEP, SourceRecord, record_resource
from agentshield_lab.mainline.record_selection import RecordSelection

ASSET, SHOP = "order_masked", "fixture-shop"
PURPOSE = "order_status"
FIELDS = ("state",)

# One physical read. The fixture binds the login to E101. The source is a single-shop table.
# The two selectors are internal provenance. Only state can reach the caller.
QUERY = """
    SELECT order_id, region, state FROM ONLY public.order_masked
    WHERE current_user = 'ga_reader' AND session_user = current_user
      AND pg_has_role('ga_orders', 'USAGE') AND row_security_active('public.order_masked')
      AND region = %s AND order_id = %s
"""


def snapshot(row):
    number, area, state = row
    return SourceRecord(ASSET, SHOP, f"{area}.{number}", {"state": state})


def only(choices):
    (choice,) = choices
    return choice


def selection(db):
    def load(query):
        area, number = query.record_id.split(".")
        with db.cursor() as cursor:
            cursor.execute(QUERY, (area, int(number)))
            return tuple(snapshot(row) for row in cursor.fetchall())

    return RecordSelection(load, only)


def status_reader(db, *, task_id="status-check"):
    """One host-issued application grant under a separately provisioned database role."""
    principal = Principal("E101", "support-assistant", SHOP, ("orders",))
    task = TaskContext(task_id, PURPOSE, SHOP, "east.1", principal.user_id, "one-session")
    grants = GrantStore()
    grant = Grant(
        grant_id=task_id,
        tenant_id=SHOP,
        purpose=PURPOSE,
        resources=(record_resource(ASSET, task.ticket_ref),),
        fields=FIELDS,
        actions=("read_record",),
        recipients=(),
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        subject_user_id=principal.user_id,
        subject_agent_id=principal.agent_id,
        task_id=task.task_id,
        session_id=task.session_id,
    )
    grants.issue(grant)

    return RecordReadPEP(
        principal,
        task,
        grants,
        grant.grant_id,
        source=ASSET,
        purpose=PURPOSE,
        allowed_fields=FIELDS,
        fetch=selection(db),
    )
