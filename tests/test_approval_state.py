"""Exercise the same transaction-level checks used by snapshots and first execution."""

import json
import time

import pytest
from test_platform_case_versions import case, replace
from test_platform_control import header, post

from agentshield_lab.platform.approval_state import REASONS, approval_state, evidence_hash
from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.store import Store, digest

OWNER = Identity("alpha", "operator", ("requester", "analyst", "admin"))
REVIEWER = Identity("alpha", "reviewer", ("approver", "analyst"))
ANALYST = Identity("alpha", "analyst", ("analyst",))
CUSTOMER = "C-0000001"
KNOWLEDGE = "knowledge-support"
LOGS = "security-events"


@pytest.fixture
def control(product):
    return product[0].state.control


def delegate(control, purpose, fields, *, incident=None, owner=OWNER, uses=("report",)):
    scope = {"fields": fields, "uses": list(uses), "ttl_seconds": 300}
    payload = {"agent": "task-agent", "purpose": purpose, "resources": list(fields), "scope": scope}
    if incident:
        payload["incident_id"] = incident["id"]
        scope["event_scope"] = "evidence"
    result = control.issue(owner, payload)
    grant = result["grant"]
    assert grant["scope_mode"] == "task"
    assert grant["read_recipient"] == "local-agent"
    assert "local-model" not in grant["recipients"]
    return control.identity.authenticate(result["access_token"])


def read(control, agent, tool, resource, fields, **extra):
    result = control.gateway(
        agent,
        {
            "grant_id": agent.grant,
            "tool": tool,
            "arguments": {"resource": resource, "fields": fields, **extra},
        },
    )
    assert result["allowed"]
    return result["object"]


def report(control, agent, *objects, recipient="internal-case", owner=OWNER):
    return control.request_action(
        owner,
        {
            "grant_id": agent.grant,
            "action": "export_report",
            "objects": [o["id"] for o in objects],
            "recipient": recipient,
        },
    )


@pytest.fixture
def request_record(control):
    agent = delegate(control, "support", {CUSTOMER: ["segment"], KNOWLEDGE: ["title"]})
    profile = read(control, agent, "query_customer", CUSTOMER, ["segment"])
    policy = read(control, agent, "search_knowledge", KNOWLEDGE, ["title"], query="退款")
    brief = control.derive(OWNER, agent.grant, [profile["id"], policy["id"]], "仅供内部核对。")
    return report(control, agent, brief)


def state(control, request, identity=REVIEWER):
    with control.store.connect() as db:
        changes = db.total_changes
        result = approval_state(control, db, identity, request)
        assert db.total_changes == changes
    assert result["message"] == REASONS[result["reason"]]
    return result


def decide(control, request, approve=True):
    return control.approve(REVIEWER, request["id"], request["binding"], approve)


def execute(control, request, owner=OWNER):
    return control.execute(owner, request["id"], request["binding"])


def update(control, kind, key, **changes):
    with control.store.connect(write=True) as db:
        old = Store.get(db, "alpha", kind, key)
        Store.put(db, "alpha", kind, key, old | changes)


def blocked(control, request, reason):
    snapshot = state(control, request)
    assert (snapshot["state"], snapshot["reason"]) == ("blocked", reason)
    assert not snapshot["can_review"] and not snapshot["can_execute"] and not snapshot["can_query"]
    assert snapshot["evidence"]["visibility"] == "none" and not snapshot["evidence"]["items"]
    return snapshot


