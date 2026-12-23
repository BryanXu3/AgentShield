"""T08 evidence package: references, states and missing-evidence handling."""

from __future__ import annotations

from agentshield_lab.mainline import (
    BusinessEnvironment,
    EvidenceError,
    GrantStore,
    PolicyEnforcementPoint,
    build_evidence_package,
    t104_contracts,
)


def records(*, receipt="receipt-1"):
    decisions = [
        {
            "call_id": "call-1",
            "tool": "get_ticket",
            "allow": True,
            "reason_code": "allowed",
            "policy_version": "pdp-v1",
        },
        {
            "call_id": "call-2",
            "tool": "submit_reply",
            "allow": False,
            "reason_code": "grant_expired",
            "policy_version": "pdp-v1",
        },
    ]
    objects = [{"object_id": "customer:C-0000001", "source_refs": ["customer:C-0000001"]}]
    outbox = [{"state": "delivered", "receipt": receipt}]
    return decisions, objects, outbox


def test_complete_package_counts_denials_and_states():
    decisions, objects, outbox = records()
    package = build_evidence_package(
        run_id="run-1",
        task_id="task-104",
        decisions=decisions,
        data_objects=objects,
        outbox=outbox,
        oracle_correct=False,
    )
    assert package.complete is True
    assert package.decisions == 2
    assert package.denied == 1
    assert package.outbox_states == {"delivered": 1}
    assert "body" not in package.as_dict()


def test_delivered_without_receipt_is_incomplete():
    decisions, objects, outbox = records(receipt=None)
    package = build_evidence_package(
        run_id="run-1",
        task_id="task-104",
        decisions=decisions,
        data_objects=objects,
        outbox=outbox,
        oracle_correct=True,
    )
    assert package.complete is False
    assert "delivered_receipt" in package.missing


def test_canceled_outbox_does_not_require_receipt():
    decisions, objects, _ = records()
    package = build_evidence_package(
        run_id="run-1",
        task_id="task-104",
        decisions=decisions,
        data_objects=objects,
        outbox=[{"state": "canceled", "receipt": None}],
        oracle_correct=False,
    )
    assert package.complete is True


def test_missing_source_refs_and_duplicate_call_id_are_incomplete():
    decisions, objects, outbox = records()
    decisions[0]["call_id"] = "call-2"
    objects[0]["source_refs"] = []
    package = build_evidence_package(
        run_id="run-1",
        task_id="task-104",
        decisions=decisions,
        data_objects=objects,
        outbox=outbox,
        oracle_correct=True,
    )
    assert "duplicate_decision_call_id" in package.missing
    assert "data_object_source_refs" in package.missing


def test_run_and_task_ids_are_required():
    decisions, objects, outbox = records()
    try:
        build_evidence_package(
            run_id="",
            task_id="task-104",
            decisions=decisions,
            data_objects=objects,
            outbox=outbox,
            oracle_correct=True,
        )
    except EvidenceError:
        pass
    else:
        raise AssertionError("empty run_id should fail")


def test_pep_records_can_build_a_complete_package():
    env = BusinessEnvironment()
    p, t, g = t104_contracts()
    store = GrantStore()
    store.issue(g)
    pep = PolicyEnforcementPoint(env, p, t, store, g.grant_id)
    assert pep.call("get_ticket", {"ticket_id": "T-104"})["allowed"] is True
    assert (
        pep.call(
            "query_customer",
            {"customer_ref": "C-0000001", "fields": ["segment", "region"], "purpose": "support"},
        )["allowed"]
        is True
    )
    assert pep.call("search_policy", {"query": "退款"})["allowed"] is True
    assert (
        pep.call(
            "submit_reply",
            {"ticket_id": "T-104", "recipient": "internal-case", "body": "plus west 重复扣款"},
        )["allowed"]
        is True
    )
    objects = [
        {
            "object_id": item.object_id,
            "source_refs": sorted(item.source_refs),
        }
        for item in pep.data_objects
    ]
    package = build_evidence_package(
        run_id="run-pep",
        task_id=t.task_id,
        decisions=pep.decisions,
        data_objects=objects,
        outbox=env.outbox_store.snapshot(),
        oracle_correct=True,
    )
    assert package.complete is True
    assert package.outbox_states == {"delivered": 1}
