"""Bounded OTLP/HTTP logs adapter using upstream generated Protobuf messages.

Collector credentials bind the tenant and format. Resource/scope attributes never
become identities, grants, configuration, or trusted event fields. The supported
business body is an existing structured log object (JSON string or AnyValue map).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib

from google.protobuf.json_format import MessageToJson, Parse, ParseError
from google.protobuf.message import DecodeError
from google.rpc.status_pb2 import Status
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
    ExportLogsServiceResponse,
)

MAX_BYTES = 2_000_000
MAX_RECORDS = 500


class OTLPError(ValueError):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def response_bytes(message, content_type):
    if content_type == "application/x-protobuf":
        return message.SerializeToString()
    return MessageToJson(message, indent=None).encode()


def error_response(status, message, content_type):
    return status, response_bytes(Status(message=message), content_type)


def decode_request(body, content_type, content_encoding):
    if content_type not in {"application/json", "application/x-protobuf"}:
        raise OTLPError(415, "Use OTLP JSON or binary Protobuf")
    if len(body) > MAX_BYTES:
        raise OTLPError(413, "OTLP request exceeds 2 MB")
    if content_encoding == "gzip":
        try:
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            body = decoder.decompress(body, MAX_BYTES + 1)
            if len(body) > MAX_BYTES or decoder.unconsumed_tail:
                raise OTLPError(413, "Expanded OTLP request exceeds 2 MB")
            if not decoder.eof or decoder.unused_data:
                raise OTLPError(400, "Invalid or concatenated gzip stream")
        except zlib.error:
            raise OTLPError(400, "Invalid gzip stream") from None
    elif content_encoding not in {"", "identity"}:
        raise OTLPError(415, "Unsupported Content-Encoding")
    request = ExportLogsServiceRequest()
    try:
        if content_type == "application/json":
            Parse(body.decode("utf-8"), request, ignore_unknown_fields=True, max_recursion_depth=20)
        else:
            request.ParseFromString(body)
    except (ValueError, DecodeError, ParseError, RecursionError, UnicodeDecodeError):
        raise OTLPError(400, "Invalid OTLP logs envelope") from None
    if len(request.resource_logs) > MAX_RECORDS:
        raise OTLPError(400, "Too many resource groups")
    records = []
    scopes = 0
    for resource in request.resource_logs:
        scopes += len(resource.scope_logs)
        if scopes > MAX_RECORDS:
            raise OTLPError(400, "Too many scope groups")
        for scope in resource.scope_logs:
            records.extend(scope.log_records)
            if len(records) > MAX_RECORDS:
                raise OTLPError(400, "OTLP batch exceeds 500 records")
    return records


def any_value(value, depth=0):
    if depth > 16:
        raise ValueError("Nested log body exceeds limit")
    kind = value.WhichOneof("value")
    if kind == "kvlist_value":
        result = {}
        for item in value.kvlist_value.values:
            if item.key in result:
                raise ValueError("Duplicate body key")
            result[item.key] = any_value(item.value, depth + 1)
        return result
    if kind == "array_value":
        return [any_value(v, depth + 1) for v in value.array_value.values]
    if kind in {"string_value", "bool_value", "int_value", "double_value"}:
        return getattr(value, kind)
    raise ValueError("Unsupported body value")


def business_event(record):
    """Keep business fields; transport metadata cannot overwrite authority."""
    try:
        raw = any_value(record.body)
        if isinstance(raw, str) and raw.lstrip().startswith("{"):
            raw = json.loads(raw)
        if isinstance(raw, dict) and not {"timestamp", "ts", "time"}.intersection(raw):
            raw = dict(raw)
            if record.time_unix_nano:
                raw["timestamp"] = record.time_unix_nano / 1_000_000_000
        return raw
    except (ValueError, TypeError, RecursionError):
        # No attacker-controlled error text or raw PII in the dead-letter index.
        return {"invalid_otlp_record_hash": hashlib.sha256(record.SerializeToString()).hexdigest()}


def receive(telemetry, tenant, source, token, body, content_type, content_encoding=""):
    """Return wire response only after the native ingestion transaction commits."""
    try:
        # Authenticate even empty envelopes, before parsing untrusted payloads.
        with telemetry.store.connect() as db:
            telemetry.collector_source(db, tenant, source, token)
        records = decode_request(body, content_type, content_encoding)
        reply = ExportLogsServiceResponse()
        if records:
            # Rechecks the source credential under the write lock: rotation wins.
            result = telemetry.ingest(tenant, source, token, [business_event(r) for r in records])
            if result["quarantined"]:
                reply.partial_success.rejected_log_records = result["quarantined"]
                reply.partial_success.error_message = (
                    "Invalid business records quarantined; inspect the authorized "
                    "dead-letter index. "
                    "Fix records and resend with new event identities; do not retry this batch."
                )
        return 200, response_bytes(reply, content_type)
    except PermissionError:
        return error_response(403, "Invalid collector credential", content_type)
    except OTLPError as error:
        return error_response(error.status, str(error), content_type)
    except OverflowError:
        return error_response(
            429, "Telemetry capacity reached; retry after retention", content_type
        )
    except sqlite3.OperationalError:
        return error_response(503, "Telemetry storage temporarily unavailable", content_type)
