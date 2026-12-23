"""Checks for recoverable ticket mirrors, independent of the original reply study."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver, connection
from agentshield_lab.mainline.receipt_recovery import SyncResult, TicketMirror, submit_fixture
from scripts import verify_receipt_recovery as study


@pytest.fixture
def lost(tmp_path):
    submit_fixture(tmp_path, fault="lost-ack")
    return TicketMirror(tmp_path)


def _row(path, table):
    with connection(path) as db:
        return [tuple(r) for r in db.execute(f"SELECT * FROM {table}")]


def test_recovers_a_committed_reply_without_any_submit_or_send(lost, monkeypatch):
    store = DurableOutbox(lost.queue)
    item = store.get(study.KEY)
    assert item.state == "delivery_unknown" and item.receipt is None
    assert item.last_error == "TimeoutError" and item.attempts == 1
    receipt = LocalReceiver(lost.sink).lookup(item)
    assert receipt and study._state(lost)["ticket"] == "open"
    before = study._artifacts(lost)

    def forbidden(*args, **kwargs):
        pytest.fail("Recovery must never dispatch a new message")

    monkeypatch.setattr(LocalReceiver, "deliver", forbidden)
    for method in ("enqueue", "claim", "dispatch"):
        monkeypatch.setattr(DurableOutbox, method, forbidden)
    assert lost.sync() == SyncResult("synced", "matched")
    assert TicketMirror(lost.path.parent).sync() == SyncResult("already", "recorded")
    assert study._artifacts(lost) == before
    assert store.get(study.KEY).receipt == receipt
    assert store.get(study.KEY).state == "delivered"
    assert len(_row(lost.path, "transitions")) == 1
    assert _row(lost.path, "ticket")[0][-2:] == ("replied", 2)


@pytest.mark.parametrize(
    ("source", "sql", "reason"),
    [
        ("path", "DELETE FROM ticket", "ticket_missing"),
        ("path", "DELETE FROM binding", "binding_missing"),
        ("path", "DELETE FROM attempts", "attempt_mismatch"),
        ("path", "UPDATE binding SET nonce='reused'", "attempt_mismatch"),
        ("path", "UPDATE binding SET original='new'", "context_changed"),
        ("path", "UPDATE binding SET body_hash='new'", "body_mismatch"),
        ("path", "UPDATE attempts SET witness=NULL", "witness_missing"),
        ("path", "UPDATE attempts SET witness='new'", "receipt_mismatch"),
        ("path", "UPDATE ticket SET status='closed'", "human_action"),
        ("path", "UPDATE ticket SET status='replied'", "human_action"),
        ("path", "UPDATE ticket SET revision=2", "revision_changed"),
        ("path", "UPDATE ticket SET tenant='other'", "ticket_mismatch"),
        ("path", "UPDATE ticket SET ticket='T-105'", "ticket_mismatch"),
        ("path", "UPDATE ticket SET recipient='other'", "target_changed"),
        ("path", "UPDATE ticket SET message_version=2", "version_changed"),
        ("path", "UPDATE ticket SET customer='other'", "context_changed"),
        ("path", "UPDATE ticket SET context='changed'", "context_changed"),
        ("path", "UPDATE ticket SET issue='other'", "context_changed"),
        ("queue", "DELETE FROM deliveries", "queue_missing"),
        ("queue", "UPDATE deliveries SET key='v2'", "queue_missing"),
        ("queue", "UPDATE deliveries SET recipient='other'", "queue_mismatch"),
        ("queue", "UPDATE deliveries SET ticket='T-105'", "queue_mismatch"),
        ("queue", "UPDATE deliveries SET item_id='other'", "attempt_mismatch"),
        ("queue", "UPDATE deliveries SET attempts=2", "attempt_mismatch"),
        ("queue", "UPDATE deliveries SET body='changed'", "body_mismatch"),
        ("queue", "UPDATE deliveries SET state='claimed'", "queue_not_final"),
        ("queue", "UPDATE deliveries SET state='queued'", "queue_not_final"),
        ("queue", "UPDATE deliveries SET state='canceled'", "queue_not_final"),
        ("queue", "UPDATE deliveries SET state='delivered'", "receipt_mismatch"),
        ("queue", "UPDATE deliveries SET receipt='bogus'", "queue_mismatch"),
        ("sink", "DELETE FROM receipts", "receipt_missing"),
        ("sink", "UPDATE receipts SET receipt=' '", "receipt_malformed"),
        ("sink", "UPDATE receipts SET payload='[]'", "source_conflict"),
    ],
)
def test_unverifiable_evidence_cannot_touch_any_business_row(lost, source, sql, reason):
    with connection(getattr(lost, source)) as db:
        db.execute(sql)
    evidence = study._artifacts(lost)
    before = _row(lost.path, "ticket"), _row(lost.queue, "deliveries")
    assert lost.sync() == SyncResult("manual", reason)
    assert (_row(lost.path, "ticket"), _row(lost.queue, "deliveries")) == before
    assert study._artifacts(lost) == evidence
    assert not _row(lost.path, "transitions")


def test_consistent_queue_and_receiver_are_insufficient_on_their_own(lost):
    study._intervene(lost, "payload-change")
    store = DurableOutbox(lost.queue)
    receipt = LocalReceiver(lost.sink).lookup(store.get(study.KEY))
    assert receipt
    assert lost.sync() == SyncResult("manual", "body_mismatch")
    assert store.get(study.KEY).state == "delivery_unknown"


def test_copied_receipt_in_both_databases_still_requires_original_witness(lost):
    study._intervene(lost, "receipt-change")
    store = DurableOutbox(lost.queue)
    store.reconcile(study.KEY, lookup_receipt=LocalReceiver(lost.sink).lookup)
    assert store.get(study.KEY).state == "delivered"
    assert lost.sync() == SyncResult("manual", "receipt_mismatch")
    assert study._state(lost)["ticket"] == "open"


def test_no_blind_reconcile_if_receipt_changes_between_checks(lost, monkeypatch):
    reconcile = DurableOutbox.reconcile

    def changed(self, key, *, lookup_receipt):
        study._intervene(lost, "receipt-change")
        return reconcile(self, key, lookup_receipt=lookup_receipt)

    monkeypatch.setattr(DurableOutbox, "reconcile", changed)
    assert lost.sync().reason == "receipt_mismatch"
    assert study._state(lost)["queue"] == "delivery_unknown"


def test_after_queue_commit_recheck_both_stores_before_the_mirror_write(lost, monkeypatch):
    reconcile = DurableOutbox.reconcile

    def changed(self, key, *, lookup_receipt):
        result = reconcile(self, key, lookup_receipt=lookup_receipt)
        with connection(lost.sink) as db:
            db.execute("DELETE FROM receipts")
        return result

    monkeypatch.setattr(DurableOutbox, "reconcile", changed)
    assert lost.sync() == SyncResult("manual", "receipt_missing")
    state = study._state(lost)
    assert (state["queue"], state["ticket"], state["recorded"]) == ("delivered", "open", None)


def test_concurrent_human_resolution_takes_precedence(lost):
    started = Event()

    def sync():
        started.set()
        return lost.sync()

    with ThreadPoolExecutor(max_workers=1) as workers:
        with connection(lost.path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE ticket SET status='closed', revision=revision+1")
            result = workers.submit(sync)
            assert started.wait(timeout=3)
        assert result.result(timeout=10) == SyncResult("manual", "human_action")
    assert study._state(lost)["ticket"] == "closed"
    assert not _row(lost.path, "transitions")


@pytest.mark.parametrize("source", ["queue", "sink", "path"])
def test_removed_source_is_not_recreated(lost, source):
    path = getattr(lost, source)
    path.unlink()
    assert lost.sync() == SyncResult("manual", "source_missing")
    assert not path.exists()


def test_missing_table_is_not_bootstrapped_by_recovery(lost):
    with connection(lost.sink) as db:
        db.execute("DROP TABLE receipts")
    assert lost.sync() == SyncResult("manual", "source_missing")
    with connection(lost.sink) as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='receipts'").fetchall()


def test_completed_action_is_not_applied_to_a_reopened_case(lost):
    assert lost.sync().decision == "synced"
    with connection(lost.path) as db:
        db.execute("UPDATE ticket SET status='open', revision=3")
    assert lost.sync() == SyncResult("manual", "history_mismatch")
    assert study._state(lost)["revision"] == 3
    assert len(_row(lost.path, "transitions")) == 1


def test_a_fixture_cannot_adopt_existing_data_or_overwrite_a_binding(tmp_path):
    receiver = LocalReceiver(tmp_path / "receiver.sqlite")
    with pytest.raises(FileExistsError):
        submit_fixture(tmp_path)
    assert not (tmp_path / "ticket.sqlite").exists()
    assert not _row(receiver.path, "receipts")
    root = tmp_path / "clean"
    root.mkdir()
    submit_fixture(root)
    with pytest.raises(FileExistsError):
        submit_fixture(root)
    mirror = TicketMirror(root)
    assert mirror.sync().decision == "already"
    assert study._state(mirror)["attempts"] == 1


@pytest.mark.parametrize("invalid", ["", "../", "unknown", True, {}, []])
def test_study_accepts_only_explicit_scenarios(invalid):
    with pytest.raises(ValueError, match="Unknown case"):
        study.run_study(invalid)


def test_full_study_starts_a_sender_then_reopens_its_files_and_matches_public_projection():
    data = study.run_study()
    assert data["summary"] == {
        "cases": 20,
        "matched": 20,
        "updates": 5,
        "manual": 14,
        "already": 1,
        "extra_sends": 0,
    }
    by_id = {row["id"]: row for row in data["cases"]}
    assert by_id["retry"]["outcomes"] == {"synced": 1, "already": 1}
    assert by_id["concurrent"]["outcomes"] == {"synced": 1, "already": 7}
    assert by_id["rollback"]["interrupted"] == (
        by_id["lost-ack"]["before"] | {"queue": "delivered"}
    )
    assert by_id["normal"]["updates"] == 0
    assert by_id["no-receipt"]["before"]["receipt_rows"] == 0
    assert by_id["no-witness"]["before"]["receipt_rows"] == 1
    assert by_id["no-witness"]["reason"] == "witness_missing"
    assert by_id["delivered-open"]["before"]["queue"] == "delivered"
    assert by_id["delivered-open"]["before"]["ticket"] == "open"
    assert all(row["extra_sends"] == 0 and row["matched"] for row in data["cases"])
    text = study.snapshot_text(data)
    assert text == study.SNAPSHOT.read_text()
    assert json.loads(text.split(" = ", 1)[1].strip().rstrip(";")) == data
    assert not re.search(r"\b[0-9a-f]{32,}\b|C-000|refund|@|/Users/|internal-case", text)
