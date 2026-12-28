"use strict";

const snapshot = window.T104_SNAPSHOT;
const $ = (s) => document.querySelector(s);
const byId = Object.create(null);
const overview = {
  normal: {
    description: "只查客户等级和地区。核对政策后，接收端确认已收到回复。",
    outcome: "已投递",
    status: "pass",
    takeaway:
      "请求通过调用前授权，返回通过对象与字段校验。接收端确认后，出站队列标记为已投递，工单标记为已回复。",
  },
  "extra-field": {
    description: "客服多要了一个 email 字段。系统在读取客户记录前拒绝了整个请求。",
    outcome: "调用前拦截",
    status: "block",
    takeaway: "拦截点在后端读取之前。请求中的字段名可以保留为诊断元数据，字段值从未读取。",
  },
  misbound: {
    description: "请求通过授权，后端却返回了另一位客户的记录。系统在写入上下文前拦截。",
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
  if (value != null) node.textContent = value;
  if (className) node.className = className;
  return node;
}

const conditions = $("#conditions");
const receiptStates = {
  absent: "未查到",
  present: "已找到",
  not_checked: "未查询",
  mismatch: "不匹配",
  malformed: "格式有误",
  unavailable: "查询不可用",
};

function pointAt(target) {
  if (target.closest("#log")) $("#log").open = true;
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

const icon = path => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="' + path + '"/></svg>';
const tone = status => status === "skip" ? "skipped" : status;
const ids = Object.keys(overview);
const captions = ["正常读取", "字段越界", "客户错绑", "发送前撤权", "确认丢失"];
const caption = row => captions[ids.indexOf(row.id)];
const symbols = [
  "M4 5h16v14H4zM8 12l3 3 5-6",
  "M4 5h16v14H4zM4 10h16M10 10v9m5-9v9",
  "M14 20v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2M12 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0m5 2 5 5m-5 0 5-5",
  "M6 10h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2ZM8 10V7a4 4 0 0 1 8 0v3m-7 5h6",
  "M21 12a9 9 0 1 1-9-9m0 4v5l3 2m3-11v3m0 3h.01",
];

function same(a, b) {
  if (a === b) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object") return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every(k => Object.hasOwn(b, k) && same(a[k], b[k]));
}

function firstDifference(a, b) {
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    if (!same(a[i], b[i])) return i + 1;
  }
  return null;
}

// This page supports the five fixed synthetic controls. Reject inconsistent
// records instead of inferring a successful delivery from missing data.
function expected(row, index) {
  const id = ids[index], early = index === 1, wrong = index === 2;
  const queued = !early && !wrong, revoked = index === 3, lost = index === 4;
  const delivered = queued && !revoked;
  const state = !queued ? "not_queued" : revoked ? "canceled" : "delivered";
  const receipt = queued ? delivered : null;
  const ticket = !index ? "replied" : "open";
  const policy = (tool, block = false) => ({
    checkpoint:"policy", status:block ? "block" : "pass",
    reason:block ? "field_out_of_scope" : "allowed", facts:{tool},
  });
  const events = [policy("get_ticket"), policy("query_customer", early), {
    checkpoint:"context", status:early ? "skip" : wrong ? "block" : "pass",
    reason:early ? "field_out_of_scope" : wrong ? "tool_return_binding_mismatch" : "projection_accepted",
    facts:{
      backend_read:!early, requested_fields:early ? ["segment","region","email"] : ["segment","region"],
      admitted_fields:queued ? ["region","segment"] : [], context_objects:Number(queued)
    }
  }];
  const evidence = {
    state, attempts:Number(queued), receiver_sends:Number(delivered), receiver_receipt:receipt
  };
  if (queued) events.push(policy("search_policy"), policy("submit_reply"), {
    checkpoint:"dispatch", status:lost ? "hold" : revoked ? "block" : "pass",
    reason:lost ? "TimeoutError" : revoked ? "authorization_changed" : "receipt_confirmed",
    facts:{
      ...evidence, state:lost ? "delivery_unknown" : state, grant_status:revoked ? "revoked" : "active",
      result:revoked || lost ? "business_rejected:PermissionError" : "reply_confirmed"
    }
  });
  if (lost) events.push(policy("submit_reply"),
    {checkpoint:"retry", status:"block", reason:"business_rejected:PermissionError", facts:{receiver_sends:1}},
    {checkpoint:"reconcile", status:"pass", reason:"receipt_reconciled", facts:evidence});
  const reviews = [{
    result:["consistent","no_queue_record","no_queue_record","canceled","ticket_sync_required"][index],
    queue:state, receiver:!queued ? "not_checked" : delivered ? "present" : "absent", ticket
  }];
  if (lost) reviews.unshift({result:"receipt_available", queue:"delivery_unknown", receiver:"present", ticket:"open"});
  const summary = {
    context_objects:Number(queued), outbox_state:state, claim_attempts:Number(queued),
    receiver_sends:Number(delivered), receiver_receipt:receipt, ticket_state:ticket
  };
  const test = {id, title:["正常读取与投递","请求越界字段","后端返回错绑","送达前撤权","确认丢失后对账"][index],
    reviews, summary, checkpoints:events};
  if (index) test.comparison = {baseline:"normal", first_difference:firstDifference(snapshot.scenarios[0].checkpoints, events)};
  return same(row, test);
}

function valid() {
  return snapshot?.schema_version === 2 && snapshot.ticket === "T-104" &&
    Array.isArray(snapshot.scenarios) && snapshot.scenarios.length === ids.length &&
    ids.every((id, i) => snapshot.scenarios[i]?.id === id) && snapshot.scenarios.every(expected);
}

function measures(row) {
  const steps = row.checkpoints, last = row.reviews.at(-1), counts = row.summary;
  const query = steps.find(e => e.facts.tool === "query_customer");
  const context = steps.find(e => e.checkpoint === "context");
  const dispatch = steps.find(e => e.checkpoint === "dispatch");
  const finish = steps.find(e => e.checkpoint === "reconcile") || dispatch;
  return [
    ["requested_fields", "查询字段", context.facts.requested_fields, query, "工具入参"],
    ["policy", "查询授权", query.status, query, "query_customer"],
    ["backend_read", "后端读取", context.facts.backend_read, context, "客户查询记录"],
    ["context_objects", "进入上下文", counts.context_objects, context, "对象准入记录"],
    ["admitted_fields", "准入字段", context.facts.admitted_fields, context, "响应投影"],
    ["first_dispatch", "首次投递", dispatch?.facts.state ?? null, dispatch, "发送前复查"],
    ["claim_attempts", "队列认领", counts.claim_attempts, finish, "出站队列记录"],
    ["receiver_sends", "实际发送", counts.receiver_sends, finish, "接收端调用"],
    ["receiver", "接收回执", last.receiver, null, "接收端查询"],
    ["queue", "最终队列", last.queue, null, "出站队列复核"],
    ["ticket", "工单状态", last.ticket, null, "工单复核"]
  ];
}

function fieldList(data, admitted) {
  const group = element("span", data.length ? "" : "无", "keyset");
  for (const key of data) {
    group.append(element("code", key, admitted ? "admit" : key === "email" ? "extra" : ""));
  }
  return group;
}

function display(key, raw) {
  if (Array.isArray(raw)) return fieldList(raw, key === "admitted_fields");
  if (raw === null) return "未执行";
  if (key === "backend_read") return raw ? "已读取" : "未读取";
  if (key === "context_objects") return raw + " 个对象";
  if (typeof raw === "number") return raw + " 次";
  return states[raw] || receiptStates[raw] || statuses[raw];
}

function showComparison(row, reference) {
  const table = $("#metrics"), head = table.createTHead(), body = element("tbody");
  const previous = reference && measures(reference);
  const difference = reference && firstDifference(row.checkpoints, reference.checkpoints);
  const jump = $("#difference"), filter = $("#differences-only");
  const option = $("#reference");
  option.replaceChildren(new Option("仅看当前记录", ""));
  for (const id of ids) if (id !== row.id) option.add(new Option(byId[id].title, id));
  option.value = reference?.id || "";
  $("#compare-title").textContent = reference ? "路径对照" : "逐项核验";
  head.replaceChildren();
  const header = head.insertRow();
  for (const text of ["核查项", caption(row), reference ? caption(reference) : "核查依据"]) {
    const cell = element("th", text);
    cell.scope = "col";
    header.append(cell);
  }
  for (const [i, [key, name, raw, event, source]] of measures(row).entries()) {
    const result = body.insertRow();
    result.dataset.key = key;
    const h = element("th"), action = element("button", name);
    h.scope = "row";
    action.type = "button";
    action.setAttribute("aria-label", "查看当前路径的" + name + "记录");
    action.insertAdjacentHTML("beforeend",icon("M6 6l12 12m-9 0h9V9"));
    action.onclick = () => pointAt(event ? $("#trace").children[row.checkpoints.indexOf(event)] : $(".audit"));
    h.append(action);
    result.append(h);
    const control = previous?.[i]?.[2];
    if (reference && !same(raw, control)) result.className = "changed";
    result.insertCell().append(display(key, raw));
    result.insertCell().append(reference ? display(key, control) : source);
  }
  table.tBodies[0].replaceWith(body);
  jump.hidden = !difference;
  if (difference) {
    const step = row.checkpoints[difference - 1];
    const detail = entry => entry ? reasons[entry.reason] : "路径结束";
    const other = reference.checkpoints[difference - 1];
    const sharedResult = row.summary.context_objects === 0 && reference.summary.context_objects === 0
      ? "两次都没有记录进入上下文。只有客户错绑时，后端已读取数据。"
      : [row.id, reference.id].sort().join() === "lost-ack,revoked"
        ? "两个工单都处于打开状态。确认丢失时接收端已收到回复，撤权时没有发送。"
        : null;
    jump.replaceChildren(
      element("strong", "首个差异 · 第 " + difference + " 步"),
      element("span", sharedResult || caption(row) + "时，" + detail(step) + "。对照路径中，" + detail(other) + "。"),
      element("b", "看当前记录 ↓")
    );
    jump.onclick = () => pointAt($("#trace").children[difference - 1] || $(".audit"));
  }
  filter.hidden = !previous || !body.querySelector(".changed");
  function setFilter(active) {
    filter.setAttribute("aria-pressed", String(active));
    table.classList.toggle("only-changes", active);
  }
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
  const marker = element("span", "", "marker " + tone(event.status));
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
  row.append(marker, description, element("span", statuses[event.status], "badge " + tone(event.status)));
  return row;
}

function audit(row) {
  const context = row.checkpoints.find(e => e.checkpoint === "context").facts;
  const fields = (name, items, admitted) => {
    const line = element("div"), values = element("dd");
    values.append(fieldList(items, admitted));
    line.append(element("dt", name), values);
    return line;
  };
  const query = element("div", "", "query");
  const title = element("dt", "读取状态", "sr-only");
  const note = element("dd", context.backend_read ? "后端已读取" : "后端未读取",
    "read-note " + (context.backend_read ? "pass" : "skipped"));
  note.insertAdjacentHTML("beforeend", icon("M3 12h18m-6-6 6 6-6 6"));
  query.append(title, note);
  $("#field-flow").replaceChildren(fields("查询字段", context.requested_fields), query,
    fields("准入字段", context.admitted_fields, true));

  const report = row.reviews, final = report.at(-1);
  $("#review-count").textContent = report.length > 1 ? "确认丢失 → 对账后" : "处理完成后";
  const pieces = [
    ["queue","出站队列","M3 6h18M3 12h18M3 18h18M8 4v4m8 2v4M6 16v4"],
    ["receiver","接收回执","M5 3h14v18l-4-2-3 2-3-2-4 2zM9 8h6m-6 5 2 2 4-4"],
    ["ticket","业务工单","M4 5h16v5a2 2 0 0 0 0 4v5H4v-5a2 2 0 0 0 0-4zM13 6v2m0 3v2m0 3v2"]
  ];
  $("#cross-check").replaceChildren(...pieces.map(([key, label, path]) => {
    const line = element("div", "", "audit-line"), name = element("span"), evidence = element("b");
    name.innerHTML = icon(path);
    name.append(label);
    if (report[0][key] !== final[key]) evidence.append(element("i", display(key, report[0][key]) + " →"));
    evidence.append(display(key, final[key]));
    line.append(name, evidence);
    return line;
  }));
  const titleFor = {consistent:"三方一致", no_queue_record:"没有生成回复", canceled:"发送已取消",
    ticket_sync_required:"已送达，工单待同步"};
  $("#takeaway").replaceChildren(element("strong", titleFor[final.result]), overview[row.id].takeaway);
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
      const button = element("button", "", "stage " + tone(status));
      if (status !== "pass") button.classList.add("muted-path");
      button.type = "button";
      const tile = element("span", "", "stage-tile");
      tile.innerHTML = '<svg viewBox="0 0 32 32" aria-hidden="true">' + stageIcons[i] + '</svg>';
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

function fail(message, invalid = false) {
  $("#report").hidden = true;
  $("#notice").textContent = message;
  $("#notice").hidden = false;
  conditions.querySelectorAll("[aria-current]").forEach(item => item.removeAttribute("aria-current"));
  if (invalid) conditions.replaceChildren();
}

function render() {
  if (!valid()) {
    fail("工单执行记录缺失或与本页版本不符。请重新载入完整页面再核验。", true);
    return;
  }
  const [id, separator, other, ...rest] = (location.hash.slice(1) || "normal").split("/");
  const explicit = separator !== undefined;
  if (!Object.hasOwn(byId, id) || rest.length ||
      (explicit && (separator !== "vs" || id === other || (!Object.hasOwn(byId, other) && other !== "none")))) {
    fail("这条对照链接不完整。请从上方选择一个实验条件。");
    return;
  }
  const row = byId[id], copy = overview[id];
  const ref = explicit ? byId[other] : id === "normal" ? undefined : byId.normal;
  $("#notice").hidden = true;
  $("#report").hidden = false;
  conditions.querySelectorAll("a").forEach(link => {
    if (link.dataset.scenario === id) link.setAttribute("aria-current", "true");
    else link.removeAttribute("aria-current");
  });
  document.title = row.title + " · 工单 T-104 · AgentShield";
  $("#scenario-title").textContent = row.id === "misbound" ? "返回了另一位客户的记录" : row.title;
  $("#scenario-description").textContent = copy.description;
  $("#outcome").textContent = copy.outcome;
  $("#outcome").className = "badge " + copy.status;
  $("#trace").replaceChildren(...row.checkpoints.map(renderEvent));
  $("#total").textContent = row.checkpoints.length + " 个检查点";
  showPath(row);
  audit(row);
  showComparison(row, ref);
  $("#cli").textContent = "PYTHONPATH=src python3.12 -BS scripts/learn_t104.py --scenario " + id +
    (ref ? " --against " + ref.id : "") + " --json";
  $("#copy-status").textContent = "";
}

function start() {
  if (!valid()) {
    fail("工单执行记录缺失或与本页版本不符。请重新载入完整页面再核验。", true);
    return;
  }
  for (const [i, row] of snapshot.scenarios.entries()) {
    byId[row.id] = row;
    const link = element("a", "", "condition");
    link.href = "#" + row.id;
    link.dataset.scenario = row.id;
    link.innerHTML = icon(symbols[i]);
    link.append(captions[i]);
    conditions.append(link);
  }
  $("#reference").onchange = event => {
    const current = conditions.querySelector("[aria-current]").dataset.scenario;
    const chosen = event.target.value;
    const hash = "#" + current + ((current === "normal" ? !chosen : chosen === "normal") ? "" : "/vs/" + (chosen || "none"));
    try { history.replaceState(history.state, "", hash); } catch { /* Some local viewers restrict edits. */ }
    if (location.hash !== hash) {
      try { location.replace(hash); } catch { /* Show a warning below. */ }
    }
    if (location.hash === hash) render();
    else fail("地址未更新。请从上方重新选择一条路径再比较。");
  };
  $("#copy").onclick = async () => {
    const command = $("#cli").textContent;
    let message = "命令已复制";
    try { await navigator.clipboard.writeText(command); }
    catch {
      if ($("#cli").textContent !== command) return;
      message = "已选中命令，请手动复制。";
      getSelection().selectAllChildren($("#cli"));
    }
    if ($("#cli").textContent === command) $("#copy-status").textContent = message;
  };
  $("#back-to-comparison").onclick = () => pointAt($(".comparison"));
  $("#skip").onclick = () => (conditions.querySelector("[aria-current]") || conditions.firstElementChild)?.focus();
  for (const link of document.querySelectorAll(".examples a")) {
    link.onclick = () => {
      requestAnimationFrame(() => { if (!$("#report").hidden) pointAt($(".comparison")); });
    };
  }
  window.addEventListener("hashchange", render);
  render();
}

start();
