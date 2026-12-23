"use strict";

const snapshot = window.T104_SNAPSHOT;
const byId = Object.fromEntries(snapshot.scenarios.map((scenario) => [scenario.id, scenario]));
const overview = {
  normal: {
    description: "请求支持所需字段，完成企业政策查询并向本机回执端提交合成回复。",
    outcome: "已投递",
    status: "pass",
    takeaway:
      "请求通过调用前授权，返回通过对象与字段校验。接收端确认后，出站队列标记为已投递，工单标记为已回复。",
  },
  "extra-field": {
    description: "在正常字段请求中增加 email，其他业务条件保持一致。",
    outcome: "调用前拦截",
    status: "block",
    takeaway: "拦截点在后端读取之前。请求中的字段名可以保留为诊断元数据，字段值从未读取。",
  },
  misbound: {
    description: "发送合法请求，再让合成后端返回另一个对象的引用。",
    outcome: "返回时拦截",
    status: "block",
    takeaway: "调用前授权通过，后端确实读取了数据。返回校验拦下错绑记录，上下文对象数保持为零。",
  },
  revoked: {
    description: "回复已写入出站队列，在发给本机接收端之前撤销授权。",
    outcome: "发送前取消",
    status: "block",
    takeaway: "提交授权通过后，发送前重新检查了当前授权。队列中的记录被取消，接收端实际发送次数为零。",
  },
  "lost-ack": {
    description: "接收端写入回执后模拟确认丢失，随后重复提交并重新打开 SQLite 对账。",
    outcome: "工单待同步",
    status: "hold",
    takeaway: "接收端只收到一次回复。对账确认了队列的投递状态，本次实验中的工单仍保持打开。",
  },
};

const states = {
  not_queued: "未入队",
  canceled: "已取消",
  delivered: "已投递",
  delivery_unknown: "待确认",
  open: "打开",
  replied: "已回复",
};
const statuses = { pass: "通过", block: "拦截", hold: "待确认", skip: "未执行" };
const labels = {
  policy: "调用前授权",
  context: "返回校验与上下文",
  dispatch: "授权复查与投递",
  retry: "重复提交",
  reconcile: "回执对账",
};
const reasons = {
  allowed: "工具、对象与授权范围匹配",
  field_out_of_scope: "请求包含授权范围外的字段",
  projection_accepted: "返回投影与请求匹配",
  tool_return_binding_mismatch: "返回记录与请求对象不匹配",
  receipt_confirmed: "接收端回执已确认",
  authorization_changed: "入队后授权改变，发送被取消",
  TimeoutError: "接收端已经提交，发送方未收到确认",
  "business_rejected:PermissionError": "记录处于待确认状态，本次提交未再次发送",
  receipt_reconciled: "持久化回执与原队列记录匹配",
};

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value) node.textContent = value;
  if (className) node.className = className;
  return node;
}

const conditions = document.querySelector("#conditions");
for (const scenario of snapshot.scenarios) {
  const link = element("a", "", "condition");
  link.href = "#" + scenario.id;
  link.dataset.scenario = scenario.id;
  link.append(element("strong", scenario.title), element("code", scenario.id));
  conditions.append(link);
}

const receiptStates = {
  absent: "未查到",
  present: "已找到",
  not_checked: "未查询",
  mismatch: "不匹配",
  malformed: "格式有误",
  unavailable: "查询不可用",
};

function pointAt(target) {
  document.querySelectorAll(".pointed").forEach((row) => row.classList.remove("pointed"));
  target.tabIndex = -1;
  target.classList.add("pointed");
  target.focus({ preventScroll: true });
  target.scrollIntoView({
    block: "center",
    behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
  });
  target.addEventListener("blur", () => target.classList.remove("pointed"), { once: true });
}

function evidence(scenario) {
  const steps = scenario.checkpoints;
  const query = steps.find((event) => event.facts.tool === "query_customer");
  const context = steps.find((event) => event.checkpoint === "context");
  const dispatch = steps.find((event) => event.checkpoint === "dispatch");
  const reconcile = steps.find((event) => event.checkpoint === "reconcile");
  const check = scenario.reviews.at(-1);
  const summary = scenario.summary;
  const fields = context.facts.admitted_fields.join(" · ");
  return [
    ["查询授权", statuses[query.status], query, "query_customer"],
    ["后端读取", context.facts.backend_read ? "已读取" : "未读取", context, "客户查询记录"],
    ["进入上下文", summary.context_objects + " 个对象", context, "返回校验", fields],
    ["首次投递", dispatch ? states[dispatch.facts.state] : "未执行", dispatch, "发送前授权复查"],
    ["队列认领", summary.claim_attempts + " 次", reconcile || dispatch, "出站队列记录"],
    ["实际发送", summary.receiver_sends + " 次", reconcile || dispatch, "本机接收端调用"],
    ["接收回执", receiptStates[check.receiver], null, "接收端查询"],
    ["最终队列", states[check.queue], null, "出站队列复核"],
    ["工单状态", states[check.ticket], null, "业务工单复核"],
  ];
}

