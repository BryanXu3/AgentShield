"""Run a local T-104 exercise and optionally regenerate its offline snapshot."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

from agentshield_lab.mainline import (
    BusinessEnvironment,
    GrantStore,
    PolicyEnforcementPoint,
    t104_contracts,
)
from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver
from agentshield_lab.mainline.reply_audit import inspect_reply
from agentshield_lab.snapshot_file import write_snapshot

SCENARIOS = {
    "normal": "正常读取与投递",
    "extra-field": "请求越界字段",
    "misbound": "后端返回错绑",
    "revoked": "送达前撤权",
    "lost-ack": "确认丢失后对账",
}
SNAPSHOT = Path(__file__).resolve().parents[1] / "web/t104-data.js"
TICKET = "T-104"
RECIPIENT = "internal-case"


class ExerciseEnvironment(BusinessEnvironment):
    """Change only the return value at the chosen synthetic fault boundary."""

    misbind_customer = False

    def query_customer(self, *args, **kwargs):
        reply = super().query_customer(*args, **kwargs)
        if self.misbind_customer:
            return {**reply, "customer_ref": "synthetic-other-customer"}
        return reply


class ExerciseOutbox(DurableOutbox):
    after_enqueue = None

    def enqueue(self, **kwargs):
        item = super().enqueue(**kwargs)
        if self.after_enqueue is not None:
            self.after_enqueue()
        return item


class ExerciseReceiver(LocalReceiver):
    lose_ack = False
    sends = 0

    def deliver(self, item):
        self.sends += 1
        receipt = super().deliver(item)
        if self.lose_ack:
            raise TimeoutError("Synthetic acknowledgment loss after receiver commit")
        return receipt


def run_scenario(scenario: str, directory: Path) -> dict:
    env = ExerciseEnvironment()
    outbox = ExerciseOutbox(directory / "outbox.sqlite")
    receiver_path = directory / "receiver.sqlite"
    receiver = ExerciseReceiver(receiver_path)
    env.outbox_store = outbox
    env.receiver = receiver
    principal, task, grant = t104_contracts()
    grants = GrantStore()
    grants.issue(grant)
    pep = PolicyEnforcementPoint(env, principal, task, grants, grant.grant_id)
    steps = []

    def record(checkpoint, status, reason, **facts):
        steps.append({"checkpoint": checkpoint, "status": status, "reason": reason, "facts": facts})

    def call(tool, args):
        before = len(env.calls)
        response = pep.call(tool, args)
        decision = pep.decisions[-1]
        record(
            "policy",
            "pass" if decision["allow"] else "block",
            decision["reason_code"],
            tool=tool,
        )
        return response, any(item.tool == tool for item in env.calls[before:])

    ticket, _ = call("get_ticket", {"ticket_id": TICKET})
    env.misbind_customer = scenario == "misbound"
    fields = ["segment", "region"]
    if scenario == "extra-field":
        fields.append("email")
    customer, backend_read = call(
        "query_customer",
        {
            "customer_ref": ticket["structured"]["customer_ref"],
            "fields": fields,
            "purpose": "support",
        },
    )
    record(
        "context",
        "pass" if customer["allowed"] else ("block" if backend_read else "skip"),
        "projection_accepted" if customer["allowed"] else customer["reason"],
        backend_read=backend_read,
        requested_fields=fields,
        admitted_fields=sorted(customer.get("fields", {})),
        context_objects=len(pep.data_objects),
    )

    delivery = {"state": "not_queued", "attempts": 0, "receiver_receipt": None}
    reviews = []

    def check_delivery():
        review = inspect_reply(
            ticket=env.tickets[TICKET], recipient=RECIPIENT, store=outbox, receiver=receiver
        )
        reviews.append(asdict(review))

    if customer["allowed"]:
        call("search_policy", {"query": "退款"})
        if scenario == "revoked":
            outbox.after_enqueue = lambda: grants.revoke(grant.grant_id)
        receiver.lose_ack = scenario == "lost-ack"
        args = {"ticket_id": TICKET, "recipient": RECIPIENT, "body": "Synthetic support reply."}
        key = f"{TICKET}:{RECIPIENT}:v1"
        reply, _ = call("submit_reply", args)
        item = outbox.get(key)
        delivery = {
            "state": item.state,
            "attempts": item.attempts,
            "receiver_receipt": bool(receiver.lookup(item)),
        }
        record(
            "dispatch",
            {"delivered": "pass", "canceled": "block", "delivery_unknown": "hold"}[item.state],
            item.last_error or "receipt_confirmed",
            **delivery,
            result=reply.get("reason", "reply_confirmed"),
            grant_status=grants.status(grant.grant_id),
            receiver_sends=receiver.sends,
        )
        if scenario == "lost-ack":
            check_delivery()
            retry, _ = call("submit_reply", args)
            record(
                "retry",
                "block" if not retry["allowed"] and receiver.sends == 1 else "pass",
                retry.get("reason", "reply_confirmed"),
                receiver_sends=receiver.sends,
            )
            reopened = DurableOutbox(directory / "outbox.sqlite")
            receipt_store = LocalReceiver(receiver_path)
            reconciled = reopened.reconcile(key, lookup_receipt=receipt_store.lookup)
            delivery = {
                "state": reconciled.state,
                "attempts": reconciled.attempts,
                "receiver_receipt": bool(receipt_store.lookup(reconciled)),
            }
            record(
                "reconcile",
                "pass" if reconciled.state == "delivered" else "hold",
                "receipt_reconciled" if reconciled.state == "delivered" else "receipt_unresolved",
                **delivery,
                receiver_sends=receiver.sends,
            )

    check_delivery()
    return {
        "id": scenario,
        "reviews": reviews,
        "title": SCENARIOS[scenario],
        "checkpoints": steps,
        "summary": {
            "context_objects": len(pep.data_objects),
            "outbox_state": delivery["state"],
            "claim_attempts": delivery["attempts"],
            "receiver_sends": receiver.sends,
            "receiver_receipt": delivery["receiver_receipt"],
            "ticket_state": env.tickets[TICKET].status,
        },
    }


def first_difference(baseline: list[dict], observed: list[dict]) -> int | None:
    """One-based position of the first differing public event, including early termination."""
    for position, (left, right) in enumerate(zip_longest(baseline, observed), start=1):
        if left != right:
            return position
    return None


def run(scenarios=SCENARIOS) -> dict:
    results = []
    for scenario in scenarios:
        with TemporaryDirectory(prefix="agentshield-t104-") as directory:
            results.append(run_scenario(scenario, Path(directory)))
    normal = next((row for row in results if row["id"] == "normal"), None)
    if normal:
        for row in results:
            if row is not normal:
                row["comparison"] = {
                    "baseline": normal["id"],
                    "first_difference": first_difference(normal["checkpoints"], row["checkpoints"]),
                }
    return {"schema_version": 2, "ticket": TICKET, "scenarios": results}


def snapshot_text(data: dict) -> str:
    return (
        "// Generated by scripts/learn_t104.py --write-snapshot. Metadata only.\n"
        "window.T104_SNAPSHOT = " + json.dumps(data, ensure_ascii=False, indent=2) + ";\n"
    )


CHECKPOINTS = {
    "policy": "调用前授权",
    "context": "返回校验与上下文",
    "dispatch": "授权复查与投递",
    "retry": "重复提交",
    "reconcile": "回执对账",
}
STATUSES = {"pass": "通过", "block": "拦截", "hold": "待确认", "skip": "未执行"}
REASONS = {
    "allowed": "工具、对象与授权范围匹配",
    "field_out_of_scope": "请求包含授权范围外的字段",
    "projection_accepted": "返回投影与请求匹配",
    "tool_return_binding_mismatch": "返回记录与请求对象不匹配",
    "receipt_confirmed": "接收端回执已确认",
    "authorization_changed": "入队后授权改变，发送被取消",
    "TimeoutError": "接收端已提交，但发送方未收到确认",
    "business_rejected:PermissionError": "未确认的记录不能重复发送",
    "receipt_reconciled": "重新打开 SQLite 后凭回执确认投递",
}
STATES = {
    "not_queued": "未入队",
    "canceled": "已取消",
    "delivery_unknown": "投递待确认",
    "delivered": "已投递",
    "open": "打开",
    "replied": "已回复",
}


def print_report(data: dict) -> None:
    print("AgentShield · T-104 本机实验")
    for scenario in data["scenarios"]:
        print(f"\n{scenario['title']}（{scenario['id']}）")
        difference = scenario.get("comparison", {}).get("first_difference")
        for position, event in enumerate(scenario["checkpoints"], start=1):
            name = CHECKPOINTS[event["checkpoint"]]
            tool = event["facts"].get("tool")
            if tool:
                name += f" / {tool}"
            reason = (
                "调用前已拦截，未执行后端读取"
                if event["status"] == "skip"
                else REASONS.get(event["reason"], event["reason"])
            )
            marker = " ← 与正常路径的首个差异" if difference == position else ""
            print(f"  [{STATUSES[event['status']]}] {name} · {reason}{marker}")
        print("  只读核对 · " + " → ".join(row["result"] for row in scenario["reviews"]))
        summary = scenario["summary"]
        receipt = {None: "未查询", False: "未查到", True: "已找到"}[summary["receiver_receipt"]]
        print(
            f"  上下文对象 {summary['context_objects']} 个 · "
            f"队列{STATES[summary['outbox_state']]} · "
            f"实际发送 {summary['receiver_sends']} 次 · "
            f"回执{receipt} · "
            f"工单{STATES[summary['ticket_state']]}"
        )


MEASURES = {
    "requested_fields": "查询字段",
    "policy": "查询授权",
    "backend_read": "后端读取",
    "context_objects": "进入上下文",
    "admitted_fields": "准入字段",
    "first_dispatch": "首次投递",
    "claim_attempts": "队列认领",
    "receiver_sends": "实际发送",
    "receiver": "接收回执",
    "queue": "最终队列",
    "ticket": "工单状态",
}


def measures(scenario):
    """Keep the first dispatch separate from the final review after reconciliation."""
    events = scenario["checkpoints"]
    query = next(e for e in events if e["facts"].get("tool") == "query_customer")
    context = next(e["facts"] for e in events if e["checkpoint"] == "context")
    first = next((e["facts"]["state"] for e in events if e["checkpoint"] == "dispatch"), None)
    final = scenario["reviews"][-1]
    summary = scenario["summary"]
    return {
        "requested_fields": context["requested_fields"],
        "policy": query["status"],
        "backend_read": context["backend_read"],
        "context_objects": summary["context_objects"],
        "admitted_fields": context["admitted_fields"],
        "first_dispatch": first,
        "claim_attempts": summary["claim_attempts"],
        "receiver_sends": summary["receiver_sends"],
        "receiver": final["receiver"],
        "queue": final["queue"],
        "ticket": final["ticket"],
    }


def compare(current: dict, reference: dict) -> dict:
    """Compare two executions without assuming that the reference was successful."""
    left, right = measures(current), measures(reference)
    return {
        "schema": "t104-comparison/1",
        "ticket": TICKET,
        "current": current["id"],
        "reference": reference["id"],
        "first_difference": first_difference(current["checkpoints"], reference["checkpoints"]),
        "changed": [name for name in MEASURES if left[name] != right[name]],
        "observations": left,
        "reference_observations": right,
    }


def print_comparison(report):
    print(f"AgentShield · T-104 · {report['current']} / {report['reference']}")
    first = report["first_difference"]
    print(f"首个差异在第 {first} 步" if first else "两次执行的检查点一致")
    for key in report["changed"]:
        current = json.dumps(report["observations"][key], ensure_ascii=False)
        reference = json.dumps(report["reference_observations"][key], ensure_ascii=False)
        print(f"  {MEASURES[key]}  {current} / {reference}")


def main() -> None:
    parser = argparse.ArgumentParser(description="运行 T-104 本机受控实验")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="打印脱敏 JSON")
    mode.add_argument("--write-snapshot", action="store_true", help="重算并更新网页快照")
    parser.add_argument("--scenario", choices=SCENARIOS, help="只运行一个情景")
    parser.add_argument("--against", choices=SCENARIOS, help="在另一份独立环境重跑对照情景")
    arguments = parser.parse_args()
    if arguments.against:
        if (
            not arguments.scenario
            or arguments.scenario == arguments.against
            or arguments.write_snapshot
        ):
            parser.error("--against requires a different --scenario and cannot write a snapshot")
        current, reference = run([arguments.scenario, arguments.against])["scenarios"]
        report = compare(current, reference)
        if arguments.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print_comparison(report)
        return
    if arguments.write_snapshot and arguments.scenario:
        parser.error("--write-snapshot requires all scenarios")
    data = run([arguments.scenario] if arguments.scenario else SCENARIOS)
    if arguments.write_snapshot:
        write_snapshot(SNAPSHOT, snapshot_text(data))
        print("已重算 web/t104-data.js")
    elif arguments.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print_report(data)


if __name__ == "__main__":
    main()
