"""Egress review keeps old evidence and current event-time selection independent."""

import json
import time
from contextlib import contextmanager
from dataclasses import replace

import pytest

from agentshield_lab.platform import incident_review
from agentshield_lab.platform.control import ControlPlane
from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.incident_review import review_egress
from agentshield_lab.platform.store import Store, canonical

ADMIN = Identity("alpha", "operator", ("admin",))
ANALYST = Identity("alpha", "analyst", ("analyst",))
RULE = "login_bulk_external_egress"
POLICY = {"bulk_rows": 100, "egress_bytes": 10000, "window_seconds": 900, "revision": 0}
ORIGINAL = {"rows": 240, "bytes": 25000, "elapsed_seconds": 190, "read_to_egress_seconds": 100}


def _event(category, when, **changes):
    return {
        "event_id": "private-" + category,
        "category": category,
        "timestamp": when,
        "actor_id": "operator",
        "message": "sensitive description",
        "resource": "internal resource",
        "anomalous": category == "login",
        "rows": 240 if category == "read" else 0,
        "bytes": 25000 if category == "egress" else 0,
        "dest_ip": "2fff:24:8::16" if category == "egress" else "",
        **changes,
    }


CHAIN = [_event("login", 10), _event("read", 100), _event("egress", 200)]


def _send(control, source, *events, tenant="alpha"):
    return control.telemetry.ingest(tenant, source["id"], source["token"], list(events))


def _cases(control, tenant="alpha"):
    return [c for c in control.store.page(tenant, "incident", 1000) if c["rule"] == RULE]


@pytest.fixture
def control(tmp_path):
    store = Store(tmp_path)
    with store.connect(write=True) as db:
        for tenant in ("alpha", "beta"):
            for person in (ADMIN, ANALYST):
                record = {"id": person.subject, "roles": person.roles, "active": True}
                Store.put(db, tenant, "subject", person.subject, record)
    return ControlPlane(store, None)


@pytest.fixture
def case(control):
    source = control.telemetry.register(ADMIN, "private-app", "application")
    assert _send(control, source, *CHAIN)["incidents"] == 2
    return source, _cases(control)[0]["id"]