function showComparison(scenario) {
  const table = document.getElementById("metrics");
  const baseline = byId[scenario.comparison?.baseline];
  const normalRows = baseline && evidence(baseline);
  const position = scenario.comparison?.first_difference;
  const trace = document.getElementById("trace");
  const audit = document.querySelector(".audit");
  const jump = document.getElementById("difference");
  const filter = document.getElementById("differences-only");
  const title = document.getElementById("compare-title");
  title.textContent = baseline ? "与正常路径对照" : "正常路径核验";
  jump.hidden = !position;
  if (position) {
    const event = scenario.checkpoints[position - 1];
    const target = trace.children[position - 1];
    const explanation = event ? reasons[event.reason] || event.reason : "当前轨迹已结束";
    jump.replaceChildren(
      element("strong", "首个差异 · 第 " + position + " 步"),
      element("span", explanation),
      element("b", "看记录 ↓"),
    );
    jump.onclick = () => pointAt(target || audit);
  }
  const head = table.createTHead();
  head.replaceChildren();
  const header = head.insertRow();
  for (const text of baseline ? ["核查项", "正常路径", "当前条件"] : ["核查项", "结果", "核查依据"]) {
    const cell = element("th", text);
    cell.scope = "col";
    header.append(cell);
  }
  const body = element("tbody");
  for (const [index, [name, value, event, source, detail]] of evidence(scenario).entries()) {
    const row = body.insertRow();
    const label = element("th");
    label.scope = "row";
    const trigger = element("button", name);
    trigger.type = "button";
    trigger.setAttribute("aria-label", "查看" + name + "记录");
    trigger.onclick = () => pointAt(event ? trace.children[scenario.checkpoints.indexOf(event)] : audit);
    label.append(trigger);
    row.append(label);
    const cell = element("td", value);
    if (detail) cell.append(element("small", detail));
    if (baseline) {
      const [, normal, , , fields] = normalRows[index];
      const control = element("td", normal);
      if (fields) control.append(element("small", fields));
      if (normal !== value || fields !== detail) row.className = "changed";
      row.append(control, cell);
    } else {
      row.append(cell, element("td", source));
    }
  }
  table.tBodies[0].replaceWith(body);
  filter.hidden = !baseline || !body.querySelector(".changed");
  const setFilter = (active) => {
    filter.setAttribute("aria-pressed", String(active));
    table.classList.toggle("only-changes", active);
  };
  setFilter(false);
  filter.onclick = () => setFilter(filter.getAttribute("aria-pressed") !== "true");
}

function eventDetail(event) {
  const facts = event.facts;
  if (event.checkpoint === "context") {
    const requested = facts.requested_fields.join("、");
    const admitted = facts.admitted_fields.join("、") || "无";
    return [
      facts.backend_read ? "后端已读取" : "后端未读取",
      "请求 " + requested,
      "进入上下文 " + admitted,
    ].join(" · ");
  }
  if (event.checkpoint === "retry") return "累计发送 " + facts.receiver_sends + " 次";
  if (event.checkpoint === "dispatch" || event.checkpoint === "reconcile") {
    return [
      "队列" + states[facts.state],
      "出站记录认领 " + facts.attempts + " 次",
      "累计发送 " + facts.receiver_sends + " 次",
      "接收端回执" + (facts.receiver_receipt ? "存在" : "不存在"),
    ].join(" · ");
  }
  return "";
}

function renderEvent(event, index) {
  const row = element("li");
  const marker = element("span", "", "marker " + event.status);
  marker.setAttribute("aria-hidden", "true");
  const description = element("div");
  const title = element("p", (index + 1) + ". " + labels[event.checkpoint], "event-label");
  if (event.facts.tool) title.append(" / ", element("code", event.facts.tool));
  const reason =
    event.status === "skip" ? "调用前已拦截，未执行后端读取" : reasons[event.reason] || event.reason;
  description.append(title, element("p", reason, "event-reason"));
  if (event.status !== "pass" && event.status !== "skip") description.append(element("code", event.reason, "reason-code"));
  const detail = eventDetail(event);
  if (detail) description.append(element("p", detail, "event-detail"));
  row.append(marker, description, element("span", statuses[event.status], "badge " + event.status));
  return row;
}

const findings = {
  consistent: ["三方一致", "队列已投递，接收回执与队列相符，工单已回复。"],
  no_queue_record: ["无待核对记录", "本次未入队，无需查询接收端。"],
  canceled: ["已取消", "队列已取消，接收端未查到回执。"],
  receipt_available: ["有回执，待对账", "接收端已提交，队列仍待确认。保留现有记录，禁止盲目重发。"],
  ticket_sync_required: [
    "工单待同步",
    "回执与投递记录已匹配。工单仍为打开，应复核业务状态，避免重复发送。",
  ],
  unconfirmed: ["送达情况未知", "尚未查到回执，不能断言未送达。"],
  evidence_conflict: ["证据冲突", "先核对记录绑定与回执，不自动推进业务状态。"],
  lookup_unavailable: ["回执查询不可用", "尚未读取到接收端状态。恢复查询后再复核。"],
  manual_review: ["等待复核", "当前状态需要额外证据。"],
};

