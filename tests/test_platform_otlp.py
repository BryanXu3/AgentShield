"""Protocol interoperability and transactional intake, without model calls."""

from __future__ import annotations

import gzip
import json
import sqlite3
import time

import pytest
from google.protobuf.json_format import MessageToJson, ParseDict
from google.rpc.status_pb2 import Status
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
    ExportLogsServiceResponse,
)

from agentshield_lab.platform import otlp, telemetry
from agentshield_lab.platform.store import Store


def source(product):
    _, client, tokens = product
    result = client.post(
        "/api/platform/sources",
        json={"id": "standard-collector", "kind": "application"},
        headers={"Authorization": "Bearer " + tokens["operator"]},
    )
    assert result.status_code == 200
    return result.json()


def event(event_id="log-1", **changes):
    return {
        "event_id": event_id,
        "timestamp": time.time() - 10,
        "category": "read",
        "actor_id": "operator",
        "rows": 200,
        **changes,
    }


def packet(events, *, labels=None):
    return ParseDict(
        {
            "resourceLogs": [
                {
                    "resource": {"attributes": labels or []},
                    "scopeLogs": [
                        {"logRecords": [{"body": {"stringValue": json.dumps(e)}} for e in events]}
                    ],
                }
            ]
        },
        ExportLogsServiceRequest(),
    )


def send(product, collector, envelope, encoding="json", compressed=False, **headers):
    content_type = "application/json" if encoding == "json" else "application/x-protobuf"
    body = MessageToJson(envelope).encode() if encoding == "json" else envelope.SerializeToString()
    if compressed:
        body = gzip.compress(body)
        headers["Content-Encoding"] = "gzip"
    return product[1].post(
        "/api/platform/otlp/alpha/standard-collector/v1/logs",
        content=body,
        headers={
            "Content-Type": content_type,
            "X-Collector-Token": collector["token"],
            **headers,
        },
    )


def decode(response, message=None):
    message = message if message is not None else ExportLogsServiceResponse()
    if response.headers["content-type"].startswith("application/x-protobuf"):
        message.ParseFromString(response.content)
        return message
    return ParseDict(response.json(), message)


def count(product):
    with product[0].state.store.connect() as db:
        return db.execute("SELECT count(*) FROM events").fetchone()[0]


@pytest.mark.parametrize("encoding", ["json", "proto"])
@pytest.mark.parametrize("compressed", [False, True])
def test_standard_messages_replay_without_duplicate_event_or_incident(
    product, encoding, compressed
):
    collector = source(product)
    envelope = packet([event()])
    for _ in range(2):
        response = send(product, collector, envelope, encoding, compressed)
        assert response.status_code == 200
        assert not decode(response).HasField("partial_success")
    assert count(product) == 1
    with product[0].state.store.connect() as db:
        assert len(Store.all(db, "alpha", "incident")) == 1


def test_resource_labels_cannot_select_tenant_actor_or_collector(product):
    collector = source(product)
    labels = [
        {"key": key, "value": {"stringValue": value}}
        for key, value in [("tenant", "beta"), ("actor_id", "reviewer"), ("source", "trusted")]
    ]
    assert send(product, collector, packet([event()], labels=labels)).status_code == 200
    row = product[0].state.control.telemetry.query("alpha")[0]
    assert row["actor"] == "operator" and row["source"] == collector["id"]
    assert product[0].state.control.telemetry.query("beta") == []


@pytest.mark.parametrize("fault", ["tenant", "source", "token", "rotated"])
def test_collector_credentials_bind_even_empty_packets(product, fault):
    collector = source(product)
    path = "/api/platform/otlp/alpha/standard-collector/v1/logs"
    if fault == "tenant":
        path = path.replace("/alpha/", "/beta/")
    elif fault == "source":
        path = path.replace("standard-collector", "unknown")
    elif fault == "token":
        collector["token"] = "wrong"
    else:
        identity = product[0].state.identity.authenticate(product[2]["operator"])
        product[0].state.control.telemetry.rotate(identity, collector["id"])
    response = product[1].post(path, json={}, headers={"X-Collector-Token": collector["token"]})
    assert response.status_code == 403
    assert decode(response, Status()).message == "Invalid collector credential"
    assert count(product) == 0


def test_partial_success_quarantines_bad_record_without_rejecting_good_one(product):
    collector = source(product)
    secret = "synthetic-private-canary"
    response = send(product, collector, packet([event(), {"message": secret}]))
    assert response.status_code == 200
    assert decode(response).partial_success.rejected_log_records == 1
    assert count(product) == 1
    with product[0].state.store.connect() as db:
        dead = Store.all(db, "alpha", "dead_letter")
        assert len(dead) == 1 and secret not in json.dumps(dead)


def test_empty_authorized_packet_succeeds_without_incident(product):
    collector = source(product)
    response = send(product, collector, ExportLogsServiceRequest())
    assert response.status_code == 200 and not decode(response).HasField("partial_success")
    assert count(product) == 0


