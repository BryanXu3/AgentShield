"""A console hint must never stand in for a live approval or execution decision."""

import json
import sqlite3
import time
from contextlib import closing
from copy import deepcopy

import pytest
from test_approval_state import (
    ANALYST,
    CUSTOMER,
    LOGS,
    OWNER,
    REVIEWER,
    decide,
    delegate,
    execute,
    read,
    report,
    update,
)
from test_platform_case_versions import case
from test_platform_control import header

from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.store import Store
from agentshield_lab.platform.worklist import build_worklist

EMPTY = dict(review=0, execute=0, investigate=0, waiting=0, blocked=0, receipt=0)


def project(control, viewer, now=None):
    return build_worklist(control.snapshot(viewer), now=time.time() if now is None else now)


def item(kind, row):
    return {"kind": kind, "id": row["id"]}


def test_real_report_projection_is_read_only_and_replay_is_only_a_receipt(product):
    app, _, tokens = product
    control = app.state.control
    control.provision(OWNER, "reviewer", ["approver"])
    reviewer = app.state.identity.authenticate(tokens["reviewer"])
    agent = delegate(control, "support", {CUSTOMER: ["region"]})
    obj = read(control, agent, "query_customer", CUSTOMER, ["region"])
    request = report(control, agent, obj)
    with closing(sqlite3.connect(control.store.path)) as db:
        version = db.execute("PRAGMA data_version").fetchone()
        snapshot = control.snapshot(reviewer)
        evidence = snapshot["approvals"][0]["review_state"]["evidence"]
        assert evidence["visibility"] == "summary" and evidence["content_hash"]
        original = deepcopy(snapshot)
        now = time.time()
        result = build_worklist(snapshot, now=now)
        assert result == {
            "schema": "console-work/1",
            "as_of": now,
            "counts": dict(sources=0, incidents=0, grants=1, pending=1),
            "buckets": EMPTY | {"review": 1},
            "items": [item("review", request)],
        }
        assert result == build_worklist(json.loads(json.dumps(snapshot)), now=now)
        assert snapshot == original
        assert project(control, OWNER)["items"] == [item("waiting", request)]
        assert project(control, ANALYST)["counts"]["pending"] == 1
        assert project(control, ANALYST)["items"] == []
        assert db.execute("PRAGMA data_version").fetchone() == version

    control.approve(reviewer, request["id"], request["binding"])
    assert project(control, reviewer)["items"] == []
    assert project(control, OWNER)["items"] == [item("execute", request)]
    receipt = execute(control, request)
    control.retire_resource(OWNER, CUSTOMER)
    view = project(control, OWNER, request["expires"] + 1)
    assert view["counts"]["grants"] == view["counts"]["pending"] == 0
    assert view["items"] == [item("receipt", request)]
    assert project(control, reviewer)["items"] == []
    assert execute(control, request) == receipt
    assert len(control.store.page("alpha", "delivery")) == 1
    update(control, "receipt", request["id"], binding="changed")
    assert project(control, OWNER)["items"] == []


def test_containment_uses_analysts_request_and_someone_elses_grant(product):
    app, client, _ = product
    control = app.state.control
    event, _, _ = case(product)
    agent = delegate(control, "support", {CUSTOMER: ["region"]})
    request = control.request_action(
        ANALYST,
        {"grant_id": agent.grant, "action": "revoke_grant", "incident_id": event["id"]},
    )
    for role in ("admin", "requester", "approver"):
        control.provision(OWNER, role, [role])
    admin = Identity("alpha", "admin", ("admin",))
    reviewer = Identity("alpha", "approver", ("approver",))
    other = Identity("alpha", "requester", ("requester",))
    assert project(control, admin)["counts"] == dict(sources=1, incidents=1, grants=1, pending=1)
    assert project(control, admin)["items"] == []
    assert project(control, reviewer)["items"] == [item("review", request)]
    assert project(control, other)["counts"] == dict(sources=1, incidents=0, grants=0, pending=0)
    assert project(control, other)["items"] == []
    assert project(control, ANALYST)["items"] == [
        item("investigate", event),
        item("waiting", request),
    ]
    decide(control, request)
    assert project(control, OWNER)["items"] == [item("investigate", event)]
    assert project(control, ANALYST)["items"] == [
        item("execute", request),
        item("investigate", event),
    ]
    execute(control, request, ANALYST)
    view = project(control, ANALYST)
    assert view["counts"] == dict(sources=1, incidents=0, grants=0, pending=0)
    assert view["items"] == [item("receipt", request)]
    token = app.state.identity.token(agent)
    assert client.get("/api/platform/snapshot", headers=header(token)).status_code == 403
    assert client.get("/api/platform/snapshot").status_code == 401
    other_auth = header(app.state.identity.token(other))
    assert client.get("/api/platform/audit", headers=other_auth).status_code == 403


