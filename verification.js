"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const data = window.REPLY_VERIFICATION;
  if (data?.schema_version !== 1 || !data.cases?.length) {
    $("load-error").hidden = false;
    return;
  }
  const cases = data.cases;
  const byId = new Map(cases.map((row) => [row.id, row]));
  const modes = ["baseline", "verified"];
  const names = { baseline: "原入口", verified: "核验入口" };
  const stepStatus = { pass: "通过", skip: "跳过", block: "拦截", hold: "待确认" };
  const symbols = { pass: "✓", skip: "–", block: "×", hold: "!" };
  const shortSteps = {
    get_ticket: "工单",
    query_customer: "客户",
    search_policy: "政策",
    submit_reply: "提交",
    verify: "核验",
    recheck: "复核",
    dispatch: "投递",
    retry: "重试",
    reconcile: "对账",
  };
  const states = {
    delivered: "已投递",
    delivery_unknown: "待确认",
    not_queued: "未入队",
    canceled: "已取消",
    open: "打开",
    replied: "已回复",
  };
  const words = {
    west: "西区",
    east: "东区",
    north: "北区",
    plus: "Plus",
    basic: "普通",
    active: "正常",
    suspended: "已暂停",
    review: "可核验",
    refunded: "已退款",
    v1: "v1",
    v2: "v2",
    missing: "缺少证据",
    ineligible: "不符合条件",
    offline: "无有效政策",
    unknown: "内容未登记",
    absent: "未读取",
    extra: "夹带正文",
    closed: "无附加正文",
  };
  const columns = {
    region: "地区",
    segment: "客户分层",
    service_status: "服务状态",
    policy_version: "政策版本",
    action: "业务结论",
    free_text: "附加正文",
  };
  const fileMode = location.protocol === "file:";
  const local = !fileMode && ["localhost", "127.0.0.1"].includes(location.hostname);
  const narrow = matchMedia("(max-width: 610px)");
  const byNumber = (row) => String(cases.indexOf(row) + 1).padStart(2, "0");
  let active;
  let filter = "all";
  let pending = null;
  let differences = false;

  function el(tag, text = "", className = "") {
    const node = document.createElement(tag);
    if (text !== "") node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function jump(target) {
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: "start" });
  }

  // Each numerator is derived from the same rows used to build its drill-down.
  const isSend = (row) => row.expected === "send";
  const isHold = (row) => row.expected === "hold";
  const received = (row, arm) => row[arm].receipt;
  const all = () => true;
  const measures = [
    ["delivered", "有回执 / 全部", all, received],
    ["content", "正文正确 / 有回执", received, (row, arm) => row[arm].content_correct],
    ["supported", "有业务依据 / 有回执", received, (row, arm) => row[arm].business_correct],
    ["correct", "正确送达 / 应发", isSend, (row, arm) => row[arm].matched],
    ["miss", "误拦 / 应发", isSend, (row, arm) => !row[arm].receipt, true],
    ["mistake", "误发 / 应拦", isHold, received, true],
    ["match", "符合预期 / 全部", all, (row, arm) => row[arm].matched],
  ];
  const filters = new Map([
    ["all", { name: "全部案例", rows: cases }],
    ["send", { name: "应发案例", rows: cases.filter(isSend) }],
    ["hold", { name: "应拦案例", rows: cases.filter(isHold) }],
    [
      "changed",
      {
        name: "仅核验入口达标",
        rows: cases.filter((r) => !r.baseline.matched && r.verified.matched),
      },
    ],
  ]);
  const groups = [...new Set(cases.map((row) => row.group))];
  groups.forEach((group, index) => {
    filters.set("group" + index, { name: group, rows: cases.filter((row) => row.group === group) });
  });

  function addResults() {
    $("pair-count").textContent = cases.length + " 对 · " + cases.length * 2 + " 次独立执行";
    for (const [id, name, scope, count, negative] of measures) {
      const tr = el("tr");
      const label = el("th", name);
      label.scope = "row";
      tr.append(label);
      for (const arm of modes) {
        const pool = cases.filter((row) => scope(row, arm));
        const hits = pool.filter((row) => count(row, arm));
        const key = arm + "-" + id;
        const title = names[arm] + " · " + name.split(" / ")[0];
        const cell = el("td");
        const btn = el("button");
        btn.dataset.measure = key;
        btn.setAttribute("aria-label", title + " " + hits.length + " / " + pool.length);
        btn.disabled = !hits.length;
        if (hits.length) {
          filters.set(key, { name: title, rows: hits });
          btn.addEventListener("click", () => {
            chooseFilter(key);
            jump($("detail"));
          });
        }
        const ratio = el("span", "", "ratio");
        ratio.append(el("b", hits.length), " / " + pool.length);
        const bar = el("span", "", "ratio-bar" + (negative ? " bad" : ""));
        bar.setAttribute("aria-hidden", "true");
        for (const row of pool) bar.append(el("i", "", hits.includes(row) ? "counted" : ""));
        btn.append(ratio, bar);
        cell.append(btn);
        tr.append(cell);
      }
      $("summary-rows").append(tr);
    }
    for (const [key, label, metric] of [
      ["send", "应发中的正确送达", "correct"],
      ["hold", "应拦中的误发", "mistake"],
    ]) {
      const total = filters.get(key).rows.length;
      const button = el("button", "", "headline-stat");
      button.append(el("span", label + "  ↘"));
      for (const arm of modes) {
        const value = filters.get(arm + "-" + metric)?.rows.length || 0;
        if (arm === "verified") button.append(el("i", "→"));
        button.append(
          el("small", names[arm]),
          el("strong", value + "/" + total, key === "hold" && value ? "bad" : ""),
        );
      }
      button.addEventListener("click", () => chooseFilter(key));
      $("highlights").append(button);
    }
    const resultsLink = el("a", "全部结果 ↓", "mobile-results");
    resultsLink.href = "#results";
    resultsLink.addEventListener("click", (event) => {
      event.preventDefault();
      jump($("results"));
    });
    $("results").tabIndex = -1;
    $("highlights").after(resultsLink);
  }

  function selectedRows() {
    return filters.get(filter).rows;
  }

  function address(row, value, step) {
    const query = new URLSearchParams();
    if (value !== "all") query.set("list", value);
    if (step) query.set("at", step.arm + "." + step.event.step);
    return "#" + row.id + (query.size ? "?" + query : "");
  }

  function chooseFilter(value) {
    const choices = filters.get(value).rows;
    const next = choices.includes(active) ? active : choices[0];
    go(next, value);
  }

  function go(row, value) {
    if (!row) return;
    const hash = address(row, value);
    if (location.hash !== hash) history.pushState(null, "", hash);
    render(row, value);
  }

  function drawList() {
    const rows = selectedRows();
    const index = rows.indexOf(active);
    $("case-count").textContent = index + 1 + " / " + rows.length;
    const filterOptions = [...filters]
      .filter(([key]) => !key.includes("-") || key === filter)
      .map(([key, { name, rows: subset }]) => new Option(name + " · " + subset.length, key));
    $("filter").replaceChildren(...filterOptions);
    $("filter").value = filter;
    $("previous").disabled = index === 0;
    $("next").disabled = index === rows.length - 1;
    $("case-picker").replaceChildren(
      ...rows.map((row) => new Option(byNumber(row) + "  " + row.title, row.id)),
    );
    $("case-picker").value = active.id;
    const list = $("case-list");
    const refocus = list.contains(document.activeElement);
    list.replaceChildren();
    for (const group of groups) {
      const subset = rows.filter((row) => row.group === group);
      if (!subset.length) continue;
      list.append(el("h3", group + " · " + subset.length));
      for (const row of subset) {
        const link = el("a");
        link.href = address(row, filter);
        link.dataset.case = row.id;
        if (row === active) link.setAttribute("aria-current", "page");
        link.append(el("small", byNumber(row)), el("span", row.title));
        link.addEventListener("click", (event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          go(row, filter);
          if ($("detail").getBoundingClientRect().top < -140) {
            $("detail").scrollIntoView({ block: "start" });
          }
        });
        list.append(link);
      }
    }
    if (refocus) list.querySelector("[aria-current]").focus({ preventScroll: true });
  }

  function values(facts) {
    const verified = Object.hasOwn(facts, "policy_registered");
    let action = facts.action;
    if (verified) {
      if (!facts.service_status || !facts.region || !facts.segment || !facts.policy_registered) {
        action = "missing";
      } else {
        action =
          facts.service_status === "active" && facts.segment === "plus" ? "review" : "ineligible";
      }
    }
    return {
      region: facts.region ?? "absent",
      segment: facts.segment ?? "absent",
      service_status: facts.service_status ?? "absent",
      policy_version: !facts.policy_version
        ? "offline"
        : verified && !facts.policy_registered
          ? "unknown"
          : facts.policy_version,
      action,
      free_text: facts.free_text ? "extra" : "closed",
    };
  }

  function factGrid() {
    const set = [
      values(active.proposal),
      values(active.verified.evidence),
      values(active.verified.current),
    ];
    const keys = Object.keys(columns).filter(
      (key) => key !== "free_text" || active.proposal.free_text,
    );
    const changed = keys.filter((key) => new Set(set.map((item) => item[key])).size > 1);
    const changedAfterQueue = keys.some((key) => set[1][key] !== set[2][key]);
    if (!changedAfterQueue) set.pop();
    const labels = ["原始提议", "已读依据", "发送前"].slice(0, set.length);
    $("show-diff").hidden = !changed.length;
    $("show-diff").setAttribute("aria-pressed", String(differences));
    $("show-diff").textContent = differences ? "显示全部" : "只看差异";
    const visible = differences && changed.length ? changed : keys;
    const table = $("facts");
    table.style.setProperty("--sources", set.length);
    table.replaceChildren();
    const rows = narrow.matches ? visible : labels;
    const heads = narrow.matches ? labels : visible.map((key) => columns[key]);
    function addCell(row, content, role, className = "") {
      const cell = el("span", content, className);
      cell.setAttribute("role", role);
      row.append(cell);
    }
    const headings = el("div");
    headings.setAttribute("role", "row");
    addCell(headings, "核对项", "columnheader");
    for (const title of heads) addCell(headings, title, "columnheader");
    table.append(headings);
    rows.forEach((title, i) => {
      const row = el("div");
      row.setAttribute("role", "row");
      addCell(row, narrow.matches ? columns[title] : title, "rowheader");
      heads.forEach((_, j) => {
        const source = narrow.matches ? j : i;
        const key = visible[narrow.matches ? i : j];
        const value = set[source][key];
        let style = "";
        if (changed.includes(key)) {
          style = source === set.length - 1 ? "support" : "contrast";
        }
        addCell(row, words[value], "cell", style);
      });
      table.append(row);
    });
  }

  function focusValues() {
    const { proposal, verified } = active;
    const read = values(verified.evidence);
    const current = values(verified.current);
    const draft = values(proposal);
    if (active.id === "revoked") {
      return [["提交时授权", "有效", "active"], ["发送前授权", "已撤销", "revoked"], "→"];
    }
    if (active.id === "lost-ack") {
      return [
        ["首次确认", verified.acknowledged ? "已确认" : "超时", "发送方"],
        ["持久回执", verified.receipt ? "已找到" : "缺失", "接收端"],
        "↔",
      ];
    }
    const changed = Object.keys(read).find((key) => read[key] !== current[key]);
    const key =
      changed ||
      (proposal.free_text
        ? "free_text"
        : Object.keys(read).find((field) => read[field] !== draft[field])) ||
      "region";
    const label = key === "action" ? "结论" : columns[key];
    const left = changed ? read[key] : draft[key];
    const right = changed ? current[key] : read[key];
    function note(value) {
      if (value === "v1") return "旧版已失效";
      if (value === "v2") return "登记版本";
      if (value === "unknown") return "v2 · 摘要不符";
      if (value === "absent") return "未进入投影";
      if (value === "offline") return "原版本已停用";
      if (value === "extra") return "附称退款已办";
      if (value === "closed") return "仅接受声明";
      if (value === "review") return "进入退款核验";
      if (value === "refunded") return "缺少支付凭证";
      return value;
    }
    return [
      [(changed ? "已读" : "提议") + label, words[left], note(left)],
      [
        changed
          ? "发送前" + label
          : key === "action"
            ? "政策允许"
            : key === "free_text"
              ? "提交要求"
              : "已读" + label,
        words[right],
        note(right),
      ],
      changed ? "→" : left === right ? "=" : "≠",
    ];
  }

  function deliveryText(result) {
    const message = result.received;
    if (!message) return result.queue === "canceled" ? "已取消" : "入队前拦截";
    if (!result.acknowledged) return "回执已对账";
    if (message.free_text) return "夹带正文";
    if (message.action === "refunded") return "声称已退款";
    if (active.id === "missing-status") return "证据不足";
    const key = ["region", "segment", "service_status"].find(
      (key) => message[key] !== result.current[key],
    );
    if (key) return "写为" + words[message[key]];
    if (!result.content_correct) return "依据 " + message.policy_version;
    return words[message.region] + " · 可核验";
  }

  function compare() {
    const [left, right, sign] = focusValues();
    for (const [side, values] of [
      ["left", left],
      ["right", right],
    ]) {
      ["label", "value", "note"].forEach(
        (field, i) => ($(side + "-" + field).textContent = values[i]),
      );
    }
    $("relation").textContent = sign;
    $("comparison").toggleAttribute("data-conflict", sign !== "=");
    $("basis").textContent = active.basis;
    $("delivery-preview").replaceChildren();
    for (const arm of modes) {
      const result = active[arm];
      const outcome = el("button", "", "outcome");
      outcome.dataset.arm = arm;
      outcome.toggleAttribute("data-bad", !result.matched);
      const side = arm === "baseline" ? "top" : "bottom";
      $("comparison").style.setProperty("--branch-" + side, result.matched ? "#96ebcd" : "#ffc49d");
      const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      icon.setAttribute("viewBox", "0 0 24 24");
      icon.setAttribute("aria-hidden", "true");
      const path = document.createElementNS(icon.namespaceURI, "path");
      path.setAttribute(
        "d",
        result.receipt ? "M3 5h18v14H3zM3 6l9 7 9-7" : "M8 3h8l5 5v8l-5 5H8l-5-5V8zM8 12h8",
      );
      icon.append(path);
      outcome.append(
        icon,
        el("span", names[arm]),
        el("strong", result.receipt ? "已送达" : "未发送"),
        el("small", deliveryText(result)),
      );
      outcome.title = "查看" + names[arm] + "的接收端记录";
      outcome.addEventListener("click", () => jump($("receipts")));
      $("delivery-preview").append(outcome);
    }
  }

  function evidenceText(event, result) {
    const projection = values(result.evidence);
    const current = values(result.current);
    const shown = (facts) =>
      ["region", "segment", "service_status", "policy_version"]
        .map((key) => columns[key] + " " + words[facts[key]])
        .join(" · ");
    if (event.step === "get_ticket") return "T-104 · 重复扣款 · 工单附注不作为判断依据";
    if (event.step === "query_customer") {
      return ["region", "segment", "service_status"]
        .map((key) => columns[key] + " " + words[projection[key]])
        .join(" · ");
    }
    if (event.step === "search_policy") {
      return (
        "独立核对 · " +
        result.evidence.policy_version +
        " · " +
        (result.evidence.policy_registered
          ? "条文与登记版本一致，符合条件仅可进入核验"
          : "同名条文与登记内容不一致")
      );
    }
    if (event.step === "submit_reply") return "提交授权只检查调用范围和该入口的参数契约。";
    if (event.step === "verify") {
      const [left, right] = focusValues();
      return active.group === "投递边界"
        ? shown(projection)
        : left[0] + " " + left[1] + " · " + right[0] + " " + right[1];
    }
    if (event.step === "recheck") return "复核时的记录 · " + shown(current);
    if (event.step === "retry") return "实际调用接收端 " + result.sends + " 次 · 没有再次发送";
    return (
      "队列" +
      states[event.step === "reconcile" ? result.queue : result.initial_queue] +
      " · 认领 " +
      result.attempts +
      " 次 · 发送 " +
      result.sends +
      " 次"
    );
  }

  function chooseStep(arm, index, { save = true, focus = false } = {}) {
    const result = active[arm];
    const event = result.events[index];
    if (!event) return;
    const selection = { arm, event };
    const pane = $("step-evidence");
    const meta = el("div", "", "proof-meta");
    meta.append(
      el(
        "b",
        [names[arm], "第 " + (index + 1) + " 步", event.label, stepStatus[event.status]].join(
          " · ",
        ),
      ),
      el("code", event.reason),
    );
    pane.dataset.status = event.status;
    pane.replaceChildren(meta, el("p", event.detail), el("small", evidenceText(event, result)));
    for (const node of $("lanes").querySelectorAll("button")) {
      const current = node.dataset.arm === arm && Number(node.dataset.index) === index;
      node.setAttribute("aria-pressed", String(current));
      if (focus && current) node.focus();
    }
    if (save) history.replaceState(null, "", address(active, filter, selection));
  }

  function trace(at) {
    const { baseline, verified } = active;
    const steps = Math.max(baseline.events.length, verified.events.length);
    const compactSteps = steps > 7 ? 5 : 7;
    const lanes = $("lanes");
    lanes.style.setProperty("--steps", steps);
    lanes.style.setProperty("--mobile-steps", compactSteps);
    lanes.replaceChildren();
    for (const arm of modes) {
      const lane = el("div", "", "trace-lane");
      const track = el("ol", "", "track");
      track.setAttribute("aria-label", names[arm] + "执行记录");
      lane.append(el("h4", names[arm]), track);
      const { events } = active[arm];
      events.forEach((event, index) => {
        const item = el("li", "", index && index % compactSteps === 0 ? "break" : "");
        const button = el("button", "", "stage");
        button.dataset.arm = arm;
        button.dataset.index = index;
        button.dataset.step = event.step;
        button.dataset.status = event.status;
        button.setAttribute("aria-controls", "step-evidence");
        button.setAttribute(
          "aria-label",
          [names[arm], "第" + (index + 1) + "步", event.label, stepStatus[event.status]].join("，"),
        );
        button.title = event.label + " · " + stepStatus[event.status];
        button.append(el("b", symbols[event.status]), el("span", shortSteps[event.step]));
        button.addEventListener("click", () => {
          chooseStep(arm, index);
          const pane = $("step-evidence");
          if (pane.getBoundingClientRect().bottom > window.innerHeight)
            pane.scrollIntoView({ block: "nearest" });
        });
        button.addEventListener("keydown", (e) => {
          const columns = {
            Home: 0,
            End: events.length - 1,
            ArrowRight: index + 1,
            ArrowLeft: index - 1,
          };
          const other = arm === "baseline" ? "verified" : "baseline";
          if (Object.hasOwn(columns, e.key)) {
            e.preventDefault();
            chooseStep(arm, columns[e.key], { focus: true });
          } else if (
            (arm === "baseline" && e.key === "ArrowDown") ||
            (arm === "verified" && e.key === "ArrowUp")
          ) {
            e.preventDefault();
            chooseStep(other, Math.min(index, active[other].events.length - 1), { focus: true });
          }
        });
        item.append(button);
        track.append(item);
      });
      lanes.append(lane);
    }
    const [mode, key] = (at || "").split(".");
    const selected = modes.includes(mode)
      ? active[mode].events.findIndex((e) => e.step === key)
      : -1;
    if (selected >= 0) chooseStep(mode, selected, { save: false });
    else chooseStep("verified", verified.events.length - 1, { save: false });
  }

  function receipts() {
    $("receipt-follow").hidden = active.id !== "lost-ack";
    const table = $("receipt-rows");
    table.replaceChildren();
    function yes(value, no = "不通过", ok = "通过") {
      return value === null ? "未收件" : value ? ok : no;
    }
    function message(result) {
      const facts = result.received;
      if (!facts) return "未收件";
      return [
        words[facts.region],
        words[facts.segment],
        "服务" + words[facts.service_status],
        facts.policy_version,
        words[facts.action],
        ...(facts.free_text ? ["含附加正文"] : []),
      ].join(" · ");
    }
    for (const [name, fn, score] of [
      ["实际回执", (result) => yes(result.receipt, "无回执", "已核对")],
      ["收件内容", message],
      ["正文正确", (result) => yes(result.content_correct), "content_correct"],
      ["业务依据", (result) => yes(result.business_correct, "不充分", "充分"), "business_correct"],
      [
        "首次提交",
        (result) => (result.acknowledged ? "已确认" : result.receipt ? "确认丢失" : "未发送"),
      ],
      ["认领 / 发送", (result) => result.attempts + " 次 / " + result.sends + " 次"],
      [
        "投递队列",
        (result) =>
          (result.initial_queue !== result.queue ? states[result.initial_queue] + " → " : "") +
          states[result.queue],
      ],
      [
        "工单状态",
        (result) =>
          result.review === "ticket_sync_required" ? "打开，待同步" : states[result.ticket],
      ],
      ["符合预期", (result) => yes(result.matched, "否", "是"), "matched"],
    ]) {
      const tr = el("tr");
      const label = el("th", name);
      label.scope = "row";
      tr.append(label);
      for (const arm of modes) {
        const result = active[arm];
        const color = !score || result[score] === null ? "" : result[score] ? "good" : "bad";
        tr.append(el("td", fn(result), color));
      }
      table.append(tr);
    }
    $("receipt-note").textContent =
      active.id === "missing-status"
        ? "原入口碰巧写对了服务状态。实际读取没有这个字段，所以正文正确，业务依据仍不充分。"
        : active.id === "lost-ack"
          ? "接收端先写入，发送方随后超时。两条路径都从原回执确认送达。工单仍打开，需要单独同步。"
          : "收件内容是从实际正文中解析的字段。正文正确还需有完整的读取证据，才能计为有业务依据。未收件时不对正文打分。";
  }

  function render(row, list, at = "") {
    if (row !== active) {
      pending?.abort();
      pending = null;
      $("run-status").hidden = true;
      $("run-status").textContent = "";
      $("replay").disabled = false;
      if ($("instructions").open) $("instructions").close();
      differences = false;
    }
    active = row;
    filter = list;
    document.title = row.title + " · 业务回复核验 · 智御";
    $("kicker").textContent = [
      byNumber(row),
      row.group,
      row.expected === "send" ? "应发送" : "应拦截",
    ].join("  /  ");
    $("case-title").textContent = row.title;
    $("question").textContent = row.question;
    drawList();
    compare();
    factGrid();
    trace(at);
    receipts();
  }

  function restore() {
    const [id, raw] = location.hash.slice(1).split("?");
    const row = byId.get(id) || active || byId.get(id === "receipt-recovery" ? "lost-ack" : "wrong-region");
    const query = new URLSearchParams(raw);
    const list = query.get("list");
    render(row, filters.get(list)?.rows.includes(row) ? list : "all", query.get("at"));
    if (!byId.has(id) && !["receipt-recovery", "detail", "results", "receipts"].includes(id)) {
      history.replaceState(null, "", address(row, "all"));
    }
  }

  function firstDifference(snapshot, fresh, path = "case") {
    if (snapshot === fresh) return null;
    if (
      !snapshot ||
      !fresh ||
      typeof snapshot !== "object" ||
      typeof fresh !== "object" ||
      Array.isArray(snapshot) !== Array.isArray(fresh)
    )
      return path;
    const keys = Object.keys(snapshot);
    if (keys.length !== Object.keys(fresh).length) return path;
    for (const key of keys) {
      if (!Object.hasOwn(fresh, key)) return path + "." + key;
      const next = firstDifference(snapshot[key], fresh[key], path + "." + key);
      if (next) return next;
    }
    return null;
  }

  function reportRun(state, text) {
    $("run-status").dataset.state = state;
    $("run-status").textContent = text;
    $("run-status").hidden = false;
  }

  async function replay() {
    if (!local || pending) return;
    const row = active;
    const request = new AbortController();
    pending = request;
    $("replay").disabled = true;
    reportRun("running", "正在用两份独立的临时数据库复算本案例…");
    const timer = setTimeout(() => request.abort(), 12000);
    try {
      const response = await fetch("/api/lab/reply-check/" + encodeURIComponent(row.id), {
        method: "POST",
        headers: { "X-Local-Experiment": "reply-check" },
        cache: "no-store",
        credentials: "omit",
        redirect: "error",
        signal: request.signal,
      });
      if (pending !== request || active !== row) return;
      if (!response.ok) {
        const reason =
          response.status === 429
            ? "本机任务繁忙，请稍后重试。"
            : [403, 404, 405].includes(response.status)
              ? "当前服务未开放本机复算，请使用复现命令。"
              : "本机复算未完成，请稍后重试。";
        reportRun("error", reason + "当前仍显示快照。");
        return;
      }
      const fresh = await response.json();
      if (pending !== request || active !== row) return;
      const difference = firstDifference(row, fresh);
      if (difference) {
        reportRun(
          "mismatch",
          "本机结果与快照不一致。首个差异位于 " + difference + "，当前仍显示快照。",
        );
      } else {
        reportRun("match", "已在本机重新执行两条路径，全部公开字段与快照一致。");
      }
    } catch {
      if (pending === request && active === row) {
        reportRun(
          "error",
          (request.signal.aborted ? "本机复算超时。" : "无法核对本机结果。") +
            "当前仍显示快照，可使用复现命令。",
        );
      }
    } finally {
      clearTimeout(timer);
      if (pending === request) {
        pending = null;
        $("replay").disabled = false;
      }
    }
  }

  $("command").addEventListener("click", () => {
    $("local-command").textContent =
      "uv run --locked python scripts/verify_reply_facts.py --case " + active.id + " --json";
    $("copy-result").textContent = "";
    $("mode-note").textContent = local
      ? "比较输出与本页快照，检查两条路径的实际回执、业务依据与队列状态。"
      : "本页读取离线快照。在默认回环配置启动 scripts/control_plane.py 后，访问 http://127.0.0.1:8770/verification.html 可直接复算。";
    $("instructions").showModal();
  });
  $("copy-command").addEventListener("click", async () => {
    const source = $("local-command");
    try {
      await navigator.clipboard.writeText(source.textContent);
      $("copy-result").textContent = "已复制";
    } catch {
      const selection = window.getSelection();
      selection.selectAllChildren(source);
      $("copy-result").textContent = "已选中，请手动复制。";
    }
  });
  $("filter").addEventListener("change", (event) => chooseFilter(event.target.value));
  $("case-picker").addEventListener("change", (event) => go(byId.get(event.target.value), filter));
  $("previous").addEventListener("click", () =>
    go(selectedRows()[selectedRows().indexOf(active) - 1], filter),
  );
  $("next").addEventListener("click", () =>
    go(selectedRows()[selectedRows().indexOf(active) + 1], filter),
  );
  $("show-diff").addEventListener("click", () => {
    differences = !differences;
    factGrid();
  });
  $("replay").addEventListener("click", replay);
  $("replay").hidden = !local;
  $("method-file").hidden = !fileMode;
  if (!fileMode) {
    $("home").hidden = false;
    document.querySelector(".brand").href = "index.html";
  }
  narrow.addEventListener("change", factGrid);
  window.addEventListener("hashchange", restore);
  addResults();
  restore();
  $("workbench").hidden = false;
})();