@pytest.mark.parametrize(
    "body,ctype,compression,expected",
    [
        (b"{broken", "application/json", "", 400),
        (b"\xff\xff", "application/x-protobuf", "", 400),
        (b"truncated", "application/json", "gzip", 400),
        (gzip.compress(b"{}") + gzip.compress(b"{}"), "application/json", "gzip", 400),
        (b"{}", "application/json", "br", 415),
        (b"{}", "text/plain", "", 415),
        (gzip.compress(b"x" * (otlp.MAX_BYTES + 1)), "application/json", "gzip", 413),
    ],
)
def test_invalid_or_oversized_wire_data_has_no_side_effect(
    product, body, ctype, compression, expected
):
    collector = source(product)
    response = product[1].post(
        "/api/platform/otlp/alpha/standard-collector/v1/logs",
        content=body,
        headers={
            "Content-Type": ctype,
            "Content-Encoding": compression,
            "X-Collector-Token": collector["token"],
        },
    )
    assert response.status_code == expected
    assert decode(response, Status()).message
    assert count(product) == 0


def test_chunked_body_limit_returns_standard_error(product):
    collector = source(product)
    response = product[1].post(
        "/api/platform/otlp/alpha/standard-collector/v1/logs",
        content=iter([b"x" * 1_000_001, b"y" * 1_000_001]),
        headers={"Content-Type": "application/x-protobuf", "X-Collector-Token": collector["token"]},
    )
    assert response.status_code == 413
    assert decode(response, Status()).message
    assert count(product) == 0


def test_full_capacity_still_acknowledges_duplicates_and_rolls_back_new_batch(product, monkeypatch):
    collector = source(product)
    original = packet([event()])
    assert send(product, collector, original).status_code == 200
    monkeypatch.setattr(telemetry, "MAX_EVENTS", 1)
    assert send(product, collector, original).status_code == 200
    monkeypatch.setattr(telemetry, "MAX_EVENTS", 2)
    response = send(product, collector, packet([event("log-2"), event("log-3")]))
    assert response.status_code == 429 and response.headers["Retry-After"] == "5"
    assert count(product) == 1  # First new insert rolled back with the second.


def test_risk_correlation_failure_rolls_back_event_and_retry_recreates_signal(product, monkeypatch):
    collector = source(product)
    service = product[0].state.control.telemetry
    original = service.correlate

    def unavailable(*_args, **kwargs):
        assert kwargs["connection"].execute("SELECT count(*) FROM events").fetchone()[0] == 1
        raise sqlite3.OperationalError("temporary injected failure")

    monkeypatch.setattr(service, "correlate", unavailable)
    envelope = packet([event()])
    response = send(product, collector, envelope)
    assert response.status_code == 503 and count(product) == 0
    monkeypatch.setattr(service, "correlate", original)
    assert send(product, collector, envelope).status_code == 200
    with product[0].state.store.connect() as db:
        assert len(Store.all(db, "alpha", "incident")) == 1


def test_rotation_between_decode_and_commit_revokes_inflight_request(product, monkeypatch):
    collector = source(product)
    original = otlp.decode_request

    def rotate(*args):
        result = original(*args)
        identity = product[0].state.identity.authenticate(product[2]["operator"])
        product[0].state.control.telemetry.rotate(identity, collector["id"])
        return result

    monkeypatch.setattr(otlp, "decode_request", rotate)
    assert send(product, collector, packet([event()])).status_code == 403
    assert count(product) == 0


def test_structured_anyvalue_uses_event_time_but_not_transport_identity(product):
    collector = source(product)
    message = ExportLogsServiceRequest()
    record = message.resource_logs.add().scope_logs.add().log_records.add()
    record.time_unix_nano = int((time.time() - 10) * 1e9)
    for key, value in {"event_id": "typed", "category": "read", "actor_id": "operator"}.items():
        entry = record.body.kvlist_value.values.add(key=key)
        entry.value.string_value = value
    record.body.kvlist_value.values.add(key="rows").value.int_value = 200
    assert send(product, collector, message, "proto").status_code == 200
    assert product[0].state.control.telemetry.query("alpha")[0]["event_id"] == "typed"


def test_identity_collision_is_quarantined_and_cannot_replace_evidence(product):
    collector = source(product)
    original = event(message="original")
    assert send(product, collector, packet([original])).status_code == 200
    changed = {**original, "message": "changed"}
    response = send(product, collector, packet([changed]))
    assert decode(response).partial_success.rejected_log_records == 1
    assert product[0].state.control.telemetry.query("alpha")[0]["summary"] == "original"


def test_batch_count_limit_is_atomic(product):
    collector = source(product)
    response = send(product, collector, packet([event(str(i)) for i in range(501)]))
    assert response.status_code == 400 and count(product) == 0