def test_rejection_or_restoring_an_old_signer_cannot_revive_work(product):
    app, _, tokens = product
    control = app.state.control
    agent = delegate(control, "support", {CUSTOMER: ["region"]})
    obj = read(control, agent, "query_customer", CUSTOMER, ["region"])
    rejected, approved, pending = [report(control, agent, obj) for _ in range(3)]
    decide(control, rejected, False)
    decide(control, approved)
    control.provision(OWNER, REVIEWER.subject, ["approver"], active=False)
    with pytest.raises(PermissionError):
        app.state.identity.authenticate(tokens["reviewer"])
    control.provision(OWNER, REVIEWER.subject, list(REVIEWER.roles))
    assert project(control, OWNER)["items"] == [item("waiting", pending), item("blocked", approved)]
    control.narrow(OWNER, agent.grant, {"fields": ["region"]})
    with pytest.raises(PermissionError), control.store.connect() as db:
        control.active_grant(db, agent, agent.grant)
    for viewer in (OWNER, REVIEWER, ANALYST):
        view = project(control, viewer)
        assert view["counts"]["pending"] == 0 and view["counts"]["grants"] == 1
        assert view["buckets"] == EMPTY | {"blocked": 2}
        assert {entry["id"] for entry in view["items"]} == {pending["id"], approved["id"]}
    assert not control.store.page("alpha", "receipt")


def test_expired_event_removes_case_and_blocks_invalidated_report(product):
    control = product[0].state.control
    event, _, _ = case(product)
    agent = delegate(control, "investigation", {LOGS: ["event_id"]}, incident=event, owner=ANALYST)
    logs = read(control, agent, "query_events", LOGS, ["event_id"])
    request = report(control, agent, logs, owner=ANALYST)
    with control.store.connect(write=True) as db:
        db.execute("UPDATE events SET time=? WHERE tenant='alpha'", (time.time() - 172800,))
    assert control.expire_events(OWNER, 1)["invalidated_approvals"] == 1
    view = project(control, ANALYST)
    assert view["counts"] == dict(sources=1, incidents=0, grants=0, pending=0)
    assert view["items"] == [item("blocked", request)]


@pytest.fixture
def work(product):
    """Use real role-filtered records for a viewer with all six categories."""
    app, _, tokens = product
    control = app.state.control
    control.provision(OWNER, OWNER.subject, [*OWNER.roles, "approver"])
    viewer = app.state.identity.authenticate(tokens["operator"])
    control.provision(viewer, "colleague", ["requester"])
    colleague = Identity("alpha", "colleague", ("requester",))
    case(product)

    def submitter(person):
        agent = delegate(control, "support", {CUSTOMER: ["region"]}, owner=person)
        obj = read(control, agent, "query_customer", CUSTOMER, ["region"])
        return lambda: report(control, agent, obj, owner=person)

    submit = submitter(viewer)
    review = submitter(colleague)()
    ready, waiting, blocked, receipt = [submit() for _ in range(4)]
    decide(control, ready)
    decide(control, receipt)
    execute(control, receipt, viewer)
    update(control, "approval", blocked["id"], expires=1)
    snapshot = control.snapshot(viewer)
    rows = {row["id"]: row for row in snapshot["approvals"]}
    return snapshot, {
        "review": rows[review["id"]],
        "execute": rows[ready["id"]],
        "investigate": snapshot["incidents"][0],
        "waiting": rows[waiting["id"]],
        "blocked": rows[blocked["id"]],
        "receipt": rows[receipt["id"]],
    }