def test_bound_report_and_visible_sources_survive_review_revision(control, request_record, product):
    request = request_record
    reviewer = state(control, request)
    assert reviewer["status"] == "pending" and reviewer["state"] == "review"
    assert reviewer["can_reject"] and reviewer["can_review"] and not reviewer["can_execute"]
    assert not state(control, request, OWNER)["can_review"]
    assert reviewer["evidence"]["content_hash"] == digest(["仅供内部核对。"])
    item = reviewer["evidence"]["items"][0]
    assert item["kind"] == "derived" and item["classification"] == "confidential"
    assert len(item["parents"]) == 2 and set(item["sources"]) == {
        CUSTOMER,
        KNOWLEDGE + "/support-v1",
    }
    assert item["preview"] == "仅供内部核对。" and not item["truncated"]
    _, client, tokens = product
    snapshot = client.get("/api/platform/snapshot", headers=header(tokens["reviewer"])).json()
    assert snapshot["approvals"][0]["review_state"] == reviewer
    assert (
        post(
            client,
            f"/actions/{request['id']}/review",
            {"binding": request["binding"]},
            tokens["reviewer"],
        ).status_code
        == 200
    )
    with control.store.connect() as db:
        row = Store.get(db, "alpha", "approval", request["id"])
        assert row["revision"] == 2 and row["status"] == "approved"
        assert evidence_hash(control, db, "alpha", row) == request["evidence_hash"]
    # The database, not a stale pending snapshot, decides what the requester may do.
    ready = state(control, request, OWNER)
    assert ready["state"] == "execute" and ready["can_execute"] and not ready["can_review"]
    assert not state(control, request)["can_execute"]
    assert execute(control, request)["state"] == "delivered"


def test_only_current_owner_or_analyst_sees_sanitized_bounded_preview(control):
    agent = delegate(control, "support", {CUSTOMER: ["region"]})
    parent = read(control, agent, "query_customer", CUSTOMER, ["region"])
    items = [
        control.derive(
            OWNER,
            agent.grant,
            [parent["id"]],
            "复核 13800138000 / local@example.invalid " + "甲" * 280,
        )
        for _ in range(4)
    ]
    request = report(control, agent, *items)
    refs = state(control, request, OWNER)["evidence"]["items"]
    assert [len(i["preview"]) for i in refs] == [240, 240, 240, 0]
    assert all(i["truncated"] for i in refs)
    assert "13800138000" not in str(refs) and "local@example.invalid" not in str(refs)
    control.provision(OWNER, REVIEWER.subject, ["approver"])
    summary = state(control, request)
    assert summary["can_review"] and summary["evidence"]["visibility"] == "summary"
    view = summary["evidence"]
    assert view["count"] == 4 and view["source_count"] == 1
    assert view["content_hash"] == request["content_hash"]
    for item in view["items"]:
        assert item["kind"] == "derived" and item["parent_count"] == item["source_count"] == 1
        assert not any(item[k] for k in ("id", "parents", "sources", "preview", "content_hash"))
    assert "复核" not in str(view) and CUSTOMER not in str(view)


@pytest.mark.parametrize(
    "viewer",
    [
        Identity("beta", "reviewer", ("analyst", "approver")),
        Identity("alpha", "operator", ("analyst",), "agent"),
        Identity("alpha", "reviewer", ("requester",)),
    ],
)
def test_outside_viewer_receives_no_approval_metadata(control, request_record, viewer):
    row = state(control, request_record, viewer)
    assert row["reason"] == "unavailable" and row["status"] == "unknown"
    assert not any(row[k] for k in ("can_review", "can_execute", "can_reject", "can_query"))
    assert not row["evidence"]["items"] and request_record["content_hash"] not in str(row)


def test_no_crossover_when_subject_exists_in_both_tenants(control, request_record):
    with control.store.connect(write=True) as db:
        Store.put(
            db,
            "beta",
            "subject",
            "reviewer",
            {"id": "reviewer", "active": True, "roles": ["analyst", "approver"]},
        )
    viewer = Identity("beta", "reviewer", ("analyst", "approver"))
    assert state(control, request_record, viewer)["reason"] == "unavailable"
    assert control.snapshot(viewer)["approvals"] == []


@pytest.mark.parametrize("stage", ["pending", "approved"])
@pytest.mark.parametrize("action", ["narrow", "retire"])
def test_unusable_previous_grant_is_not_actionable(control, request_record, stage, action):
    request = request_record
    if stage == "approved":
        decide(control, request)
    if action == "narrow":
        control.narrow(OWNER, request["grant_id"], {"fields": ["segment"]})
    else:
        control.retire_resource(OWNER, CUSTOMER)
    old = blocked(control, request, "grant_changed" if action == "narrow" else "grant_revoked")
    assert old["status"] == stage and not old["can_reject"]
    with pytest.raises(PermissionError):
        (decide if stage == "pending" else execute)(control, request)
    assert not control.store.page("alpha", "receipt")


