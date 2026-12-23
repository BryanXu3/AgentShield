"""Authenticated collectors, bounded ingestion and event-time security correlation."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import math
import time
from contextlib import nullcontext
from datetime import datetime

from .correlation import THRESHOLD_LIMITS, iter_matches, validate_thresholds
from .identity import authorize_current
from .store import Store, canonical, digest, opaque_id

KINDS = {"identity", "database", "application", "zeek", "suricata", "syslog"}
MAX_EVENTS = 100000


def timestamp(value):
    if isinstance(value, bool):
        raise ValueError("Invalid timestamp")
    if isinstance(value, (int, float)):
        result = float(value)
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("Timezone is required")
        result = parsed.timestamp()
    else:
        raise ValueError("Timestamp required")
    if not 0 < result <= time.time() + 300:
        raise ValueError("Invalid or future timestamp")
    return result


def bounded(value, limit=200):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Invalid string field")
    return value


class Telemetry:
    def __init__(self, store, guard):
        self.store, self.guard = store, guard

    @staticmethod
    def settings(db, tenant):
        return Store.get(db, tenant, "policy", "detection") or {
            "id": "detection",
            "revision": 0,
            "bulk_rows": 100,
            "egress_bytes": 10000,
            "window_seconds": 900,
        }

    def configure(self, identity, payload):
        identity.require("admin")
        payload = validate_thresholds(payload)
        with self.store.connect(write=True) as db:
            authorize_current(db, identity, "admin")
            previous = self.settings(db, identity.tenant)
            if payload["revision"] != previous["revision"]:
                raise ValueError("Policy revision changed; refresh before editing")
            Store.put(db, identity.tenant, "policy", "detection", {"id": "detection", **payload})
            Store.audit(
                db,
                identity.tenant,
                identity.subject,
                "policy.activate",
                "detection",
                {key: payload[key] for key in THRESHOLD_LIMITS},
            )
            return self.settings(db, identity.tenant)

    def register(self, identity, source_id, kind):
        identity.require("admin")
        if kind not in KINDS:
            raise ValueError("Unsupported collector format")
        source_id = bounded(source_id, 80)
        token = opaque_id("collector")
        with self.store.connect(write=True) as db:
            authorize_current(db, identity, "admin")
            if Store.get(db, identity.tenant, "source", source_id):
                raise ValueError("Collector exists; rotate explicitly instead of overwriting")
            Store.put(
                db,
                identity.tenant,
                "source",
                source_id,
                {
                    "id": source_id,
                    "kind": kind,
                    "active": True,
                    "token_hash": hashlib.sha256(token.encode()).hexdigest(),
                    "watermark": 0,
                },
            )
            Store.audit(db, identity.tenant, identity.subject, "collector.register", source_id)
        return {"id": source_id, "token": token, "kind": kind}

    def rotate(self, identity, source_id, active=True):
        identity.require("admin")
        if not isinstance(active, bool):
            raise ValueError("active must be boolean")
        token = opaque_id("collector")
        with self.store.connect(write=True) as db:
            authorize_current(db, identity, "admin")
            source = Store.get(db, identity.tenant, "source", source_id)
            if not source:
                raise KeyError("Source not found")
            source["token_hash"] = hashlib.sha256(token.encode()).hexdigest()
            source["active"] = active
            Store.put(db, identity.tenant, "source", source_id, source)
            Store.audit(
                db,
                identity.tenant,
                identity.subject,
                "collector.rotate",
                source_id,
                {"active": active},
            )
        return {"id": source_id, "token": token if active else None, "active": active}

    def normalize(self, db, tenant, source, raw):
        if isinstance(raw, str):
            # RFC5424 JSON MSG integration: preserve the envelope as evidence, parse only MSG.
            if source["kind"] != "syslog" or " {" not in raw:
                raise ValueError("Expected structured event")
            raw = json.loads(raw[raw.index(" {") + 1 :])
        if not isinstance(raw, dict):
            raise ValueError("Expected object")
        if raw.get("tenant", tenant) != tenant:
            raise ValueError("Collector tenant mismatch")
        kind = source["kind"]
        when = timestamp(raw.get("timestamp", raw.get("ts", raw.get("time"))))
        category = raw.get("category", raw.get("action", ""))
        actor, session = raw.get("actor_id", ""), raw.get("session_id", "")
        src_ip = raw.get("src_ip", raw.get("id.orig_h", ""))
        dst_ip = raw.get("dest_ip", raw.get("id.resp_h", ""))
        size = raw.get("bytes", 0)
        if kind == "zeek":
            category, session = "egress", raw.get("uid", "")
            size = raw.get("orig_bytes", 0)
            actor = ""  # Network records cannot self-assert an employee identity.
        elif kind == "suricata":
            category = "network_alert" if raw.get("event_type") == "alert" else "egress"
            session = str(raw.get("flow_id", ""))
            size = raw.get("flow", {}).get("bytes_toserver", 0)
            actor = ""
        allowed = {"login", "read", "export", "egress", "network_alert", "tool_call"}
        if category not in allowed:
            raise ValueError("Unsupported event category")
        actor = bounded(actor)
        attribution = "collector_attested" if actor else "unattributed"
        if not actor and src_ip:
            bindings = Store.all(db, tenant, "binding")
            matches = {
                b["actor"]
                for b in bindings
                if b["ip"] == src_ip and b["valid_from"] <= when < b["valid_until"]
            }
            if len(matches) == 1:
                actor, attribution = matches.pop(), "admin_time_bound_mapping"
        if actor and not Store.get(db, tenant, "subject", actor):
            actor, attribution = "", "unknown_subject"
        external = False
        if dst_ip:
            ip = ipaddress.ip_address(dst_ip)
            external = not (ip.is_private or ip.is_loopback or ip.is_link_local)
        rows = raw.get("rows", 0)
        if isinstance(rows, bool) or not isinstance(rows, int) or not 0 <= rows <= 10**10:
            raise ValueError("Invalid row count")
        if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= 10**15:
            raise ValueError("Invalid byte count")
        identity = bounded(str(raw.get("event_id", raw.get("id", ""))), 160)
        if not identity:
            identity = digest(raw)
        return {
            "event_id": identity,
            "time": when,
            "source": source["id"],
            "category": category,
            "actor": actor,
            "session": bounded(session),
            "attribution": attribution,
            "src_ip": str(src_ip)[:80],
            "dest_ip": str(dst_ip)[:80],
            "external": external,
            "rows": rows,
            "bytes": size,
            "resource": bounded(raw.get("resource", "")),
            "anomalous": raw.get("anomalous") is True,
            "summary": self.guard.inspect(str(raw.get("message", ""))[:4000])["text"],
            "injection_hint": self.guard.injection_signals(raw.get("message", "")),
            "late": when < source["watermark"],
        }

    @staticmethod
    def collector_source(db, tenant, source_id, token):
        source = Store.get(db, tenant, "source", source_id)
        if (
            not source
            or not source["active"]
            or not hmac.compare_digest(
                source["token_hash"], hashlib.sha256(str(token).encode()).hexdigest()
            )
        ):
            raise PermissionError("Invalid collector credential")
        return source

    def ingest(self, tenant, source_id, token, events):
        if not isinstance(events, list) or not 1 <= len(events) <= 500:
            raise ValueError("Batch must contain 1..500 events")
        result = {"accepted": 0, "duplicate": 0, "quarantined": 0, "late": 0}
        affected_events = []
        with self.store.connect(write=True) as db:
            source = self.collector_source(db, tenant, source_id, token)
            count = db.execute("SELECT count(*) FROM events WHERE tenant=?", (tenant,)).fetchone()[
                0
            ]
            for raw in events:
                event_id = digest(raw)
                try:
                    if len(canonical(raw).encode()) > 65536:
                        raise ValueError("Event exceeds 64 KiB")
                    event = self.normalize(db, tenant, source, raw)
                    event_id = event["event_id"]
                    old = db.execute(
                        "SELECT hash FROM events WHERE tenant=? AND source=? AND id=?",
                        (tenant, source_id, event_id),
                    ).fetchone()
                    if old:
                        if old[0] != digest(raw):
                            raise ValueError("Event identity collision with different content")
                        result["duplicate"] += 1
                        continue
                    if count >= MAX_EVENTS:
                        raise OverflowError(
                            "Telemetry capacity reached; checkpoint and retry after retention"
                        )
                    db.execute(
                        "INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            tenant,
                            source_id,
                            event_id,
                            event["time"],
                            event["actor"],
                            event["session"],
                            event["category"],
                            canonical(event),
                            digest(raw),
                            self.store.seal(tenant, source_id, event_id, raw),
                            time.time(),
                        ),
                    )
                    result["accepted"] += 1
                    count += 1
                    affected_events.append(event)
                    result["late"] += int(event["late"])
                    source["watermark"] = max(source["watermark"], event["time"])
                except (ValueError, TypeError, KeyError) as error:
                    result["quarantined"] += 1
                    # No raw text, passwords, or exception payloads in the dead-letter index.
                    Store.put(
                        db,
                        tenant,
                        "dead_letter",
                        digest([source_id, digest(raw)]),
                        {
                            "id": event_id,
                            "source": source_id,
                            "reason": type(error).__name__
                            + ": event normalization or identity collision rejected",
                            "raw_hash": digest(raw),
                            "retry": "fix source and resend with new event identity",
                        },
                    )
            Store.put(db, tenant, "source", source_id, source)
            Store.audit(db, tenant, "collector:" + source_id, "telemetry.ingest", source_id, result)
            # Acknowledgment covers both event persistence and deterministic correlation.
            # A crash/error cannot commit events while silently losing their risk signal.
            result["incidents"] = self.correlate(tenant, affected_events, connection=db)
        return result

    def referenced(self, tenant, evidence, limit):
        """Fetch the exact, versioned case rows before applying a result limit."""
        rows = []
        with self.store.connect() as db:
            for ref in evidence:
                row = db.execute(
                    "SELECT payload,raw FROM events WHERE tenant=? AND source=? AND id=?",
                    (tenant, ref["source"], ref["event_id"]),
                ).fetchone()
                if not row or hashlib.sha256(row["raw"]).hexdigest() != ref["source_version"]:
                    raise PermissionError("Evidence is no longer available at the reviewed version")
                item = json.loads(row["payload"])
                if item["source"] != ref["source"] or item["event_id"] != ref["event_id"]:
                    raise PermissionError("Evidence reference mismatch")
                rows.append({**item, "source_version": ref["source_version"]})
        rows.sort(key=lambda item: (-item["time"], item["source"], item["event_id"]))
        return rows[:limit]

    def query(self, tenant, *, actor=None, limit=100, start=None, end=None):
        with self.store.connect() as db:
            query, args = "SELECT payload,raw FROM events WHERE tenant=?", [tenant]
            if actor:
                query += " AND actor=?"
                args.append(actor)
            if start is not None:
                query += " AND time>=?"
                args.append(timestamp(start))
            if end is not None:
                query += " AND time<=?"
                args.append(timestamp(end))
            query += " ORDER BY time DESC,id LIMIT ?"
            args.append(min(max(int(limit), 1), 500))
            return [
                {
                    **json.loads(row["payload"]),
                    "source_version": hashlib.sha256(row["raw"]).hexdigest(),
                }
                for row in db.execute(query, args)
            ]

    @staticmethod
    def evidence_refs(db, tenant, events):
        refs = []
        for event in events:
            row = db.execute(
                "SELECT raw FROM events WHERE tenant=? AND source=? AND id=?",
                (tenant, event["source"], event["event_id"]),
            ).fetchone()
            if not row:
                raise PermissionError("Evidence disappeared during correlation")
            refs.append(
                {
                    "source": event["source"],
                    "event_id": event["event_id"],
                    "source_version": hashlib.sha256(row["raw"]).hexdigest(),
                }
            )
        return refs

    def rebuild(self, identity):
        identity.require("admin")
        with self.store.connect(write=True) as db:
            authorize_current(db, identity, "admin")
            created = self.correlate(identity.tenant, connection=db)
            Store.audit(
                db,
                identity.tenant,
                identity.subject,
                "incident.rebuild",
                "current-events",
                {"created": created},
            )
        return {"created": created}

    @staticmethod
    def _correlation_events(db, tenant, affected_events, window):
        if affected_events is None:
            for row in db.execute("SELECT payload FROM events WHERE tenant=?", (tenant,)):
                yield json.loads(row["payload"])
            return

        intervals = {}
        for event in affected_events:
            actor, when = event["actor"], event["time"]
            if not actor:
                yield event
                continue
            start, end = intervals.get(actor, (when, when))
            intervals[actor] = min(start, when), max(end, when)

        # Subtracting the window can round past an inclusive boundary for fractional times.
        # Widen only the candidate query by one float step; iter_matches checks the exact span.
        scan_window = math.nextafter(window, math.inf)
        for actor, (start, end) in intervals.items():
            rows = db.execute(
                "SELECT payload FROM events WHERE tenant=? AND actor=? AND time BETWEEN ? AND ?",
                (tenant, actor, start - scan_window, end + scan_window),
            )
            for row in rows:
                yield json.loads(row["payload"])

    def correlate(self, tenant, affected_events=None, *, connection=None):
        with (
            nullcontext(connection)
            if connection is not None
            else self.store.connect(write=True) as db
        ):
            policy = self.settings(db, tenant)
            events = self._correlation_events(db, tenant, affected_events, policy["window_seconds"])
            created = 0
            for rule, evidence, severity in iter_matches(events, policy):
                event = evidence[-1]
                refs = self.evidence_refs(db, tenant, evidence)
                if rule == "network_sensor_alert":
                    # Sensor alerts keep their original, policy-independent identity.
                    identity = digest([tenant, "network_alert", refs])[:32]
                    details = {
                        "actor": event["actor"] or "unattributed:" + event["src_ip"],
                        "interpretation": "sensor alert; identity/impact require verification",
                    }
                else:
                    identity = digest([tenant, rule, policy["revision"], refs])[:32]
                    details = {
                        "actor": event["actor"],
                        "policy_revision": policy["revision"],
                        "window_seconds": policy["window_seconds"],
                        "interpretation": "correlated risk; analyst verification required",
                    }
                if Store.get(db, tenant, "incident", identity):
                    continue
                Store.put(
                    db,
                    tenant,
                    "incident",
                    identity,
                    {
                        "id": identity,
                        "rule": rule,
                        "severity": severity,
                        "evidence": refs,
                        "status": "open",
                        "time": event["time"],
                        **details,
                    },
                )
                created += 1
            return created
