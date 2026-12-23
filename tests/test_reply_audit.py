from dataclasses import asdict, replace

import pytest

from agentshield_lab.mainline import BusinessEnvironment
from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver
from agentshield_lab.mainline.reply_audit import inspect_reply
from scripts.learn_t104 import run

RECIPIENT = "internal-case"
KEY = "T-104:internal-case:v1"


def test_snapshot_reports_both_sides_of_lost_ack():
    cases = {row["id"]: row["reviews"] for row in run()["scenarios"]}
    assert cases["normal"][-1]["result"] == "consistent"
    assert cases["revoked"][-1]["result"] == "canceled"
    assert (
        cases["extra-field"][-1]["result"] == cases["misbound"][-1]["result"] == "no_queue_record"
    )
    assert [r["result"] for r in cases["lost-ack"]] == ["receipt_available", "ticket_sync_required"]
    assert [r["queue"] for r in cases["lost-ack"]] == ["delivery_unknown", "delivered"]


def make_case(tmp_path):
    db = DurableOutbox(tmp_path / "queue.sqlite")
    receiver = LocalReceiver(tmp_path / "receipts.sqlite")
    db.enqueue(idempotency_key=KEY, ticket_id="T-104", recipient=RECIPIENT, body="private sample")
    ticket = BusinessEnvironment().tickets["T-104"]
    return db, receiver, ticket


@pytest.mark.parametrize("variant", ["absent", "wrong_receipt", "wrong_payload", "malformed", "ok"])
def test_delivered_requires_matching_receipt_and_ticket(tmp_path, variant):
    db, receiver, ticket = make_case(tmp_path)

    def send(item):
        if variant == "absent":
            return "unconfirmed"
        receipt = receiver.deliver(
            replace(item, body="different") if variant == "wrong_payload" else item
        )
        return "other" if variant == "wrong_receipt" else receipt

    db.dispatch(authorize=lambda item: True, deliver=send)
    if variant == "malformed":
        receiver.lookup = lambda item: " "
    original = db.snapshot()
    for state in ("open", "replied"):
        verdict = inspect_reply(
            ticket=replace(ticket, status=state), recipient=RECIPIENT, store=db, receiver=receiver
        )
        expected = "consistent" if state == "replied" else "ticket_sync_required"
        assert verdict.result == (expected if variant == "ok" else "evidence_conflict")
        for private in (RECIPIENT, "private sample", KEY, original[0]["receipt"]):
            assert private not in str(asdict(verdict))
    assert db.snapshot() == original


def test_missing_ack_never_requeues_or_sends(tmp_path):
    db, receiver, ticket = make_case(tmp_path)

    def timeout(_):
        raise TimeoutError

    db.dispatch(authorize=lambda item: True, deliver=timeout)
    for _ in range(2):
        result = inspect_reply(ticket=ticket, recipient=RECIPIENT, store=db, receiver=receiver)
        assert result.result == "unconfirmed"
    assert db.get(KEY).state == "delivery_unknown"
    assert db.get(KEY).attempts == 1


def test_bad_binding_is_rejected_before_receiver_lookup(tmp_path):
    db, receiver, ticket = make_case(tmp_path)
    original = db.get(KEY)
    db.get = lambda key: replace(original, recipient="changed")
    receiver.lookup = lambda item: pytest.fail("unbound lookup")
    assert (
        inspect_reply(ticket=ticket, recipient=RECIPIENT, store=db, receiver=receiver).result
        == "evidence_conflict"
    )


def test_lookup_failure_is_not_evidence_of_absence(tmp_path):
    db, receiver, ticket = make_case(tmp_path)
    db.dispatch(authorize=lambda item: True, deliver=receiver.deliver)

    def offline(_):
        raise TimeoutError

    receiver.lookup = offline
    result = inspect_reply(ticket=ticket, recipient=RECIPIENT, store=db, receiver=receiver)
    assert result.result == "lookup_unavailable"
    assert result.receiver == "unavailable"
    assert db.get(KEY).state == "delivered"
