"""Temporary stores exercise directory access and competing administrator writes."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace

import pytest
from test_approval_state import (
    CUSTOMER,
    OWNER,
    REVIEWER,
    decide,
    delegate,
    execute,
    read,
    report,
    state,
)

from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.store import Store
from agentshield_lab.platform.subject_review import (
    StaleSubjectError,
    apply_subject,
    inspect_subject,
    list_subjects,
    preview_subject,
)

ADMIN = Identity("alpha", "first", ("admin",))
SECOND = Identity("alpha", "second", ("admin",))
TARGET = "研发/subject@example.invalid"
CHANGE = {"subject": TARGET, "roles": ["analyst"], "active": True, "expected_revision": 1}
PRIVATE = {"salt": "private-salt", "password_hash": "private-hash", "mfa": "private-mfa"}
EMPTY = {"bound_grants": 0, "pending_requests": 0, "approved_requests": 0, "signed_approvals": 0}


def _put(db, name, roles, tenant="alpha", **extra):
    row = {"id": name, "roles": roles, "active": True, **extra}
    Store.put(db, tenant, "subject", name, row)


@pytest.fixture
def control(tmp_path):
    store = Store(tmp_path)
    with store.connect(write=True) as db:
        _put(db, ADMIN.subject, ["admin"])
        _put(db, SECOND.subject, ["admin"])
        _put(db, TARGET, ["requester"], **PRIVATE)
        _put(db, TARGET, ["approver"], "beta")
        _put(db, "elsewhere", ["analyst"], "beta")
    return SimpleNamespace(store=store)


def _snapshot(control):
    with control.store.connect() as db:
        return (
            [tuple(r) for r in db.execute("SELECT * FROM records ORDER BY rowid")],
            [dict(r) for r in db.execute("SELECT * FROM audit ORDER BY seq")],
        )


def test_exact_directory_read_beyond_latest_page_and_tenant_scoped_create(control):
    rows = list_subjects(control, ADMIN)
    assert {r["id"] for r in rows} == {ADMIN.subject, SECOND.subject, TARGET}
    assert all(set(row) == {"id", "revision", "roles", "active"} for row in rows)
    with control.store.connect(write=True) as db:
        for i in range(101):
            _put(db, f"user-{i}", ["analyst"])
    page = list_subjects(control, ADMIN)
    assert len(page) == 100 and TARGET not in {r["id"] for r in page}
    assert inspect_subject(control, ADMIN, TARGET) == {
        "subject": TARGET,
        "revision": 1,
        "roles": ["requester"],
        "active": True,
    }

    missing = {"revision": 0, "active": False, "roles": []}
    assert inspect_subject(control, ADMIN, "elsewhere") == {"subject": "elsewhere", **missing}
    create = CHANGE | {"subject": "elsewhere", "expected_revision": 0, "active": False}
    preview = preview_subject(control, ADMIN, create)
    assert preview["before"] == missing and preview["impact"] == EMPTY
    assert preview["revision"] == 0 and preview["changed"]
    apply_subject(control, ADMIN, create)
    with control.store.connect() as db:
        assert Store.get(db, "alpha", "subject", "elsewhere") == {
            "id": "elsewhere",
            "roles": ["analyst"],
            "active": False,
            "revision": 1,
        }
        assert Store.get(db, "beta", "subject", "elsewhere")["active"] is True
    for operation in (preview_subject, apply_subject):
        with pytest.raises(StaleSubjectError):
            operation(control, ADMIN, create)


def test_read_only_preview_and_audited_update_preserve_private_fields(control):
    before = _snapshot(control)
    change = CHANGE | {"active": False}
    preview = preview_subject(control, ADMIN, change)
    assert preview == {
        "subject": TARGET,
        "revision": 1,
        "roles": ["analyst"],
        "active": False,
        "before": {"revision": 1, "roles": ["requester"], "active": True},
        "added": ["analyst"],
        "removed": ["requester"],
        "changed": True,
        "as_of": pytest.approx(time.time(), abs=5, rel=0),
        "impact": EMPTY,
    }
    assert _snapshot(control) == before
    assert apply_subject(control, ADMIN, change) == {
        "subject": TARGET,
        "roles": ["analyst"],
        "active": False,
    }
    with control.store.connect() as db:
        assert Store.get(db, "alpha", "subject", TARGET) == {
            "id": TARGET,
            "roles": ["analyst"],
            "active": False,
            "revision": 2,
            **PRIVATE,
        }
        assert Store.get(db, "beta", "subject", TARGET)["roles"] == ["approver"]
    [audit] = _snapshot(control)[1]
    assert audit["tenant"] == "alpha" and audit["actor"] == ADMIN.subject
    assert audit["action"] == "identity.provision" and audit["target"] == TARGET
    detail = json.loads(audit["detail"])
    assert (
        detail["revision_checked"] and detail["previous_revision"] == 1 and detail["revision"] == 2
    )
    assert detail["previous_active"] and not detail["active"]
    assert detail["added"] == ["analyst"] and detail["removed"] == ["requester"]
    assert "private-" not in audit["detail"]


def test_legacy_request_and_unchanged_role_set_keep_their_contract(control):
    legacy = {"subject": TARGET, "roles": ["requester", "approver"]}
    with pytest.raises(ValueError):
        preview_subject(control, ADMIN, legacy | {"active": True})
    assert apply_subject(control, ADMIN, legacy) == {**legacy, "active": True}
    before = _snapshot(control)
    assert json.loads(before[1][0]["detail"])["revision_checked"] is False
    reordered = CHANGE | {"roles": ["approver", "requester"], "expected_revision": 2}
    assert preview_subject(control, ADMIN, reordered)["changed"] is False
    apply_subject(control, ADMIN, reordered)
    apply_subject(control, ADMIN, legacy)
    for operation in (preview_subject, apply_subject):
        with pytest.raises(StaleSubjectError):
            operation(control, ADMIN, reordered | {"expected_revision": 1})
    assert _snapshot(control) == before


@pytest.mark.parametrize("legacy", [{"requester": PRIVATE}, ["requester", "requester"]])
def test_legacy_role_containers_expose_only_the_effective_role_names(control, legacy):
    with control.store.connect(write=True) as db:
        _put(db, TARGET, legacy)
    visible = {"roles": ["requester"], "active": True, "revision": 2}
    assert {"id": TARGET, **visible} in list_subjects(control, ADMIN)
    assert inspect_subject(control, ADMIN, TARGET) == {"subject": TARGET, **visible}
    change = CHANGE | {"expected_revision": 2}
    preview = preview_subject(control, ADMIN, change)
    assert preview["before"] == visible and preview["removed"] == ["requester"]
    apply_subject(control, ADMIN, change)
    [audit] = _snapshot(control)[1]
    assert "private-" not in audit["detail"]


def test_binding_counts_include_older_records_and_exclude_wrong_scope_or_revision(control):
    future = time.time() + 600
    grant = {"owner": TARGET, "active": True, "subject_revision": 1, "expires": future}
    pending = {"requester": TARGET, "requester_revision": 1, "status": "pending", "expires": future}
    signed = {"approver": TARGET, "approver_revision": 1, "status": "approved", "expires": future}
    with control.store.connect(write=True) as db:
        for i in range(105):
            Store.put(db, "alpha", "grant", f"grant-{i}", grant)
            Store.put(db, "alpha", "approval", f"task-{i}", pending)
        for i, patch in enumerate(
            (
                {"owner": "other"},
                {"active": False},
                {"active": 1},
                {"expires": 0},
                {"expires": "later"},
                {"subject_revision": True},
                {"subject_revision": 0},
            )
        ):
            Store.put(db, "alpha", "grant", f"excluded-{i}", grant | patch)
        for i, row in enumerate(
            (
                pending | {"status": "approved"},
                signed,
                signed | {"status": "pending"},
                pending | {"requester_revision": True},
                pending | {"requester_revision": 0},
                pending | {"expires": 0},
                pending | {"status": "invalidated"},
                signed | {"approver_revision": 0},
                signed | {"status": "executed"},
                signed | {"status": "rejected"},
                signed | {"expires": 0},
            )
        ):
            Store.put(db, "alpha", "approval", f"review-{i}", row)
        Store.put(db, "beta", "approval", "foreign", pending)
        Store.put(db, "beta", "grant", "foreign", grant)
    assert preview_subject(control, ADMIN, CHANGE)["impact"] == {
        "bound_grants": 105,
        "pending_requests": 105,
        "approved_requests": 1,
        "signed_approvals": 1,
    }
    apply_subject(control, ADMIN, CHANGE)
    assert preview_subject(control, ADMIN, CHANGE | {"expected_revision": 2})["impact"] == EMPTY


def test_actual_report_bindings_separate_applicant_signer_and_closed_receipt(product):
    control = product[0].state.control
    agent = delegate(control, "support", {CUSTOMER: ["region"]})
    obj = read(control, agent, "query_customer", CUSTOMER, ["region"])
    pending, approved, closed = [report(control, agent, obj) for _ in range(3)]
    decide(control, approved)
    decide(control, closed)
    receipt = execute(control, closed)
    owner = CHANGE | {"subject": OWNER.subject, "roles": ["admin", "requester"]}
    reviewer = CHANGE | {"subject": REVIEWER.subject, "roles": ["approver"]}
    assert preview_subject(control, OWNER, owner)["impact"] == {
        **EMPTY,
        "bound_grants": 1,
        "pending_requests": 1,
        "approved_requests": 1,
    }
    assert preview_subject(control, OWNER, reviewer)["impact"] == {**EMPTY, "signed_approvals": 1}
    apply_subject(control, OWNER, reviewer)
    assert state(control, approved, OWNER)["reason"] == "approver_changed"
    assert state(control, pending, OWNER)["reason"] == "current"
    apply_subject(control, OWNER, owner)
    assert state(control, pending, OWNER)["reason"] == "requester_changed"
    with control.store.connect() as db, pytest.raises(PermissionError):
        control.active_grant(db, agent, agent.grant)
    assert execute(control, closed) == receipt


@pytest.mark.parametrize(("name", "revision"), [(TARGET, 1), ("new", 0)])
def test_only_one_admin_can_commit_after_two_matching_previews(control, name, revision):
    ready = Barrier(2, timeout=10)

    def edit(admin, role):
        change = CHANGE | {"subject": name, "roles": [role], "expected_revision": revision}
        assert preview_subject(control, admin, change)["changed"]
        ready.wait()
        try:
            return admin.subject, apply_subject(control, admin, change)
        except StaleSubjectError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(edit, (ADMIN, SECOND), ("analyst", "approver")))
    [(winner, saved)] = [result for result in results if result is not None]
    assert inspect_subject(control, ADMIN, name) == {**saved, "revision": revision + 1}
    [audit] = _snapshot(control)[1]
    assert audit["actor"] == winner and audit["target"] == name


def test_stale_unprivileged_and_delegated_callers_cannot_read_or_change_subjects(control):
    with control.store.connect(write=True) as db:
        _put(db, ADMIN.subject, ["admin"], active=False)
        _put(db, SECOND.subject, ["analyst"])
        _put(db, "current", ["admin"])
    current = replace(ADMIN, subject="current")
    before = _snapshot(control)
    for caller in (
        ADMIN,
        SECOND,
        replace(current, tenant="beta"),
        replace(current, roles=("analyst",)),
        replace(current, agent="agent", grant="grant", grant_revision=1),
        replace(current, grant="grant"),
    ):
        with pytest.raises(PermissionError):
            list_subjects(control, caller)
        with pytest.raises(PermissionError):
            inspect_subject(control, caller, TARGET)
        for operation in (preview_subject, apply_subject):
            with pytest.raises(PermissionError):
                operation(control, caller, CHANGE)
    assert _snapshot(control) == before


@pytest.mark.parametrize("patch", [{"roles": ["analyst"]}, {"roles": ["admin"], "active": False}])
def test_admin_cannot_disable_or_demote_self_even_with_another_admin(control, patch):
    payload = CHANGE | {"subject": ADMIN.subject} | patch
    before = _snapshot(control)
    for operation in (preview_subject, apply_subject):
        with pytest.raises(PermissionError):
            operation(control, ADMIN, payload)
    with pytest.raises(PermissionError):
        apply_subject(control, ADMIN, {"subject": ADMIN.subject, **patch})
    assert _snapshot(control) == before


@pytest.mark.parametrize("subject", [None, "", " ", " a", "a ", "a\x00b", "a\nb", "a" * 201, []])
def test_invalid_identifiers_do_not_select_or_create_an_alias(control, subject):
    with pytest.raises(ValueError):
        inspect_subject(control, ADMIN, subject)
    for operation in (preview_subject, apply_subject):
        with pytest.raises(ValueError):
            operation(control, ADMIN, CHANGE | {"subject": subject})


def test_strict_payload_validation_rejects_ambiguous_or_extra_fields(control):
    before = _snapshot(control)
    invalid = [
        None,
        [],
        {},
        {"subject": TARGET},
        {"roles": ["admin"]},
        {k: v for k, v in CHANGE.items() if k != "active"},
        CHANGE | {"tenant": "beta"},
        CHANGE | {"password_hash": "replacement"},
    ]
    for key, values in {
        "roles": [None, [], "admin", [True], [[]], ["unknown"], ["admin", "admin"], {"admin": 1}],
        "active": [None, 1, "true", []],
        "expected_revision": [None, False, True, "1", 1.0, -1, []],
    }.items():
        invalid.extend(CHANGE | {key: value} for value in values)
    for operation in (preview_subject, apply_subject):
        for payload in invalid:
            with pytest.raises(ValueError) as failure:
                operation(control, ADMIN, payload)
            assert not isinstance(failure.value, StaleSubjectError)
    assert _snapshot(control) == before


def test_audit_failure_rolls_back_the_change(control, monkeypatch):
    def fail(*args):
        raise RuntimeError("audit unavailable")

    before = _snapshot(control)
    monkeypatch.setattr(Store, "audit", fail)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        apply_subject(control, ADMIN, CHANGE)
    assert _snapshot(control) == before
