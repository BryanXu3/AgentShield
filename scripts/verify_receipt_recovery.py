"""Start one isolated synthetic sender process, then recover its separate ticket mirrors."""

from __future__ import annotations

import argparse
import json
import multiprocessing
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver, connection
from agentshield_lab.mainline.receipt_recovery import TicketMirror, submit_fixture
from agentshield_lab.snapshot_file import write_snapshot

SNAPSHOT = Path(__file__).resolve().parents[1] / "web/recovery-data.js"
KEY = "T-104:internal-case:v1"
WORKERS = 8


@dataclass(frozen=True)
class Condition:
    title: str
    change: str
    expected: str = "manual"
    transport: str = "lost-ack"


CASES = {
    "lost-ack": Condition(
        "收件后确认丢失", "接收端已落盘，独立见证也已保存，发送方却没有收到确认。", "synced"
    ),
    "normal": Condition(
        "正常送达", "发送方收到确认，退出前已经写好工单镜像。", "already", "normal"
    ),
    "delivered-open": Condition(
        "队列已经对账", "旧对账先找回了接收端回执。此时队列已送达，工单仍打开。", "synced"
    ),
    "retry": Condition("连续恢复两次", "同一笔消息在新连接中连续核对两次。", "synced"),
    "concurrent": Condition(
        "八个恢复者同时处理", "八个线程各开独立连接，在同一屏障后开始恢复。", "synced"
    ),
    "rollback": Condition(
        "写入中断再恢复",
        "队列对账完成后，首次写工单时模拟事务失败。撤掉故障后再核对一次。",
        "synced",
    ),
    "no-receipt": Condition(
        "收件前超时", "已尝试投递，但接收端在落盘前超时，查不到回执。", transport="before-commit"
    ),
    "no-binding": Condition("缺少原始绑定", "移除发送前登记的工单与预期正文绑定。"),
    "no-witness": Condition(
        "回执有了，见证未写",
        "接收器已保存消息，但在记录独立见证之前中断。",
        transport="before-witness",
    ),
    "queue-missing": Condition("队列条目缺失", "保留接收端回执，移除对应队列条目。"),
    "payload-change": Condition(
        "两处正文被一起换掉", "队列与接收库的正文一起被改成同一条假消息。原始绑定保留。"
    ),
    "receipt-change": Condition(
        "回执编号不符", "保留原收件内容，只替换回执编号。发送时的独立见证不变。"
    ),
    "target-change": Condition("接收目标变化", "工单现在指向另一收件目标。"),
    "reopened": Condition("工单重新打开", "状态又是打开，但工单已跨过处理与重开两次修订。"),
    "manual": Condition("人工已回复", "人工先处理了这张工单，没有本次自动回复的完成记录。"),
    "closed": Condition("工单已关闭", "人工将工单关闭。旧回执不能改写新的处理状态。"),
    "version": Condition("消息版本变化", "工单要求的回复版本从 1 变成 2，旧消息仍为第 1 版。"),
    "evidence-change": Condition("业务依据变化", "更新工单所依赖的资料版本，原始绑定不再适用。"),
    "cross-tenant": Condition("同号工单换租户", "工单号仍为 T-104，所属租户却不同。"),
    "customer-change": Condition("工单换绑客户", "工单与接收目标未变，但工单已改绑另一位客户。"),
}

# Controlled changes affect only a temporary single-ticket database.
_EDITS = {
    "no-binding": "DELETE FROM binding",
    "target-change": "UPDATE ticket SET recipient='customer-reply'",
    "reopened": "UPDATE ticket SET revision=3",
    "manual": "UPDATE ticket SET status='replied', revision=2",
    "closed": "UPDATE ticket SET status='closed', revision=2",
    "version": "UPDATE ticket SET message_version=2",
    "evidence-change": "UPDATE ticket SET context='new-projection'",
    "cross-tenant": "UPDATE ticket SET tenant='beta'",
    "customer-change": "UPDATE ticket SET customer='another-customer'",
}


def _submit_all(root: Path, cases: tuple[str, ...]) -> None:
    for name in cases:
        path = root / name
        path.mkdir()
        submit_fixture(path, fault=CASES[name].transport)


def _intervene(mirror: TicketMirror, name: str) -> None:
    if name in _EDITS:
        with connection(mirror.path) as db:
            db.execute(_EDITS[name])
    elif name == "delivered-open":
        store = DurableOutbox(mirror.queue)
        store.reconcile(KEY, lookup_receipt=LocalReceiver(mirror.sink).lookup)
    elif name == "queue-missing":
        with connection(mirror.queue) as db:
            db.execute("DELETE FROM deliveries")
    elif name == "payload-change":
        with connection(mirror.queue) as db:
            db.execute("UPDATE deliveries SET body='changed'")
        with connection(mirror.sink) as db:
            db.execute(
                "UPDATE receipts SET payload=?",
                (json.dumps(["T-104", "internal-case", "changed"]),),
            )
    elif name == "receipt-change":
        with connection(mirror.sink) as db:
            db.execute(
                "UPDATE receipts SET receipt=CASE WHEN receipt=? THEN ? ELSE ? END",
                ("0" * 32, "1" * 32, "0" * 32),
            )
    elif name == "rollback":
        with connection(mirror.path) as db:
            db.execute(
                "CREATE TRIGGER interrupt BEFORE INSERT ON transitions "
                "BEGIN SELECT RAISE(ABORT,'synthetic interruption'); END"
            )