def test_snapshot_is_uncached_and_uses_current_principal_and_tenant(product, work):
    app, client, tokens = product
    control, identities = app.state.control, app.state.identity
    _, rows = work

    def fetch(token):
        start = time.time()
        response = client.get("/api/platform/snapshot", headers=header(token))
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store" and "etag" not in response.headers
        result = response.json()["worklist"]
        assert start <= result["as_of"] <= time.time()
        snapshot = control.snapshot(identities.authenticate(token))
        assert result == build_worklist(snapshot, now=result["as_of"])
        return result

    initial = fetch(tokens["operator"])
    assert initial["buckets"] == dict.fromkeys(EMPTY, 1)
    assert len(initial["items"]) == 6 and "remainder" not in initial
    assert fetch(tokens["reviewer"])["buckets"] == EMPTY | dict(review=2, investigate=1, blocked=1)
    colleague = identities.token(Identity("alpha", "colleague", ("requester",)))
    assert fetch(colleague)["items"] == [item("waiting", rows["review"])]
    control.provision(OWNER, "colleague", ["requester"], active=False)
    denied = client.get("/api/platform/snapshot", headers=header(colleague))
    assert denied.status_code == 401 and "worklist" not in denied.json()

    with control.store.connect(write=True) as db:
        account = {"id": OWNER.subject, "roles": list(OWNER.roles), "active": True}
        Store.put(db, "beta", "subject", OWNER.subject, account)
    foreign = fetch(identities.token(Identity("beta", OWNER.subject, OWNER.roles)))
    assert foreign["counts"] == dict(sources=0, incidents=0, grants=0, pending=0)
    assert foreign["buckets"] == EMPTY and foreign["items"] == [] and "remainder" not in foreign


def test_reserve_each_category_then_fill_by_deadline_severity_recency_and_id(work):
    snapshot, row = work
    now = time.time()
    reviews = [
        row["review"] | {"id": f"approval-{i:020d}", "expires": now + seconds}
        for i, seconds in enumerate((7, 5, 5, 1, 20, 10, 9))
    ]
    event = row["investigate"]
    older = event | {"id": "a" * 32, "severity": "high", "time": event["time"] - 2}
    newer = older | {"id": "b" * 32, "time": event["time"] - 1}
    snapshot["incidents"] = [event, older, newer]
    snapshot["approvals"].extend(reviews)
    view = build_worklist(snapshot, now=now)
    assert view["counts"]["pending"] == 9
    assert view["buckets"] == dict(
        review=8, execute=1, investigate=3, waiting=1, blocked=1, receipt=1
    )
    assert view["items"] == [
        item("review", reviews[3]),
        item("execute", row["execute"]),
        item("investigate", newer),
        item("waiting", row["waiting"]),
        item("blocked", row["blocked"]),
        item("receipt", row["receipt"]),
    ]
    assert view["remainder"] == [
        *(item("review", reviews[i]) for i in (1, 2, 0, 6, 5, 4)),
        item("review", row["review"]),
        item("investigate", older),
        item("investigate", event),
    ]
    combined = view["items"] + view["remainder"]
    assert len(combined) == len({link["id"] for link in combined}) == sum(view["buckets"].values())
    snapshot["approvals"].reverse()
    snapshot["incidents"].reverse()
    assert build_worklist(snapshot, now=now) == view
    snapshot["approvals"] = [*reviews, row["execute"], row["waiting"]]
    partial = build_worklist(snapshot, now=now)
    assert partial["items"] == [item("review", reviews[i]) for i in (3, 1, 2)] + view["items"][1:4]
    assert partial["remainder"] == [
        *(item("review", reviews[i]) for i in (0, 6, 5, 4)),
        item("investigate", older),
        item("investigate", event),
    ]
    snapshot["approvals"] = []
    assert build_worklist(snapshot, now=now)["items"] == [
        item("investigate", event) for event in (newer, older, event)
    ]


def test_seventh_link_is_filtered_and_rechecked_with_the_same_snapshot(product):
    app, client, tokens = product
    control = app.state.control
    person = Identity("alpha", "colleague", ("requester",))
    control.provision(OWNER, person.subject, list(person.roles))
    control.provision(OWNER, REVIEWER.subject, ["approver"])
    agent = delegate(control, "support", {CUSTOMER: ["region"]}, owner=person)
    obj = read(control, agent, "query_customer", CUSTOMER, ["region"])
    mine = [report(control, agent, obj, owner=person) for _ in range(7)]
    mine.sort(key=lambda row: (row["expires"], row["id"]))
    rejected = report(control, agent, obj, owner=person)
    decide(control, rejected, False)
    other = delegate(control, "support", {CUSTOMER: ["region"]})
    foreign = report(control, other, read(control, other, "query_customer", CUSTOMER, ["region"]))

    def fetch(token):
        response = client.get("/api/platform/snapshot", headers=header(token))
        assert response.status_code == 200
        return response.json()["worklist"]

    own = fetch(app.state.identity.token(person))
    assert own["items"] == [item("waiting", row) for row in mine[:6]]
    assert own["remainder"] == [item("waiting", mine[6])]
    reviewer = fetch(tokens["reviewer"])
    visible = sorted([*mine, foreign], key=lambda row: (row["expires"], row["id"]))
    assert reviewer["items"] + reviewer["remainder"] == [item("review", row) for row in visible]
    assert not any(row["content_hash"] in json.dumps(reviewer) for row in visible)
    assert rejected["id"] not in json.dumps(reviewer)

    snapshot = control.snapshot(person)
    expired = build_worklist(snapshot, now=mine[-1]["expires"])
    assert expired["counts"]["pending"] == 0
    assert expired["buckets"] == EMPTY | {"blocked": 7}
    assert expired["items"] + expired["remainder"] == [
        item("blocked", row) for row in sorted(mine, key=lambda row: row["id"])
    ]
    snapshot["approvals"].append({"id": mine[0]["id"]})
    reduced = build_worklist(snapshot, now=time.time())
    assert reduced["items"] == [item("waiting", row) for row in mine[1:]]
    assert "remainder" not in reduced


