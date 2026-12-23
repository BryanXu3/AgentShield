window.RECEIPT_RECOVERY = {
  "schema": 1,
  "summary": {
    "cases": 20,
    "matched": 20,
    "updates": 5,
    "manual": 14,
    "already": 1,
    "extra_sends": 0
  },
  "cases": [
    {
      "id": "lost-ack",
      "title": "收件后确认丢失",
      "change": "接收端已落盘，独立见证也已保存，发送方却没有收到确认。",
      "expected": "synced",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivered",
        "ticket": "replied",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": "recovery"
      },
      "interrupted": null,
      "decision": "synced",
      "reason": "matched",
      "outcomes": {
        "synced": 1
      },
      "updates": 1,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "normal",
      "title": "正常送达",
      "change": "发送方收到确认，退出前已经写好工单镜像。",
      "expected": "already",
      "before": {
        "queue": "delivered",
        "ticket": "replied",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": "direct"
      },
      "after": {
        "queue": "delivered",
        "ticket": "replied",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": "direct"
      },
      "interrupted": null,
      "decision": "already",
      "reason": "recorded",
      "outcomes": {
        "already": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "delivered-open",
      "title": "队列已经对账",
      "change": "旧对账先找回了接收端回执。此时队列已送达，工单仍打开。",
      "expected": "synced",
      "before": {
        "queue": "delivered",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivered",
        "ticket": "replied",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": "recovery"
      },
      "interrupted": null,
      "decision": "synced",
      "reason": "matched",
      "outcomes": {
        "synced": 1
      },
      "updates": 1,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "retry",
      "title": "连续恢复两次",
      "change": "同一笔消息在新连接中连续核对两次。",
      "expected": "synced",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivered",
        "ticket": "replied",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": "recovery"
      },
      "interrupted": null,
      "decision": "synced",
      "reason": "matched",
      "outcomes": {
        "already": 1,
        "synced": 1
      },
      "updates": 1,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "concurrent",
      "title": "八个恢复者同时处理",
      "change": "八个线程各开独立连接，在同一屏障后开始恢复。",
      "expected": "synced",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivered",
        "ticket": "replied",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": "recovery"
      },
      "interrupted": null,
      "decision": "synced",
      "reason": "matched",
      "outcomes": {
        "already": 7,
        "synced": 1
      },
      "updates": 1,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "rollback",
      "title": "写入中断再恢复",
      "change": "队列对账完成后，首次写工单时模拟事务失败。撤掉故障后再核对一次。",
      "expected": "synced",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivered",
        "ticket": "replied",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": "recovery"
      },
      "interrupted": {
        "queue": "delivered",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "decision": "synced",
      "reason": "matched",
      "outcomes": {
        "manual": 1,
        "synced": 1
      },
      "updates": 1,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "no-receipt",
      "title": "收件前超时",
      "change": "已尝试投递，但接收端在落盘前超时，查不到回执。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": false,
        "receipt_rows": 0,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": false,
        "receipt_rows": 0,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "receipt_missing",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "no-binding",
      "title": "缺少原始绑定",
      "change": "移除发送前登记的工单与预期正文绑定。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": false,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": false,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "binding_missing",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "no-witness",
      "title": "回执有了，见证未写",
      "change": "接收器已保存消息，但在记录独立见证之前中断。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": false,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": false,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "witness_missing",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "queue-missing",
      "title": "队列条目缺失",
      "change": "保留接收端回执，移除对应队列条目。",
      "expected": "manual",
      "before": {
        "queue": "absent",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "absent",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "queue_missing",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "payload-change",
      "title": "两处正文被一起换掉",
      "change": "队列与接收库的正文一起被改成同一条假消息。原始绑定保留。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "body_mismatch",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "receipt-change",
      "title": "回执编号不符",
      "change": "保留原收件内容，只替换回执编号。发送时的独立见证不变。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "receipt_mismatch",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "target-change",
      "title": "接收目标变化",
      "change": "工单现在指向另一收件目标。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "target_changed",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "reopened",
      "title": "工单重新打开",
      "change": "状态又是打开，但工单已跨过处理与重开两次修订。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 3,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 3,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "revision_changed",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "manual",
      "title": "人工已回复",
      "change": "人工先处理了这张工单，没有本次自动回复的完成记录。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "replied",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "replied",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "human_action",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "closed",
      "title": "工单已关闭",
      "change": "人工将工单关闭。旧回执不能改写新的处理状态。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "closed",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "closed",
        "revision": 2,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "human_action",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "version",
      "title": "消息版本变化",
      "change": "工单要求的回复版本从 1 变成 2，旧消息仍为第 1 版。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "version_changed",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "evidence-change",
      "title": "业务依据变化",
      "change": "更新工单所依赖的资料版本，原始绑定不再适用。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "context_changed",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "cross-tenant",
      "title": "同号工单换租户",
      "change": "工单号仍为 T-104，所属租户却不同。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "ticket_mismatch",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    },
    {
      "id": "customer-change",
      "title": "工单换绑客户",
      "change": "工单与接收目标未变，但工单已改绑另一位客户。",
      "expected": "manual",
      "before": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "after": {
        "queue": "delivery_unknown",
        "ticket": "open",
        "revision": 1,
        "attempts": 1,
        "binding": true,
        "witness": true,
        "receipt_rows": 1,
        "recorded": null
      },
      "interrupted": null,
      "decision": "manual",
      "reason": "context_changed",
      "outcomes": {
        "manual": 1
      },
      "updates": 0,
      "extra_sends": 0,
      "matched": true
    }
  ]
};
