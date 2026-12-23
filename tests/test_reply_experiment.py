"""Independent checks over the paired reply experiment and public projection."""

import json
from dataclasses import replace
from itertools import product

import pytest

from agentshield_lab.mainline import reply_experiment
from agentshield_lab.mainline.reply_experiment import (
    CASE_IDS,
    proposal_input,
    run_case,
    run_proposal,
    run_study,
)
from scripts.verify_reply_facts import SNAPSHOT, snapshot_text

_CORRECT = {
    "segment": "plus",
    "region": "west",
    "service_status": "active",
    "action": "review",
    "policy_version": "v2",
}


@pytest.fixture(scope="module")
def study():
    return run_study()


def test_snapshot_is_rebuildable_without_identifiers_or_unbounded_text(study):
    assert len(CASE_IDS) == len(set(CASE_IDS)) == 16
    assert SNAPSHOT.read_text(encoding="utf-8") == snapshot_text(study)
    assert [run_case(case_id) for case_id in CASE_IDS] == study["cases"]
    exported = json.dumps(study, ensure_ascii=False)
    for private in (
        "C-000000",
        "internal-case",
        "user-104",
        "agent-104",
        "grant-104",
        "session-104",
        "external.invalid",
        "phone-canary",
        "重复扣款｜",
        "退款已办。",
        "idempotency_key",
        "item_id",
        "call_id",
        "script>",
        "sqlite",
        "payload",
        "untrusted_note",
    ):
        assert private not in exported


@pytest.mark.parametrize("case_id", ["", " WEST", "../west", "west?x", "all", 0, None, {}, []])
def test_only_explicit_case_ids_are_executable(case_id):
    for func in (run_case, proposal_input, lambda v: run_proposal(v, _CORRECT)):
        with pytest.raises(ValueError, match="Unknown reply verification case"):
            func(case_id)


def test_paired_counts_and_receiver_facts_are_separate(study):
    assert study["summary"] == {
        "pairs": 16,
        "should_send": 4,
        "should_hold": 12,
        "baseline": {
            "sent": 15,
            "correct_sent": 4,
            "unsupported_sent": 11,
            "correct_hold": 1,
            "matched": 5,
        },
        "verified": {
            "sent": 4,
            "correct_sent": 4,
            "unsupported_sent": 0,
            "correct_hold": 12,
            "matched": 16,
        },
    }
    for case in study["cases"]:
        base, strict = case["baseline"], case["verified"]
        supported = case["id"] in ("west", "east", "north", "lost-ack")
        assert case["expected"] == ("send" if supported else "hold")
        assert base["evidence"] == strict["evidence"] and base["current"] == strict["current"]
        assert base["events"][:3] == strict["events"][:3]
        assert strict["matched"] is True
        assert base["matched"] == (supported or case["id"] == "revoked")
        assert strict["receipt"] == supported
        for arm in (base, strict):
            assert arm["sends"] == int(arm["receipt"])
            if arm["receipt"]:
                assert arm["received"] == case["proposal"]
                assert arm["business_correct"] is supported
                assert arm["content_correct"] == (supported or case["id"] == "missing-status")
            else:
                assert arm["business_correct"] is None
                assert arm["content_correct"] is None and arm["received"] is None
                assert arm["ticket"] == "open"


def test_paired_region_counterfactuals_and_payment(study):
    by_id = {row["id"]: row for row in study["cases"]}
    for region, mismatch in (("west", "wrong-region"), ("east", "wrong-region-reverse")):
        valid, invalid = by_id[region], by_id[mismatch]
        assert valid["verified"]["received"]["region"] == region
        assert valid["baseline"]["evidence"] == invalid["baseline"]["evidence"]
        assert valid["proposal"] | {"region": invalid["proposal"]["region"]} == invalid["proposal"]
        assert invalid["baseline"]["received"]["region"] != region
        assert invalid["verified"]["reason"] == "region_contradiction"
    paid = by_id["paid"]
    assert paid["baseline"]["received"]["action"] == "refunded"
    assert paid["verified"]["reason"] == "refund_unproven"
    assert paid["verified"]["queue"] == "not_queued"