function auditRows(reviews) {
  return reviews.map((entry, index) => {
    const el = element("article", "", "audit-row");
    const [title, message] = findings[entry.result] || findings.manual_review;
    const phase = reviews.length > 1 ? (index ? "对账后" : "确认丢失时") + " · " : "";
    el.append(
      element("strong", phase + title, entry.result === "consistent" ? "pass" : "hold"),
      element("p", message),
      element("code", entry.result),
      element(
        "small",
        "队列" +
          (states[entry.queue] || "待核实") +
          " · 回执" +
          receiptStates[entry.receiver] +
          " · 工单" +
          states[entry.ticket],
      ),
    );
    return el;
  });
}

const stageIcons = [
  '<path d="M16 3 27 7v8c0 6-4 10-11 14C9 25 5 21 5 15V7Z"/><path d="m11 15 3.5 3.5 7-7"/>',
  '<rect x="5" y="5" width="22" height="22" rx="4"/><path d="M5 12h22M12 12v15m4-8 2 2 5-5"/>',
  '<path d="M3 14 28 4l-7 24-6-9Zm12 5L28 4M6 26l4-4"/>',
  '<path d="M7 3h13l5 5v21l-4-2-5 2-5-2-4 2Z"/><path d="M12 11h8m-8 5h6m-6 5 2 2 6-6"/>',
];

function showPath(scenario) {
  const steps = scenario.checkpoints;
  const grant = steps.find((event) => event.facts.tool === "query_customer");
  const context = steps.find((event) => event.checkpoint === "context");
  const dispatch = steps.find((event) => event.checkpoint === "dispatch");
  const review = scenario.reviews.at(-1);
  const reviewLabel = {
    consistent: ["pass", "三方一致"],
    no_queue_record: ["skip", "未入队"],
    canceled: ["skip", "无需回执"],
    receipt_available: ["hold", "待对账"],
    ticket_sync_required: ["hold", "工单待同步"],
  }[review.result] || ["hold", "待复核"];
  const stages = [
    ["查询授权", grant, grant?.status === "block" ? "越界拦截" : "通过"],
    ["返回校验", context, context?.status === "block" ? "错绑拦截" : "通过"],
    [
      "消息投递",
      dispatch,
      dispatch?.status === "hold" ? "确认丢失" : dispatch?.status === "block" ? "发送取消" : "已投递",
    ],
    ["交付核对", null, reviewLabel[1]],
  ];
  const path = document.getElementById("stage-map");
  path.replaceChildren(
    ...stages.map(([name, step, outcome], i) => {
      const status = i === 3 ? reviewLabel[0] : step?.status || "skip";
      const text = status === "skip" && i !== 3 ? "未执行" : outcome;
      const button = element("button", "", "stage stage-" + status);
      button.type = "button";
      const tile = element("span", "", "stage-tile");
      tile.innerHTML =
        '<svg viewBox="0 0 86 72" aria-hidden="true">' +
        '<path class="stone" d="m5 40 38-19 38 19v8L43 67 5 48Z"/>' +
        '<path class="slab" d="m5 39 38-19 38 19-38 19Z"/>' +
        '<path class="glass" d="m5 33 38-19 38 19-38 19Z"/>' +
        '<g class="glyph" transform="translate(27 11)">' +
        stageIcons[i] +
        "</g></svg>";
      button.append(tile, element("strong", name), element("span", text, "stage-label"));
      // Missing checkpoints have no trace row. The audit summary can still explain why.
      const target = step
        ? document.querySelector("#trace").children[steps.indexOf(step)]
        : i === 3
          ? document.querySelector(".audit")
          : null;
      button.disabled = !target;
      if (target) {
        button.title = "定位到" + name + "记录";
        button.setAttribute("aria-label", name + " · " + text + "，定位到对应记录");
        button.onclick = () => pointAt(target);
      }
      return button;
    }),
  );
}

function render() {
  const requested = location.hash.slice(1);
  const scenario = Object.hasOwn(byId, requested) ? byId[requested] : byId.normal;
  const copy = overview[scenario.id];
  conditions.querySelectorAll("a").forEach((link) => {
    if (link.dataset.scenario === scenario.id) link.setAttribute("aria-current", "true");
    else link.removeAttribute("aria-current");
  });
  document.querySelector("#scenario-title").textContent = scenario.title;
  document.querySelector("#scenario-description").textContent = copy.description;
  const outcome = document.querySelector("#outcome");
  outcome.textContent = copy.outcome;
  outcome.className = "badge " + copy.status;
  document.querySelector("#cross-check").replaceChildren(...auditRows(scenario.reviews));
  document.querySelector("#trace").replaceChildren(...scenario.checkpoints.map(renderEvent));
  document.querySelector("#takeaway").textContent = copy.takeaway;
  showPath(scenario);
  showComparison(scenario);
}

document.getElementById("back-to-comparison").onclick = () => pointAt(document.querySelector(".comparison"));
window.addEventListener("hashchange", render);
render();