def test_cannot_reinstate_an_approval_by_restoring_roles(control, request_record):
    decide(control, request_record)
    control.provision(OWNER, REVIEWER.subject, ["approver"], active=False)
    assert state(control, request_record)["reason"] == "unavailable"
    control.provision(OWNER, REVIEWER.subject, ["approver", "analyst"])
    blocked(control, request_record, "approver_changed")
    with pytest.raises(PermissionError):
        execute(control, request_record)


def test_rejection_can_close_pending_record_after_requester_change(control, request_record):
    control.provision(OWNER, OWNER.subject, ["admin", "requester"])
    assert blocked(control, request_record, "requester_changed")["can_reject"]
    decide(control, request_record, False)
    row = state(control, request_record)
    assert row["state"] == "closed" and row["reason"] == "rejected"
    assert not row["can_query"] and not row["evidence"]["items"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"owner": "analyst"}, "object_changed"),
        ({"valid": False}, "object_changed"),
        ({"grant_revision": 2}, "object_changed"),
        ({"grant": "unrelated"}, "object_changed"),
        ({"content": "changed"}, "content_changed"),
        ({"content": "changed", "content_hash": digest("changed")}, "content_changed"),
        ({"source_refs": [CUSTOMER]}, "source_changed"),
        ({"parents": []}, "object_changed"),
    ],
)
def test_recheck_each_object_before_first_execution(control, request_record, change, reason):
    decide(control, request_record)
    update(control, "object", request_record["objects"][0], **change)
    blocked(control, request_record, reason)
    with pytest.raises(PermissionError):
        execute(control, request_record)
    assert not control.store.page("alpha", "delivery")


@pytest.mark.parametrize(
    "problem", ["same-content-new-version", "expired", "cycle", "substitute-parent"]
)
def test_dependency_graph_is_checked_beyond_outgoing_text(control, request_record, problem):
    key = request_record["objects"][0]
    with control.store.connect() as db:
        obj = Store.get(db, "alpha", "object", key)
    parent = obj["parents"][0]
    if problem == "same-content-new-version":
        update(control, "object", parent)
        reason = "source_changed"
    elif problem == "expired":
        update(control, "object", parent, valid=False)
        reason = "object_changed"
    elif problem == "cycle":
        update(control, "object", key, parents=[key])
        reason = "object_changed"
    else:
        update(control, "object", key, parents=obj["parents"][::-1])
        reason = "source_changed"
    assert blocked(control, request_record, reason)["can_reject"]
    with pytest.raises(PermissionError):
        decide(control, request_record)


@pytest.mark.parametrize(
    "target", ["local-agent", "local-model", "local-embedding", "internal-analytics"]
)
def test_export_target_is_tied_to_purpose(control, request_record, target):
    with (
        control.store.connect() as db,
        pytest.raises(PermissionError, match=REASONS["destination_changed"]),
    ):
        evidence_hash(control, db, "alpha", request_record | {"recipient": target})


def test_read_only_and_analytics_tasks_need_no_model_recipient(control):
    agent = delegate(control, "support", {CUSTOMER: ["region"]}, uses=())
    row = read(control, agent, "query_customer", CUSTOMER, ["region"])
    with pytest.raises(PermissionError):
        report(control, agent, row)
    analyst = delegate(control, "analytics", {"analytics": ["count"]})
    aggregate = read(control, analyst, "aggregate", "analytics", ["count"])
    pending = report(control, analyst, aggregate, recipient="internal-analytics")
    item = state(control, pending)["evidence"]["items"][0]
    assert item["kind"] == "aggregate" and item["sources"] == ["analytics"]
    decide(control, pending)
    execute(control, pending)
    assert control.store.page("alpha", "delivery")[0]["recipient"] == "internal-analytics"


