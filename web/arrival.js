"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const local = location.protocol === "file:";
  $("home").hidden = local;
  $("docs").hidden = !local;
  const events = [
    {id:"A", time:100, name:"异常登录", kind:"login"},
    {id:"B", time:200, name:"读 500 行", kind:"read"},
    {id:"C", time:300, name:"异常登录", kind:"login"},
    {id:"D", time:400, name:"读 600 行", kind:"read"},
    {id:"E", time:500, name:"外连", kind:"egress"}
  ];
  const ids = events.map(event => event.id).join("");
  const examples = ["ABCDE", "AB|E|C|D", "AB|E|D|C", "E|D|C|B|A"];
  const defaultCase = "ABEDC-14";
  const data = window.EVENT_ARRIVAL;

  // The five events all fit the window and meet the rule's thresholds.
  function nearest(seen) {
    let login = "", pair = "";
    for (const {id,kind} of events) {
      if (!seen.has(id)) continue;
      if (kind === "login") login = id;
      if (kind === "read" && login) pair = login + id;
      if (kind === "egress" && pair) return pair + id;
    }
    return "";
  }

  function replay(order, mask) {
    const seen = new Set(), late = new Set(), history = new Set(), rows = [];
    let latest = 0, batch = "", delayed = 0;
    for (let i = 0; i < order.length; i++) {
      const id = order[i];
      const {time} = events[ids.indexOf(id)];
      seen.add(id);
      batch += id;
      if (time < latest) {
        late.add(id);
        delayed++;
      } else latest = time;
      if (i + 1 < order.length && !(mask & (1 << i))) continue;
      const current = nearest(seen);
      const added = history.has(current) ? "" : current;
      if (added) history.add(added);
      rows.push({batch, late:delayed, current, added});
      batch = "";
      delayed = 0;
    }
    return {rows, late, history};
  }

  function equal(actual, expected) {
    if (actual === expected) return true;
    if (!actual || !expected || typeof actual !== "object" || typeof expected !== "object" ||
        Array.isArray(actual) !== Array.isArray(expected)) return false;
    const keys = Object.keys(expected);
    return keys.length === Object.keys(actual).length &&
      (!Array.isArray(expected) || actual.length === expected.length) &&
      keys.every(k => Object.hasOwn(actual,k) && equal(actual[k],expected[k]));
  }

  // Reconstruct every prefix independently before displaying any SQLite observations.
  function validate(value) {
    const table = () => Array.from({length:5}, () => [0,0,0]);
    const check = {
      schema:"event-arrival/1", total:1920, counts:[0,0,0], byBatches:table(), byLate:table(),
      byOrder:{}, lateByOrder:{}, examples:{}, finalCDE:1920, replayNew:0
    };
    if (!value || value.schema !== check.schema || !value.byOrder) return false;
    const orders = Object.keys(value.byOrder);
    if (orders.length !== 120 || orders.some(s => [...s].sort().join("") !== ids)) return false;
    for (const order of orders) {
      check.byOrder[order] = [];
      for (let mask = 0; mask < 16; mask++) {
        const {rows,late,history} = replay(order,mask);
        const index = history.size - 1;
        check.counts[index]++;
        check.byBatches[rows.length - 1][index]++;
        check.byLate[late.size][index]++;
        check.byOrder[order].push(history.size);
        check.lateByOrder[order] = late.size;
        const key = rows.map(row => row.batch).join("|");
        if (examples.includes(key)) check.examples[key] = rows;
      }
    }
    return equal(value,check);
  }

  if (!validate(data)) {
    $("unavailable").hidden = false;
    $("retry").addEventListener("click", () => location.reload());
    return;
  }

  const fmt = n => n.toLocaleString("zh-CN");
  const links = [...$("case-list").querySelectorAll("a")];
  const scopes = [...$("scope").querySelectorAll("button")];
  const groupNames = Object.keys(data.byOrder).sort();
  let order, mask, experiment;
  let practice = false, choice = null, scope = "all";

  $("events").innerHTML = events.map(e => `<li><span>${e.time} 秒</span><b>${e.name}${e.id === "E" ? "<small> 25,000 B</small>" : ""}</b>
    <i data-event="${e.id}">${e.id}</i></li>`).join("");
  $("order").innerHTML = [...ids].map(first => `<optgroup label="${first} 先到">` +
    groupNames.filter(s => s.startsWith(first)).map(s =>
      `<option value="${s}">${s}</option>`).join("") + "</optgroup>").join("");
  $("cuts").innerHTML = [...ids].map((_,i) =>
    `<span class="ar-slot" role="img"></span>` + (i === 4 ? "" :
      `<button type="button" data-gap="${i}"><i aria-hidden="true"></i></button>`)).join("");
  $("replay").textContent = `120 种顺序 × 16 种分批，每种都在独立的临时 SQLite 库中实测。${fmt(data.finalCDE)} 种最终都匹配 C、D、E，原样重放每批后共新增 ${data.replayNew} 张案件。结果只适用于这五条合成日志。页面在本机按批复算并核对实测张数。`;

  function diagram() {
    const {rows,late} = experiment;
    $("order").value = order;
    $("late-count").textContent = data.lateByOrder[order];
    $("pack").textContent = mask ? "合为一批" : "逐条分批";
    $("paths").innerHTML = [...order].map((id,i) => {
      const x = 10 + ids.indexOf(id) * 20, y = 10 + i * 20;
      const tone = id === "E" ? "end" : late.has(id) ? "late" : "";
      return `<path class="${tone}" d="M${x} 0 C${x} 31 ${y} 33 ${y} 64"/>`;
    }).join("");
    $("cuts").querySelectorAll(".ar-slot").forEach((slot,i) => {
      const id = order[i];
      slot.textContent = id;
      slot.dataset.event = id;
      slot.classList.toggle("is-late",late.has(id));
      slot.setAttribute("aria-label", `第 ${i + 1} 条到达，${id}${late.has(id) ? "，迟到" : ""}`);
    });
    $("cuts").querySelectorAll("button").forEach((button,i) => {
      const split = Boolean(mask & (1 << i));
      const label = `${order[i]} 和 ${order[i + 1]} 之间分批`;
      button.setAttribute("aria-label",label);
      button.setAttribute("aria-pressed",String(split));
      button.title = `${order[i]} 与 ${order[i + 1]} ${split ? "合为一批" : "分为两批"}`;
    });
    $("batch-labels").innerHTML = rows.map(({batch},i) =>
      `<li data-size="${batch.length}" aria-label="第 ${i + 1} 批，${[...batch].join("、")}">第 ${i + 1} 批</li>`).join("");
  }

  function finding() {
    const {rows,history} = experiment;
    if (history.size === 3)
      return "先有 A、B 和外连 E。补到的 D 比 B 更接近 E，随后补到的 C 又比 A 更接近 D。每次换证据都另建一张，三张都指向 E。";
    if (history.has("ADE"))
      return "D 已到，最初能与它配对的只有 A。补到的 C 发生在 A 和 D 之间，离 D 更近，因而新建了第二张案件。";
    if (history.has("ABE")) {
      const c = rows.findIndex(row => row.batch.includes("C"));
      const d = rows.findIndex(row => row.batch.includes("D"));
      if (c < d)
        return "C 发生在 B 之后，不能与 B 配对，也不会拆掉已有的 A、B。直到 D 到达，才有更新的完整组合 C、D、E。";
      return "最初只有 A、B 能与 E 组成完整链。C 和 D 同批补到，直接改用 C、D、E，中间没有单独采用 A、D、E 的机会。";
    }
    if (rows.length === 1)
      return "五条日志同批到齐，只做一次关联。E 前最近的读取是 D，D 前最近的异常登录是 C，所以只建一张案件。";
    const first = rows.findIndex(row => row.added) + 1;
    return `第 ${first} 批首次凑齐三步，已经能选到 C、D、E。B 比 D 早，A 比 C 早，都无法取代这组匹配。`;
  }

  function report() {
    const {rows} = experiment;
    const count = data.byOrder[order][mask];
    const waiting = practice && choice === null;
    $("practice").setAttribute("aria-pressed",String(practice));
    $("questions").hidden = !waiting;
    $("evidence").hidden = $("results").hidden = waiting;
    $("feedback").hidden = choice === null;
    $("feedback").textContent = "";
    delete $("feedback").dataset.correct;
    if (choice !== null) {
      const correct = choice === count;
      $("feedback").dataset.correct = String(correct);
      $("feedback").textContent = (correct ? "答对了。" : "再看每批新增的一列。") +
        `共保留 ${count} 张三步案件，只发生过一次外连。`;
    }
    if (waiting) {
      for (const id of ["history-count","current","batches","finding","other-result"]) $(id).replaceChildren();
      return;
    }
    $("history-count").textContent = count;
    $("current").textContent = [...rows.at(-1).current].join(" → ");
    let previous = "";
    $("batches").innerHTML = rows.map(({batch,late,current,added},i) => {
      const chain = [...current].map((id,j) => previous && id !== previous[j] ?
        `<mark>${id}</mark>` : id).join('<span class="ar-arrow">→</span>');
      previous = current;
      const increment = added ? `<b aria-label="新增 ${added} 一张">+1</b>` : "—";
      return `<tr data-batch="${batch}" data-late="${late}" data-current="${current}" data-added="${added}">
        <th scope="row">${i + 1}</th><td>${batch}</td><td>${late}</td>
        <td>${chain || '<span class="ar-empty">未配齐</span>'}</td><td>${increment}</td></tr>`;
    }).join("");
    $("finding").textContent = finding();
    $("alternative").hidden = rows.length > 2;
    if (rows.length <= 2) {
      const individual = data.byOrder[order][15];
      const same = data.byOrder[order].filter(value => value === count).length;
      $("other-result").textContent = `${order} 的 16 种分批中，${same} 种保留 ${count} 张。逐条提交会保留 ${individual} 张。`;
      $("separate").hash = order + "-15";
    }
    distribution();
  }

  function distribution() {
    const batches = experiment.rows.length, late = experiment.late.size;
    scopes[1].textContent = `同为 ${batches} 批`;
    scopes[2].textContent = `同样迟到 ${late} 条`;
    for (const b of scopes) b.setAttribute("aria-pressed",String(b.dataset.scope === scope));
    const counts = scope === "batches" ? data.byBatches[batches - 1] :
      scope === "late" ? data.byLate[late] : data.counts;
    const total = counts.reduce((a,b) => a + b,0);
    $("bars").innerHTML = counts.map((n,i) =>
      `<li><span>${i + 1} 张</span><progress aria-hidden="true" value="${n}" max="${total}"></progress>
        <b>${fmt(n)} 种</b><span>${(n / total * 100).toFixed(2)}%</span></li>`).join("");
    $("population").textContent = `按选中条件的 ${fmt(total)} 种安排计算占比。每种只计一次。`;
  }

  function change(key, push = false) {
    const [sequence,number] = key.split("-");
    order = sequence;
    mask = Number(number);
    choice = null;
    experiment = replay(order,mask);
    if (location.hash !== "#" + key) {
      if (push) history.pushState(null,"","#" + key);
      else history.replaceState(null,"","#" + key);
    }
    for (const link of links) {
      if (link.hash === location.hash) link.setAttribute("aria-current","page");
      else link.removeAttribute("aria-current");
    }
    diagram();
    report();
  }

  function restore() {
    const key = location.hash.slice(1);
    const valid = /^[A-E]{5}-([0-9]|1[0-5])$/.test(key) && Object.hasOwn(data.byOrder,key.slice(0,5));
    change(valid ? key : defaultCase);
  }

  document.querySelector(".skip").addEventListener("click", event => {
    event.preventDefault();
    $("case-list").focus();
  });
  for (const link of [$("reverse"),$("separate")]) link.addEventListener("click",event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    change(link.hash.slice(1),true);
    $("case-list").focus();
    $("case-list").scrollIntoView({block:"start"});
  });
  $("order").addEventListener("change",event => change(event.target.value + "-" + mask,true));
  $("pack").addEventListener("click",() => change(order + "-" + (mask ? 0 : 15),true));
  $("cuts").addEventListener("click",event => {
    const button = event.target.closest("button[data-gap]");
    if (button) change(order + "-" + (mask ^ (1 << Number(button.dataset.gap))),true);
  });
  for (const button of scopes) button.addEventListener("click",() => {
    scope = button.dataset.scope;
    distribution();
  });
  $("practice").addEventListener("click",() => {
    practice = !practice;
    choice = null;
    report();
  });
  $("answers").addEventListener("click",event => {
    const button = event.target.closest("button[data-answer]");
    if (!button || !practice || choice !== null) return;
    choice = Number(button.dataset.answer);
    report();
    $("feedback").focus({preventScroll:true});
  });
  window.addEventListener("hashchange", restore);
  restore();
  $("arrival").hidden = false;
})();