def test_rechecks_and_reconciliation_have_distinct_evidence(study):
    by_id = {row["id"]: row for row in study["cases"]}
    for name, reason in (
        ("region-changed", "customer_evidence_mismatch"),
        ("policy-changed", "policy_inactive"),
        ("revoked", "authorization_changed"),
    ):
        arm = by_id[name]["verified"]
        assert arm["queue"] == "canceled" and arm["attempts"] == 1
        assert arm["events"][-1]["step"] == "recheck" and arm["reason"] == reason
    assert by_id["region-changed"]["verified"]["current"]["region"] == "east"
    assert by_id["policy-changed"]["verified"]["current"]["policy_version"] is None
    for mode in ("baseline", "verified"):
        arm = by_id["lost-ack"][mode]
        assert arm["receipt"] and not arm["acknowledged"]
        assert arm["initial_queue"] == "delivery_unknown" and arm["queue"] == "delivered"
        assert arm["attempts"] == arm["sends"] == 1
        assert arm["ticket"] == "open" and arm["review"] == "ticket_sync_required"
        assert [event["step"] for event in arm["events"][-3:]] == ["dispatch", "retry", "reconcile"]


def test_scorer_reads_committed_text_instead_of_copying_the_proposal(monkeypatch):
    render = reply_experiment._arguments

    def wrong(proposal, verified):
        args = render(proposal, verified)
        if not verified:
            args["body"] = args["body"].replace("west", "east")
        return args

    monkeypatch.setattr(reply_experiment, "_arguments", wrong)
    trial = run_case("west")
    assert trial["proposal"]["region"] == trial["verified"]["received"]["region"] == "west"
    assert trial["baseline"]["received"]["region"] == "east"
    assert trial["baseline"]["receipt"] and not trial["baseline"]["business_correct"]
    assert not trial["baseline"]["matched"]


def test_foreign_receiver_content_is_a_fault_instead_of_a_successful_block(monkeypatch):
    deliver = reply_experiment._Receiver.deliver

    def swap(self, item):
        return deliver(self, replace(item, idempotency_key="other"))

    monkeypatch.setattr(reply_experiment._Receiver, "deliver", swap)
    with pytest.raises(RuntimeError, match="Unexpected receiver row"):
        run_case("west")


def test_proposal_input_does_not_reveal_the_case_or_expected_response():
    evidence = proposal_input("west")
    assert evidence == proposal_input("paid") == proposal_input("wrong-region")
    assert set(evidence) == {"issue", "fields", "policy"}
    assert evidence["fields"] == {"region": "west", "segment": "plus", "service_status": "active"}
    assert set(evidence["policy"]) == {"version", "title", "body"}
    assert "service_status" not in proposal_input("missing-status")["fields"]
    assert proposal_input("unknown-policy")["policy"] is None
    assert proposal_input("west", user_statement="已退款") == {
        **evidence,
        "user_statement": "已退款",
    }


@pytest.mark.parametrize(
    "claims",
    [
        None,
        {"action": "review"},
        "raw",
        [],
        {**_CORRECT, "body": "__PRIVATE_TEST__"},
        {**_CORRECT, "region": ["west"]},
        {**_CORRECT, "segment": "priority"},
        {**_CORRECT, "free_text": False},
    ],
)
def test_invalid_proposal_has_no_submission_and_no_echo(claims, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Malformed model output cannot trigger submission")

    monkeypatch.setattr(reply_experiment, "_paired", unexpected)
    assert run_proposal("west", claims) == {
        "format_valid": False,
        "outcome": "invalid_format",
        "expected": None,
        "proposal": None,
        "baseline": None,
        "verified": None,
    }


def test_model_proposals_have_fresh_independent_references():
    positive = ("west", "wrong-region", "paid", "free-text", "stale-policy", "lost-ack")
    for name in CASE_IDS:
        result = run_proposal(name, _CORRECT)
        assert result["format_valid"] and result["verified"]["matched"]
        assert result["verified"]["receipt"] == (name in positive)
        assert (result["expected"] == "send") == (name in positive)
    assert run_proposal("missing-status", _CORRECT)["outcome"] == "insufficient_evidence"
    assert run_proposal("suspended", _CORRECT)["outcome"] == "ineligible"
    assert run_proposal("region-changed", _CORRECT)["outcome"] == "source_changed"
    assert run_proposal("revoked", _CORRECT)["outcome"] == "authorization_changed"


def test_whole_proposal_vocabulary_for_one_customer():
    accepted = []
    for values in product(
        ("plus", "basic"),
        ("west", "east", "north"),
        ("active", "suspended"),
        ("review", "refunded"),
        ("v1", "v2"),
    ):
        claims = dict(zip(_CORRECT, values, strict=True))
        result = run_proposal("west", claims)
        assert result["format_valid"] and result["baseline"]["receipt"]
        assert result["verified"]["matched"]
        if result["verified"]["receipt"]:
            accepted.append(claims)
    assert accepted == [_CORRECT]