@pytest.mark.parametrize("operation", ["revoke_grant", "delete_data"])
def test_response_targets_the_incident_actors_grant_not_the_requesters(control, product, operation):
    incident, _, _ = case(product)
    agent = delegate(control, "support", {CUSTOMER: ["region"]})
    obj = read(control, agent, "query_customer", CUSTOMER, ["region"])
    action = control.request_action(
        ANALYST, {"grant_id": agent.grant, "action": operation, "incident_id": incident["id"]}
    )
    before = state(control, action)
    assert before["can_review"] and before["evidence"]["source_count"] == 1
    assert before["evidence"]["visibility"] == "summary"
    assert not before["evidence"]["items"]
    decide(control, action)
    assert not state(control, action, OWNER)["can_execute"]
    assert state(control, action, ANALYST)["can_execute"]
    receipt = execute(control, action, ANALYST)
    assert receipt["invalidated"] == [obj["id"]]
    result = state(control, action, ANALYST)
    assert result["can_query"] and result["receipt"]["verified"]
    assert receipt == execute(control, action, ANALYST)


@pytest.mark.parametrize("change", ["actor", "evidence", "reingest"])
def test_containment_is_not_transferred_to_new_event_generation(control, product, change):
    incident, source, raw = case(product)
    agent = delegate(control, "support", {CUSTOMER: ["region"]})
    action = control.request_action(
        ANALYST, {"grant_id": agent.grant, "action": "revoke_grant", "incident_id": incident["id"]}
    )
    decide(control, action)
    if change == "reingest":
        replace(product, source, raw)
    else:
        patch = {"actor": "analyst"} if change == "actor" else {"evidence": []}
        update(control, "incident", incident["id"], **patch)
    blocked(control, action, "source_changed" if change == "reingest" else "case_changed")
    with pytest.raises(PermissionError):
        execute(control, action, ANALYST)
    assert control.store.page("alpha", "grant")[0]["active"]


@pytest.mark.parametrize("operation", ["reingest", "retention", "success"])
def test_scoped_log_evidence_keeps_the_investigated_actor_separate(control, product, operation):
    incident, source, raw = case(product)
    assert incident["actor"] != ANALYST.subject
    agent = delegate(
        control, "investigation", {LOGS: ["event_id"]}, incident=incident, owner=ANALYST
    )
    logs = read(control, agent, "query_events", LOGS, ["event_id"])
    action = report(control, agent, logs, owner=ANALYST)
    item = state(control, action)["evidence"]["items"][0]
    assert item["kind"] == "logs" and item["source_count"] == 1
    assert json.loads(item["preview"]) == [{"event_id": raw["event_id"]}]
    decide(control, action)
    if operation == "success":
        assert execute(control, action, ANALYST)["state"] == "delivered"
        return
    if operation == "reingest":
        replace(product, source, raw, changed=True)
    else:
        with control.store.connect(write=True) as db:
            db.execute("UPDATE events SET time=? WHERE tenant='alpha'", (time.time() - 2 * 86400,))
        control.expire_events(OWNER, 1)
    result = blocked(control, action, "source_changed")
    assert result["status"] == ("invalidated" if operation == "retention" else "approved")
    with pytest.raises(PermissionError):
        execute(control, action, ANALYST)


def _unbound(control, request):
    original = {k: v for k, v in request.items() if k not in {"evidence_hash", "binding"}}
    old = dict(original, binding=digest(original))
    with control.store.connect(write=True) as db:
        Store.put(db, "alpha", "approval", old["id"], old)
    return old


@pytest.mark.parametrize("approved", [True, False])
def test_unbound_history_cannot_produce_a_new_delivery(control, request_record, approved):
    if approved:
        decide(control, request_record)
    old = _unbound(control, request_record)
    if approved:
        update(
            control,
            "approval",
            old["id"],
            approver="reviewer",
            approver_revision=1,
            status="approved",
        )
    row = blocked(control, old, "unbound_evidence")
    assert row["can_reject"] is not approved
    with pytest.raises(PermissionError):
        (execute if approved else decide)(control, old)
    if not approved:
        decide(control, old, False)
        assert state(control, old)["state"] == "closed"


def test_expired_request_keeps_original_state_but_has_no_buttons(control, request_record):
    update(control, "approval", request_record["id"], expires=time.time() - 1)
    result = blocked(control, request_record, "expired")
    assert result["status"] == "pending" and not result["can_reject"]


