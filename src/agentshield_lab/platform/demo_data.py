"""Offline examples for a fresh, disposable console database."""

import time

from .identity import Identity


def seed_demo(app):
    """Run once before serving the local demo. All console counts come from real records."""
    control, workflows, store = app.state.control, app.state.workflows, app.state.store
    operator = Identity("alpha", "operator", ("admin", "analyst", "requester"))
    if control.policy.url or store.page(operator.tenant, "source", limit=1):
        raise ValueError("The demo requires a fresh store and the offline policy engine")

    def collect(name, kind, *events):
        source = control.telemetry.register(operator, name, kind)
        result = control.telemetry.ingest(operator.tenant, name, source["token"], list(events))
        if result["accepted"] != len(events):
            raise ValueError(f"Failed to ingest the demo events for {name}")

    now = int(time.time())
    workstation = "10.24.8.16"
    control.bind_ip(
        operator,
        {
            "ip": workstation,
            "actor": operator.subject,
            "valid_from": now - 1800,
            "valid_until": now,
        },
    )
    collect(
        "办公网探针",
        "suricata",
        {
            "event_id": "同步应用告警-01",
            "timestamp": now - 1320,
            "event_type": "alert",
            "src_ip": workstation,
            "message": "办公终端连接了未登记的同步应用，请核对软件清单。",
        },
    )
    collect(
        "统一登录",
        "identity",
        {
            "event_id": "新设备登录-02",
            "timestamp": now - 480,
            "category": "login",
            "src_ip": workstation,
            "actor_id": operator.subject,
            "anomalous": True,
            "message": "客服工作台首次使用这台设备登录。",
        },
    )
    collect(
        "客服工单库",
        "database",
        {
            "event_id": "工单查询-03",
            "timestamp": now - 420,
            "category": "read",
            "src_ip": workstation,
            "actor_id": operator.subject,
            "resource": "退款工单",
            "rows": 2,
            "message": "客服查询了两笔退款的处理进度。",
        },
        {
            "event_id": "批量读取-04",
            "timestamp": now - 300,
            "category": "read",
            "src_ip": workstation,
            "actor_id": operator.subject,
            "resource": "退款工单",
            "rows": 1280,
            "message": "按月份查询退款工单，返回 1,280 条记录。",
        },
    )
    collect(
        "办公网出口",
        "zeek",
        {
            "event_id": "外部连接-05",
            "ts": now - 210,
            "id.orig_h": workstation,
            "id.resp_h": "2fff:24:8::16",
            "orig_bytes": 393216,
            "message": "办公终端向外部地址发送了 384 KiB，传输内容未知。",
        },
    )
    case = next(
        row
        for row in store.page(operator.tenant, "incident")
        if row["rule"] == "login_bulk_external_egress"
    )
    workflows.investigate(operator, case["id"], model="none")
    control.issue(
        operator,
        {
            "agent": "退款政策助手",
            "purpose": "support",
            "resources": ["knowledge-support"],
            "scope": {
                "fields": {"knowledge-support": ["title", "body"]},
                "uses": [],
                "ttl_seconds": 900,
            },
        },
    )
    fields = ["event_id", "category", "time", "summary"]
    delegation = control.issue(
        operator,
        {
            "agent": "工单调查助手",
            "purpose": "investigation",
            "resources": ["security-events"],
            "incident_id": case["id"],
            "scope": {
                "fields": {"security-events": fields},
                "event_scope": "evidence",
                "uses": ["report"],
                "ttl_seconds": 900,
            },
        },
    )
    grant_id = delegation["grant"]["id"]
    evidence = control.gateway(
        app.state.identity.authenticate(delegation["access_token"]),
        {
            "grant_id": grant_id,
            "tool": "query_events",
            "arguments": {"resource": "security-events", "fields": fields},
        },
    )["object"]
    report = control.derive(
        operator,
        grant_id,
        [evidence["id"]],
        "合成演练 · 退款工单访问复核。新设备登录后批量读取了 1,280 条退款工单。"
        "90 秒后，同一终端向外发送了 384 KiB。请核对批量查询的业务用途和外连目的地，"
        "现有记录无法确认传输了工单内容。",
    )
    workflows.request(
        operator,
        {
            "grant_id": grant_id,
            "incident_id": case["id"],
            "action": "export_report",
            "objects": [report["id"]],
            "recipient": "internal-case",
        },
    )
