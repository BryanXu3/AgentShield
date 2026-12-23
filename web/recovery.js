(() => {
  "use strict";
  const root = document.getElementById("receipt-recovery");
  if (!root) return;
  const study = window.RECEIPT_RECOVERY;
  const node = (tag, text, className = "") => {
    const el = document.createElement(tag);
    el.className = className;
    el.textContent = text;
    return el;
  };
  const tickets = { open: "打开", replied: "已回复", closed: "已关闭" };
  const states = { delivered: "已送达", delivery_unknown: "送达未知", absent: "条目缺失" };
  const actions = { synced: "同步工单", already: "已有完成记录", manual: "保留人工复核" };
  const reasons = {
    matched: "原工单、接收目标、版本和正文均与绑定一致。队列与接收端的回执也通过独立见证核对。",
    recorded: "原有完成记录与本次回执一致，保留原来的工单修订号。",
    receipt_missing: "查不到回执。不能据此断言消息没有送达，先向接收端补查。",
    binding_missing: "没有发送前的原始绑定。仅凭当前消息和回执无法确认应更新哪一版工单。",
    witness_missing: "查到了收件记录，却缺少收件后另存的见证。保留原状，先核实回执来源。",
    queue_missing: "接收库里有记录，但缺少对应的投递条目，先查原队列。",
    body_mismatch: "两处正文虽然相同，却不符合发送前登记的摘要。先查原始投递内容。",
    receipt_mismatch: "回执与独立见证不一致。不能仅凭同一消息键认定送达。",
    target_changed: "原消息的收件目标已经不适用于当前工单。",
    revision_changed: "工单已重新打开。上一版的回执不能完成这一轮处理。",
    human_action: "工单已由人工处理。保留人工状态，不把它归给本次自动回复。",
    version_changed: "回复版本已经变化。查清新一版请求及其投递记录后再决定。",
    context_changed: "当前工单资料与发送前记录不一致。先核对客户、问题和业务依据。",
    ticket_mismatch: "编号相同也不能跨租户确认工单。先核实原工单的归属。",
  };
  const validState = (s) =>
    s && Object.hasOwn(tickets, s.ticket) && Object.hasOwn(states, s.queue)
    && Number.isInteger(s.receipt_rows) && Number.isInteger(s.revision);
  const validCase = (row) =>
    row && /^[a-z-]+$/.test(row.id) && Object.hasOwn(actions, row.decision)
    && Object.hasOwn(reasons, row.reason) && validState(row.before) && validState(row.after)
    && (!row.interrupted || validState(row.interrupted)) && row.matched === true
    && row.expected === row.decision && row.extra_sends === 0;
  root.hidden = false;
  if (
    study?.schema !== 1 || !Array.isArray(study.cases) || !study.cases.every(validCase)
    || study.summary?.cases !== study.cases.length
    || !study.cases.some((row) => row.id === "lost-ack")
  ) {
    root.textContent = "工单恢复快照缺失或核对失败。原始投递记录仍可查看。";
    return;
  }
  const stats = study.summary;
  const rows = new Map(study.cases.map((row) => [row.id, row]));
  const count = (key) => study.cases.filter((row) => row.decision === key).length;
  if (rows.size !== stats.cases || stats.matched !== rows.size || stats.extra_sends !== 0
      || count("manual") !== stats.manual || count("already") !== stats.already
      || count("synced") !== stats.updates) {
    root.textContent = "工单恢复汇总与明细不一致，请重新核对本机快照。";
    return;
  }
  root.innerHTML = [
    '<details id="rr-panel"><summary><span class="rr-title">',
    '<small id="rr-label"></small><strong>已收到回复，工单为什么还开着？</strong></span>',
    '<span id="rr-numbers"></span><span class="rr-arrow" aria-hidden="true"></span></summary>',
    '<div class="rr-content"><p>独立的发送进程退出后，恢复程序只查证和对账。它可以更新本机工单镜像，不会重发消息或改写<a href="#lost-ack">原始待同步记录</a>。</p>',
    '<div class="rr-control"><label for="rr-case">切换条件</label><select id="rr-case"></select>',
    '<div id="rr-picks" role="group" aria-label="常用恢复条件"></div></div>',
    '<div id="rr-live" aria-live="polite" aria-atomic="true">',
    '<p id="rr-change"></p><ol id="rr-path" aria-label="工单恢复步骤"></ol>',
    '<div id="rr-finding"><strong id="rr-result"></strong><p id="rr-reason"></p></div>',
    '<p id="rr-counts"></p></div>',
    '<details class="rr-method"><summary>核对依据与复算命令</summary>',
    '<p>发送前另存工单、业务依据和预期正文摘要。接收器落盘后，把队列条目与回执关联成一条独立见证。查到记录只表示它存在，还需核对内容和版本是否一致。</p>',
    '<p>新建的合成案例各自使用三份 SQLite 数据库。队列对账与镜像更新分开提交，不能保证跨库原子性。图中是离线复算记录，未接企业工单，不调用模型。</p>',
    '<code id="rr-command"></code></details></div></details>',
  ].join("");
  const $ = (name) => document.getElementById("rr-" + name);
  $("label").textContent = "独立恢复实验 · " + stats.cases + " 个条件";
  $("numbers").textContent = stats.updates + " 次同步　" + stats.already + " 次已有记录　"
    + stats.manual + " 次需人工";
  const select = $("case");
  const panel = $("panel");
  for (const [decision, label] of Object.entries(actions)) {
    const group = document.createElement("optgroup");
    group.label = label + " · " + count(decision);
    for (const row of rows.values()) {
      if (row.decision === decision) group.append(new Option(row.title, row.id));
    }
    select.append(group);
  }
  for (const [id, name] of [
    ["lost-ack", "确认丢失"], ["no-witness", "缺见证"], ["manual", "人工已处理"],
    ["concurrent", "并发"], ["rollback", "写入中断"],
  ]) {
    if (!rows.has(id)) continue;
    const button = node("button", name);
    button.type = "button";
    button.dataset.pick = id;
    button.addEventListener("click", () => choose(id));
    $("picks").append(button);
  }

  function stage(title, value, detail, className = "") {
    const item = node("li", "", className);
    item.append(node("small", title), node("strong", value), node("span", detail));
    $("path").append(item);
  }

  function display(row) {
    const {before, after, outcomes} = row;
    select.value = row.id;
    for (const el of $("picks").children) {
      el.setAttribute("aria-pressed", String(el.dataset.pick === row.id));
    }
    $("change").textContent = row.change;
    $("path").replaceChildren();
    const status = (s) => "工单" + tickets[s.ticket] + " · 修订 " + s.revision;
    stage("重启后核对", states[before.queue], status(before));
    stage("接收与证据", "回执 " + before.receipt_rows + " 条",
      (before.binding ? "有绑定" : "缺绑定") + " · " + (before.witness ? "有见证" : "缺见证"));
    if (row.interrupted) {
      stage("中断时已回滚", states[row.interrupted.queue], status(row.interrupted), "rr-paused");
    }
    stage("处理结束", states[after.queue], status(after));
    $("result").textContent = actions[row.decision];
    $("finding").dataset.outcome = row.decision;
    $("reason").textContent = row.interrupted
      ? "队列已完成对账，工单与完成记录一起回滚。再核对时只补一次工单，未重复投递。"
      : reasons[row.reason];
    const observed = [];
    if (outcomes.synced) observed.push("写入 " + outcomes.synced + " 次");
    if (outcomes.already) observed.push("只核对已有记录 " + outcomes.already + " 次");
    if (outcomes.manual) observed.push("暂缓 " + outcomes.manual + " 次");
    observed.push("额外发送 " + row.extra_sends + " 次");
    $("counts").textContent = observed.join("　·　");
    $("command").textContent =
      "uv run --locked python scripts/verify_receipt_recovery.py --case " + row.id;
  }

  function address() {
    return select.value === "lost-ack" ? "#receipt-recovery"
      : "#receipt-recovery?case=" + encodeURIComponent(select.value);
  }

  function title() {
    document.title = rows.get(select.value).title + " · 回执恢复 · 智御";
  }

  function choose(id) {
    display(rows.get(id) || rows.get("lost-ack"));
    history.replaceState(null, "", address());
    title();
  }

  let previous;
  function restore() {
    const [id, query] = location.hash.slice(1).split("?");
    if (id !== "receipt-recovery") {
      previous = location.hash;
      panel.open = false;
      return;
    }
    choose(new URLSearchParams(query).get("case"));
    panel.open = true;
    requestAnimationFrame(() => {
      if (panel.open) root.scrollIntoView({block: "start"});
    });
  }
  select.addEventListener("change", () => choose(select.value));
  panel.addEventListener("toggle", () => {
    if (panel.open) {
      if (location.hash !== address()) {
        previous = location.hash;
        history.replaceState(null, "", address());
      }
      title();
    } else if (location.hash.split("?")[0] === "#receipt-recovery") {
      history.replaceState(null, "", previous || "#wrong-region");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    }
  });
  display(rows.get("lost-ack"));
  window.addEventListener("hashchange", restore);
  restore();
})();