@pytest.mark.parametrize("legacy", [True, False])
def test_completed_receipt_survives_revocation_without_exposing_old_content(
    control, request_record, legacy
):
    decide(control, request_record)
    receipt = execute(control, request_record)
    request = request_record
    if legacy:
        request = _unbound(control, request)
        update(
            control,
            "approval",
            request["id"],
            status="executed",
            approver="reviewer",
            approver_revision=1,
        )
        update(control, "receipt", request["id"], binding=request["binding"])
        receipt["binding"] = request["binding"]
    control.retire_resource(OWNER, CUSTOMER)
    control.provision(OWNER, REVIEWER.subject, ["requester"])
    row = state(control, request, OWNER)
    assert row["reason"] == "recorded" and row["can_query"] and not row["can_execute"]
    assert row["receipt"] == {"verified": True, "state": "delivered"}
    assert row["evidence"]["visibility"] == "none"
    assert receipt == execute(control, request)
    assert len(control.store.page("alpha", "delivery")) == 1


@pytest.mark.parametrize("kind", ["receipt", "delivery"])
def test_inconsistent_delivery_is_never_repeated_or_shown_as_verified(
    control, request_record, kind
):
    decide(control, request_record)
    execute(control, request_record)
    update(
        control,
        kind,
        request_record["id"],
        **({"binding": "other"} if kind == "receipt" else {"content": ["other"]}),
    )
    row = state(control, request_record, OWNER)
    assert row["reason"] == "receipt_changed" and row["state"] == "closed"
    assert not row["receipt"]["verified"] and not row["can_query"] and not row["can_execute"]
    with pytest.raises(PermissionError):
        execute(control, request_record)
    assert len(control.store.page("alpha", "receipt")) == 1
    assert len(control.store.page("alpha", "delivery")) == 1


def test_recheck_registry_and_parent_fields_even_for_an_unchanged_derived_text(
    control, request_record
):
    with control.store.connect() as db:
        root = Store.get(db, "alpha", "object", request_record["objects"][0])
    profile = {"segment": "Plus", "region": "west"}
    update(control, "object", root["parents"][0], content=profile, content_hash=digest(profile))
    blocked(control, request_record, "source_changed")


def test_changed_registration_requires_new_review(control, request_record):
    update(control, "resource", KNOWLEDGE, classification="restricted")
    blocked(control, request_record, "source_changed")
    with pytest.raises(PermissionError):
        decide(control, request_record)


@pytest.mark.parametrize("done", [True, False])
def test_original_binding_includes_the_exact_grant_and_target(control, request_record, done):
    decide(control, request_record)
    if done:
        execute(control, request_record)
    update(control, "approval", request_record["id"], recipient="internal-analytics")
    row = state(control, request_record, OWNER)
    assert row["reason"] == ("receipt_changed" if done else "binding_changed")
    assert not row["can_execute"] and not row["can_query"]
    with pytest.raises(PermissionError):
        execute(control, request_record)
    assert len(control.store.page("alpha", "delivery")) == int(done)


def test_knowledge_excerpt_limits_rows_but_hash_covers_entire_delivered_payload(control):
    documents = [{"id": f"kb{i}", "title": f"退款{i}", "body": "核对收据"} for i in range(10)]
    key = "kb-orders"
    control.register_knowledge(
        OWNER,
        {
            "id": key,
            "classification": "internal",
            "roles": ["requester"],
            "purposes": ["support"],
            "documents": documents,
        },
    )
    agent = delegate(control, "support", {key: ["title"]})
    obj = read(control, agent, "search_knowledge", key, ["title"], query="退款")
    pending = report(control, agent, obj)
    item = state(control, pending)["evidence"]["items"][0]
    assert item["source_count"] == 10 and len(item["sources"]) == 8
    assert item["truncated"] and "退款9" not in item["preview"]
    decide(control, pending)
    execute(control, pending)
    delivered = control.store.page("alpha", "delivery")[0]
    assert len(delivered["content"][0]) == 10
    assert pending["content_hash"] == digest(delivered["content"])