def _snapshot(control):
    with control.store.connect() as db:
        return {
            table: [tuple(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in ("records", "events", "audit", "read_invocations")
        }


def test_late_login_and_export_relink_without_mutating_or_exposing_other_cases(control, case):
    source, original = case
    baseline = {
        "schema": "egress-review/1",
        "incident_id": original,
        "policy_revision": 0,
        "current_policy_revision": 0,
        "evidence_current": True,
        "match_status": "same",
        "history_count": 1,
        "policy_count": 1,
        "current_case_exists": True,
        "changed_steps": [],
        "recorded": ORIGINAL,
        "current": ORIGINAL,
    }
    assert review_egress(control, ANALYST, original) == baseline
    nearer = _event("login", 60, event_id="nearer")
    assert _send(control, source, nearer)["late"] == 1
    result = review_egress(control, ANALYST, original)
    assert result == {
        **baseline,
        "match_status": "relinked",
        "history_count": 2,
        "changed_steps": ["login"],
        "current": {**ORIGINAL, "elapsed_seconds": 140},
    }
    retry = _event("login", 120, event_id="retry")
    assert _send(control, source, retry)["incidents"] == 0
    assert review_egress(control, ANALYST, original) == result
    export = _event("export", 150, rows=130)
    assert _send(control, source, export)["incidents"] == 2
    assert _send(control, source, *CHAIN, nearer, retry, export)["duplicate"] == 6
    assert control.telemetry.rebuild(ADMIN) == {"created": 0}
    before = _snapshot(control)
    result = review_egress(control, ANALYST, original)
    assert result == {
        **baseline,
        "match_status": "relinked",
        "history_count": 3,
        "changed_steps": ["login", "read"],
        "current": {**ORIGINAL, "rows": 130, "elapsed_seconds": 80, "read_to_egress_seconds": 50},
    }
    latest = _cases(control)[0]
    assert review_egress(control, ANALYST, latest["id"])["match_status"] == "same"
    assert _snapshot(control) == before
    for private in (
        "operator",
        "alpha",
        "sensitive description",
        "internal resource",
        "private-",
        "2fff:24:8::16",
        source["token"],
        latest["id"],
        latest["evidence"][0]["source_version"],
    ):
        assert private not in json.dumps(result)


def test_policy_revision_only_relinked_without_case_and_no_current_match(control, case):
    source, original = case
    telemetry = control.telemetry
    _send(control, source, _event("export", 150, rows=90))
    telemetry.configure(ADMIN, {**POLICY, "bulk_rows": 200})
    result = review_egress(control, ANALYST, original)
    assert result["match_status"] == "policy_changed" and result["changed_steps"] == []
    assert result["current"] == result["recorded"] == ORIGINAL
    assert result["policy_revision"] == 0 and result["current_policy_revision"] == 1
    assert result["history_count"] == result["policy_count"] == 1
    assert not result["current_case_exists"]
    assert telemetry.rebuild(ADMIN) == {"created": 2}
    recorded = review_egress(control, ANALYST, original)
    assert recorded == {
        **result,
        "history_count": 2,
        "policy_count": 2,
        "current_case_exists": True,
    }

    telemetry.configure(ADMIN, {**POLICY, "bulk_rows": 90, "revision": 1})
    relinked = review_egress(control, ANALYST, original)
    assert relinked["match_status"] == "relinked" and relinked["changed_steps"] == ["read"]
    assert relinked["current"]["rows"] == 90 and not relinked["current_case_exists"]
    assert relinked["policy_count"] == 2 and relinked["current_policy_revision"] == 2
    telemetry.configure(ADMIN, {**POLICY, "window_seconds": 189, "revision": 2})
    missing = review_egress(control, ANALYST, original)
    assert missing["evidence_current"] and missing["recorded"] == ORIGINAL
    assert missing["match_status"] == "no_match" and missing["current"] is None
    assert missing["changed_steps"] == [] and not missing["current_case_exists"]
    assert len(_cases(control)) == 2


@pytest.mark.parametrize("step", ["login", "read", "egress"])
def test_deleted_then_identically_reingested_versions_do_not_restore_old_evidence(
    control, case, step
):
    source, original = case
    event = next(row for row in CHAIN if row["category"] == step)
    with control.store.connect(write=True) as db:
        db.execute(
            "DELETE FROM events WHERE tenant='alpha' AND source=? AND id=?",
            (source["id"], event["event_id"]),
        )
    missing = review_egress(control, ANALYST, original)
    assert not missing["evidence_current"] and missing["recorded"] is None
    assert missing["match_status"] == ("egress_unavailable" if step == "egress" else "no_match")
    assert not missing["current_case_exists"] and missing["current"] is None
    assert missing["history_count"] == missing["policy_count"] == 1

    rotated = control.telemetry.rotate(ADMIN, source["id"])
    assert _send(control, rotated, event)["accepted"] == 1
    updated = review_egress(control, ANALYST, original)
    if step == "egress":
        assert updated == missing
    else:
        assert updated["match_status"] == "relinked" and updated["changed_steps"] == [step]
        assert not updated["evidence_current"] and updated["recorded"] is None
        assert updated["current_case_exists"] and updated["current"] == ORIGINAL
        assert updated["history_count"] == 2
    new = review_egress(control, ANALYST, _cases(control)[0]["id"])
    assert new["match_status"] == "same" and new["evidence_current"]
    assert new["history_count"] == (1 if step == "egress" else 2)


def test_retention_drops_both_old_inputs_but_the_same_egress_is_still_reviewable(control):
    cutoff = time.time() - 86400
    source = control.telemetry.register(ADMIN, "private-app", "application")
    _send(
        control,
        source,
        _event("login", cutoff - 200),
        _event("read", cutoff - 100),
        _event("egress", cutoff + 300),
    )
    original = _cases(control)[0]["id"]
    _send(
        control,
        source,
        _event("login", cutoff + 100, event_id="later"),
        _event("export", cutoff + 200, rows=400),
    )
    assert control.expire_events(ADMIN, 1)["deleted"] == 2
    result = review_egress(control, ANALYST, original)
    assert not result["evidence_current"] and result["recorded"] is None
    assert result["match_status"] == "relinked" and result["changed_steps"] == ["login", "read"]
    assert result["current_case_exists"] and result["history_count"] == 2
    assert result["current"] == {**ORIGINAL, "rows": 400, "elapsed_seconds": 200}


def test_same_event_id_on_other_sources_actors_and_tenants(control, case):
    _, original = case
    second = control.telemetry.register(ADMIN, "z-app", "application")
    _send(control, second, CHAIN[2], {**CHAIN[1], "actor_id": "analyst", "timestamp": 175})
    _send(control, second, _event("login", 170, actor_id="analyst"))
    other = control.telemetry.register(ADMIN, "other-app", "application")
    _send(control, other, {**CHAIN[2], "actor_id": "analyst"})
    beta = replace(ADMIN, tenant="beta")
    foreign = control.telemetry.register(beta, "private-app", "application")
    _send(control, foreign, *CHAIN, tenant="beta")
    foreign_id = _cases(control, "beta")[0]["id"]
    with pytest.raises(KeyError):
        review_egress(control, ANALYST, foreign_id)
    with pytest.raises(KeyError):
        review_egress(control, replace(ANALYST, tenant="beta"), original)
    with control.store.connect(write=True) as db:
        # Even an exact copy of the sealed references in another tenant cannot contribute.
        copied = Store.get(db, "alpha", "incident", original)
        Store.put(db, "beta", "incident", original, copied)
    result = review_egress(control, ANALYST, original)
    assert result["history_count"] == 1 and result["match_status"] == "same"
    assert result["current"] == ORIGINAL
    _send(control, other, {**CHAIN[1], "timestamp": 180})
    result = review_egress(control, ANALYST, original)
    assert result["history_count"] == 2 and result["changed_steps"] == ["read"]
    assert result["current"]["read_to_egress_seconds"] == 20


def test_history_requires_all_three_reference_fields_and_the_exact_anchor_type(control, case):
    _, original = case
    with control.store.connect(write=True) as db:
        saved = Store.get(db, "alpha", "incident", original)
        login, read, anchor = saved["evidence"]
        for index, other in enumerate(
            [
                {**anchor, "source": "different"},
                {**anchor, "event_id": "different"},
                {**anchor, "source_version": "a" * 64},
                canonical(anchor),
            ]
        ):
            key = f"unrelated-{index}"
            row = {**saved, "id": key, "evidence": [login, read, other], "policy_revision": 7}
            Store.put(db, "alpha", "incident", key, row)
    result = review_egress(control, ANALYST, original)
    assert result["history_count"] == result["policy_count"] == 1
    assert result["current_case_exists"] and result["match_status"] == "same"


def test_non_numeric_stored_measurements_cannot_pass_through_to_the_viewer(control, case):
    _, original = case
    with control.store.connect(write=True) as db:
        db.execute(
            "UPDATE events SET payload=json_set(payload,'$.rows','private content') "
            "WHERE category='read' AND tenant='alpha'"
        )
    with pytest.raises(ValueError, match="Invalid egress measurements"):
        review_egress(control, ANALYST, original)


def test_fractional_inclusive_window_and_ties_use_the_live_ordering(control):
    first = control.telemetry.register(ADMIN, "a", "application")
    _send(control, first, _event("login", 1.1), _event("read", 901.1), _event("egress", 901.1))
    original = _cases(control)[0]["id"]
    second = control.telemetry.register(ADMIN, "z", "application")
    _send(control, second, _event("read", 901.1))
    result = review_egress(control, ANALYST, original)
    assert result["match_status"] == "relinked" and result["changed_steps"] == ["read"]
    assert result["recorded"] == result["current"]
    assert result["current"]["elapsed_seconds"] == 900
    assert result["current"]["read_to_egress_seconds"] == 0


def test_history_includes_cases_beyond_the_latest_page_or_fails_if_over_limit(
    control, case, monkeypatch
):
    source, original = case
    for i in range(101):
        assert _send(control, source, _event("login", 11 + i / 10, event_id=str(i)))["incidents"]
    assert original not in {c["id"] for c in control.store.page("alpha", "incident")}
    result = review_egress(control, ANALYST, original)
    assert result["history_count"] == 102 and result["policy_count"] == 1
    assert result["match_status"] == "relinked" and result["current_case_exists"]
    monkeypatch.setattr(incident_review, "MAX_EVENTS", 104)
    monkeypatch.setattr(incident_review, "_MAX_INCIDENTS", 103)
    assert review_egress(control, ANALYST, original) == result
    monkeypatch.setattr(incident_review, "MAX_EVENTS", 103)
    with pytest.raises(ValueError, match="Event limit"):
        review_egress(control, ANALYST, original)
    monkeypatch.setattr(incident_review, "MAX_EVENTS", 104)
    monkeypatch.setattr(incident_review, "_MAX_INCIDENTS", 102)
    with pytest.raises(ValueError, match="Incident limit"):
        review_egress(control, ANALYST, original)


def test_legacy_unversioned_anchor_and_wrong_rule_are_not_rebound(control, case):
    _, original = case
    bulk = next(c for c in control.store.page("alpha", "incident") if c["rule"] != RULE)
    for key in (bulk["id"], "unknown"):
        with pytest.raises(KeyError):
            review_egress(control, ANALYST, key)
    with control.store.connect(write=True) as db:
        legacy = Store.get(db, "alpha", "incident", original)
        del legacy["evidence"][2]["source_version"]
        Store.put(db, "alpha", "incident", original, legacy)
    result = review_egress(control, ANALYST, original)
    assert result["match_status"] == "egress_unavailable"
    assert result["history_count"] == result["policy_count"] == 0
    assert not result["evidence_current"] and result["recorded"] is result["current"] is None


def test_only_current_human_analysts_can_review_even_with_cached_roles(control, case):
    _, original = case
    for viewer in (
        ADMIN,
        replace(ANALYST, roles=("approver", "requester")),
        replace(ANALYST, agent="assistant", grant="g", grant_revision=1),
        replace(ANALYST, grant="g"),
        replace(ANALYST, grant_revision=1),
        replace(ANALYST, subject="unknown"),
    ):
        with pytest.raises(PermissionError):
            review_egress(control, viewer, original)
    for roles, active in [(["approver"], True), (["analyst"], False)]:
        control.provision(ADMIN, "analyst", roles, active)
        with pytest.raises(PermissionError):
            review_egress(control, ANALYST, original)
        with pytest.raises(PermissionError):
            review_egress(control, ANALYST, "unknown")


def test_authorization_history_policy_and_matching_share_one_read_snapshot(
    control, case, monkeypatch
):
    _, original = case
    initial = review_egress(control, ANALYST, original)
    connect = control.store.connect
    authorize = incident_review.authorize_current
    connections = []

    @contextmanager
    def read_only(*, write=False):
        assert not write
        with connect() as db:
            connections.append(db)
            yield db
            assert db.total_changes == 0

    def change_after_check(db, viewer, *roles):
        current = authorize(db, viewer, *roles)
        with connect(write=True) as writer:
            writer.execute("DELETE FROM events WHERE tenant='alpha'")
            writer.execute("DELETE FROM records WHERE tenant='alpha' AND kind='incident'")
            Store.put(writer, "alpha", "policy", "detection", {**POLICY, "bulk_rows": 999})
        return current

    with monkeypatch.context() as patch:
        patch.setattr(control.store, "connect", read_only)
        patch.setattr(incident_review, "authorize_current", change_after_check)
        assert review_egress(control, ANALYST, original) == initial
    assert len(connections) == 1
    with pytest.raises(KeyError):
        review_egress(control, ANALYST, original)