def test_exact_deadlines_version_binding_and_verified_evidence(work):
    snapshot, rows = work
    now = time.time()
    grants = {grant["id"]: grant for grant in snapshot["grants"]}
    for kind in ("review", "execute", "waiting"):
        original = rows[kind]
        grant = grants[original["grant_id"]]
        row = original | {"expires": now + 0.01}
        sample = snapshot | {"incidents": [], "approvals": [row]}
        assert build_worklist(sample, now=now)["items"] == [item(kind, row)]
        assert build_worklist(sample, now=row["expires"])["items"] == [item("blocked", row)]
        for change in (
            {"expires": now},
            {"expires": float("inf")},
            {"availability": "stale"},
            {"active": 1},
            {"revision": True},
            {"revision": grant["revision"] + 1},
        ):
            sample["grants"] = [grant | change]
            view = build_worklist(sample, now=now)
            assert view["counts"]["pending"] == 0
            assert view["items"] == [item("blocked", row)]
        for change in (
            {"grant_revision": True},
            {"participant_status": "requester_changed"},
            {"review_state": row["review_state"] | {"evidence": {"verified": 1}}},
        ):
            sample.update(grants=[grant], approvals=[row | change])
            assert build_worklist(sample, now=now)["items"] == [item("blocked", row)]
        sample.update(grants=[], approvals=[row])
        assert build_worklist(sample, now=now)["items"] == [item("blocked", row)]


def test_permissions_and_verified_flags_are_separate_from_visible_totals(work):
    snapshot, rows = work
    now = time.time()
    rows["review"]["review_state"]["can_review"] = 1
    rows["waiting"]["review_state"]["can_review"] = True
    rows["execute"]["review_state"]["can_execute"] = "true"
    rows["receipt"]["review_state"]["receipt"]["verified"] = 1
    rows["investigate"]["evidence_current"] = 1
    view = build_worklist(snapshot, now=now)
    assert view["counts"] == dict(sources=1, incidents=0, grants=2, pending=2)
    assert view["buckets"] == EMPTY | {"waiting": 1, "blocked": 1}
    rows["receipt"]["review_state"]["receipt"]["verified"] = True
    rows["receipt"]["review_state"]["can_query"] = False
    rows["review"]["review_state"]["status"] = "approved"
    rows["execute"]["review_state"].update(state="review", can_execute=True)
    view = build_worklist(snapshot, now=now)
    assert view["counts"]["pending"] == 1
    assert not any(view["buckets"][k] for k in ("receipt", "execute", "review"))


def test_malformed_or_duplicate_ids_are_neither_reflected_nor_selected(work):
    snapshot, rows = work
    now = time.time()
    hidden = "private-memo"
    snapshot["sources"].append({"id": snapshot["sources"][0]["id"]})
    snapshot["incidents"].extend([rows["investigate"], rows["investigate"] | {"id": hidden}])
    snapshot["approvals"].extend(
        [None, [], {"id": []}, rows["review"], rows["review"] | {"id": hidden}]
    )
    snapshot["grants"].append({"id": rows["execute"]["grant_id"]})
    rows["receipt"]["review_state"]["receipt"] = [hidden]
    view = build_worklist(snapshot, now=now)
    assert view["counts"] == dict(sources=0, incidents=0, grants=1, pending=0)
    assert view["buckets"] == EMPTY | {"blocked": 3}
    assert hidden not in json.dumps(view)


@pytest.mark.parametrize("bad", [None, -1, True, "secret", float("inf"), float("nan"), 10**400])
def test_invalid_clock_and_identity_are_rejected_without_echo(bad):
    with pytest.raises(ValueError, match="^Invalid worklist time$"):
        build_worklist({}, now=bad)
    identity = {"tenant": "alpha", "subject": "secret", "roles": [bad]}
    with pytest.raises(ValueError, match="^Invalid console identity$"):
        build_worklist({"identity": identity}, now=0)
