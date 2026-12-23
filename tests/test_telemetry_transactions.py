"""Event acknowledgment must include the risk signal, not just the raw insert."""

import time

import pytest

from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.store import Store


def test_failed_correlation_cannot_leave_committed_events_without_signals(product, monkeypatch):
    app, _, _ = product
    service = app.state.control.telemetry
    source = service.register(Identity("alpha", "operator", ("admin",)), "atomic", "application")
    original = service.correlate

    def fail(*_args, **_kwargs):
        raise RuntimeError("injected correlation crash")

    monkeypatch.setattr(service, "correlate", fail)
    payload = [
        {
            "event_id": "atomic-risk",
            "timestamp": time.time() - 10,
            "category": "read",
            "actor_id": "operator",
            "rows": 200,
        }
    ]
    with pytest.raises(RuntimeError, match="injected correlation crash"):
        service.ingest("alpha", source["id"], source["token"], payload)
    with app.state.store.connect() as db:
        assert db.execute("SELECT count(*) FROM events").fetchone()[0] == 0
        assert Store.all(db, "alpha", "incident") == []
    monkeypatch.setattr(service, "correlate", original)
    assert service.ingest("alpha", source["id"], source["token"], payload)["incidents"] == 1