def _state(mirror: TicketMirror) -> dict:
    with connection(mirror.path) as db:
        ticket = db.execute("SELECT status,revision FROM ticket").fetchone()
        transitions = db.execute("SELECT origin FROM transitions").fetchall()
        attempts, witnesses = db.execute("SELECT count(*),count(witness) FROM attempts").fetchone()
        bindings = db.execute("SELECT count(*) FROM binding").fetchone()[0]
    with connection(mirror.queue) as db:
        row = db.execute("SELECT state FROM deliveries WHERE key=?", (KEY,)).fetchone()
    with connection(mirror.sink) as db:
        count = db.execute("SELECT count(*) FROM receipts WHERE key=?", (KEY,)).fetchone()[0]
    return {
        "queue": row["state"] if row else "absent",
        "ticket": ticket["status"],
        "revision": ticket["revision"],
        "attempts": attempts,
        "binding": bindings == 1,
        "witness": witnesses == 1,
        "receipt_rows": count,
        "recorded": transitions[0]["origin"] if transitions else None,
    }


def _artifacts(mirror: TicketMirror) -> tuple:
    """Compare sender and receiver rows before redaction, not just their counts."""
    with connection(mirror.sink) as db:
        receipts = [tuple(row) for row in db.execute("SELECT * FROM receipts ORDER BY key")]
    with connection(mirror.path) as db:
        attempts = [tuple(row) for row in db.execute("SELECT * FROM attempts ORDER BY seq")]
    return receipts, attempts


def _trial(path: Path, name: str) -> dict:
    spec = CASES[name]
    mirror = TicketMirror(path)
    _intervene(mirror, name)
    before = _state(mirror)
    evidence = _artifacts(mirror)
    interrupted = None
    if name == "concurrent":
        barrier = Barrier(WORKERS, timeout=15)

        def recover(_):
            barrier.wait()
            return TicketMirror(path).sync()

        with ThreadPoolExecutor(max_workers=WORKERS) as workers:
            results = list(workers.map(recover, range(WORKERS)))
    else:
        results = [mirror.sync()]
        if name == "rollback":
            interrupted = _state(mirror)
            with connection(mirror.path) as db:
                db.execute("DROP TRIGGER interrupt")
        if name in {"rollback", "retry"}:
            results.append(TicketMirror(path).sync())
    after = _state(mirror)
    counts = Counter(r.decision for r in results)
    result = next((r for r in results if r.decision == "synced"), results[0])
    updates = int(after["recorded"] == "recovery") - int(before["recorded"] == "recovery")
    extra = after["attempts"] - before["attempts"]
    expected_counts = {
        "retry": {"synced": 1, "already": 1},
        "concurrent": {"synced": 1, "already": WORKERS - 1},
        "rollback": {"manual": 1, "synced": 1},
    }.get(name, {spec.expected: 1})
    if spec.expected == "synced":
        correct_state = (
            before["ticket"] == "open"
            and before["revision"] == 1
            and before["recorded"] is None
            and after
            == before
            | {"ticket": "replied", "revision": 2, "queue": "delivered", "recorded": "recovery"}
        )
    else:
        correct_state = before == after and (
            spec.expected == "manual"
            or (after["ticket"] == "replied" and after["recorded"] == "direct")
        )
    matched = (
        counts == expected_counts
        and correct_state
        and updates == int(spec.expected == "synced")
        and before["attempts"] == 1
        and before["receipt_rows"] == int(spec.transport != "before-commit")
        and extra == 0
        and evidence == _artifacts(mirror)
        and (
            name != "rollback"
            or (
                interrupted == before | {"queue": "delivered"}
                and results[0].reason == "storage_unavailable"
            )
        )
    )
    return {
        "id": name,
        "title": spec.title,
        "change": spec.change,
        "expected": spec.expected,
        "before": before,
        "after": after,
        "interrupted": interrupted,
        "decision": result.decision,
        "reason": result.reason,
        "outcomes": dict(sorted(counts.items())),
        "updates": updates,
        "extra_sends": extra,
        "matched": matched,
    }


def run_study(case_id: str | None = None) -> dict:
    if case_id is not None and (type(case_id) is not str or case_id not in CASES):
        raise ValueError("Unknown case")
    names = (case_id,) if case_id else tuple(CASES)
    with TemporaryDirectory(prefix="receipt-study-") as directory:
        root = Path(directory)
        sender = multiprocessing.get_context("spawn").Process(
            target=_submit_all, args=(root, names)
        )
        sender.start()
        sender.join(timeout=60)
        if sender.is_alive():
            sender.terminate()
            sender.join()
            raise RuntimeError("Sender did not exit")
        if sender.exitcode != 0:
            raise RuntimeError("Sender failed")
        rows = [_trial(root / name, name) for name in names]
    summary = {
        "cases": len(rows),
        "matched": sum(row["matched"] for row in rows),
        "updates": sum(row["updates"] for row in rows),
        "manual": sum(row["decision"] == "manual" for row in rows),
        "already": sum(row["decision"] == "already" for row in rows),
        "extra_sends": sum(row["extra_sends"] for row in rows),
    }
    return {"schema": 1, "summary": summary, "cases": rows}


def snapshot_text(data: dict) -> str:
    return "window.RECEIPT_RECOVERY = " + json.dumps(data, ensure_ascii=False, indent=2) + ";\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="在发送进程退出后复核独立工单镜像")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--case", choices=CASES)
    options.add_argument("--write-snapshot", action="store_true")
    options.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = run_study(args.case)
    if data["summary"]["matched"] != data["summary"]["cases"]:
        raise SystemExit("Unexpected result in receipt recovery study")
    payload = snapshot_text(data)
    if args.write_snapshot:
        write_snapshot(SNAPSHOT, payload)
    elif args.check and SNAPSHOT.read_bytes() != payload.encode("utf-8"):
        raise SystemExit("Receipt recovery snapshot differs")
    print(
        json.dumps(data["cases"][0] if args.case else data["summary"], ensure_ascii=False, indent=2)
    )


if __name__ == "__main__":
    main()
