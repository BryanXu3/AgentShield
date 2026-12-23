/* Control-plane operations require a session. The preview uses public synthetic cases. */
"use strict";
(() => {
  if (!document.querySelector('meta[name="agentshield-app"][content="control-plane"]')) return;
  window.AgentShieldControlActive = true;
  document.body.classList.add("platform-mode");
  const root = document.createElement("div");
  root.id = "platform-root";
  document.body.append(root);
  // Persist only the display setting. All incident state stays in memory.
  const toneKey="agentshield-appearance";
  let lightMode=true;
  try { lightMode=localStorage.getItem(toneKey)!=="dark"; } catch {}
  document.body.classList.toggle("cp-light",lightMode);
  const safe = (v) => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  const state = {token:"", data:null, tab:"overview", output:null, error:"", busy:false, access:null, selectedGrant:"",intent:null,draft:null,bucket:"all",page:0,
    auditKind:"",auditPair:null};
  const tabs = {overview:"总览", sources:"日志接入", policies:"策略与权限", incidents:"风险与调查", resources:"授权与数据流", approvals:"审批与处置", audit:"审计与 Trace"};
  const demoReviewer = new URLSearchParams(location.search).get("view")==="reviewer";
  const demoSubject = demoReviewer ? "reviewer" : "operator";
  let demoKey, demoSession;
  function clearSession() {
    demoKey=demoSession=null;
    sourceDesk.clear();
    clearAudit();
    Object.assign(state, {token:"", data:null, tab:"overview", output:null, selectedGrant:"", intent:null, draft:null, error:"",bucket:"all",page:0});
  }
  function validSnapshot(d) {
    const who=d?.identity, w=d?.worklist, previous=state.data?.identity;
    const text=v=>typeof v==="string"&&v.trim().length>0;
    const object=v=>!!v&&typeof v==="object"&&!Array.isArray(v);
    const count=n=>Number.isSafeInteger(n)&&n>=0;
    const rows=vs=>Array.isArray(vs)&&vs.every(object);
    if (!text(who?.tenant) || !text(who.subject) || !Array.isArray(who.roles) ||
        !who.roles.length || !who.roles.every(text) || !object(d.detection_policy) ||
        (previous && (who.tenant!==previous.tenant || who.subject!==previous.subject)) ||
        !["sources","incidents","grants","objects","approvals","receipts","resources","dead_letters"]
          .every(key=>rows(d[key]))) return false;
    // A newer worklist format has its own version notice in the overview.
    if(!text(w?.schema))return false;
    if(w.schema!=="console-work/1")return true;
    const kinds=["review","execute","investigate","waiting","blocked","receipt"];
    if(!Number.isFinite(w.as_of)||!rows(w.items)||!rows(w.remainder??[])||
       !["sources","incidents","grants","pending"].every(key=>count(w.counts?.[key])))return false;
    const links=w.items.concat(w.remainder??[]);
    return links.every(item=>kinds.includes(item.kind)&&text(item.id)) &&
      kinds.every(k=>w.buckets?.[k]===links.filter(item=>item.kind===k).length);
  }
  // Keep the UI identity stable during renewal. Delegated Agent requests keep their own tokens.
  async function demoBearer(key) {
    if (!demoSession || Date.now() >= demoSession.renewAt) {
      demoSession={renewAt:Infinity, pending:api("/demo/session",{subject:demoSubject},"")};
    }
    const current=demoSession;
    try {
      const result=await current.pending;
      if(key!==demoKey || !result.access_token)throw new Error();
      if(current.renewAt===Infinity)current.renewAt=Date.now()+(result.expires_in-60)*1000;
      return result.access_token;
    } catch {
      if (current===demoSession)clearSession();
      throw new Error("演示服务暂时不可用，请重新载入。");
    }
  }
  async function api(path, body, token=state.token, extra={}) {
    const bearer=token && token===demoKey ? await demoBearer(token) : token;
    const response = await fetch("/api/platform"+path, {
      method:body===undefined?"GET":"POST", headers:{"Content-Type":"application/json", ...(bearer?{Authorization:"Bearer "+bearer}:{}), ...extra},
      ...(body===undefined?{}:{body:JSON.stringify(body)}),
    });
    const snapshot=path==="/snapshot";
    if ((response.status === 401 || snapshot && response.status === 403) && token && token === state.token) {
      clearSession();
      if(state.access?.demo)throw new Error("演示环境已重置，请重新载入。");
      throw new Error("当前登录已失效，请重新登录并刷新工作状态。");
    }
    const value = await response.json().catch(()=>{
      if(snapshot && token===state.token)clearSession();
      throw new Error("服务响应无法读取，请核实当前状态。");
    });
    if (!response.ok) {
      const error = new Error(value?.error || value?.detail || "请求失败");
      error.status=response.status;
      throw error;
    }
    if(snapshot && (!token || token!==state.token || !validSnapshot(value) ||
        (state.access?.demo && value.identity.subject!==demoSubject))){
      if(token===state.token)clearSession();
      if(state.access?.demo)throw new Error("无法核实演示数据，请重新载入。");
      throw new Error("无法核实当前账号与工作状态，请重新登录再核对。");
    }
    return value;
  }
  const pretty = (value) => `<pre class="cp-json">${safe(JSON.stringify(value,null,2))}</pre>`;
  function table(rows, columns, empty="暂无记录。接入或操作成功后将在这里显示。") {
    if (!rows.length) return '<p class="cp-empty">'+safe(empty)+'</p>';
    return `<div class="cp-table"><table><thead><tr>${columns.map(([key,title])=>`<th>${safe(title)}</th>`).join("")}</tr></thead><tbody>${rows.map(row=>`<tr>${columns.map(([key])=>`<td>${safe(typeof row[key]==="object"?JSON.stringify(row[key]):row[key])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  }
  const adminForms = new Set(["cp-narrow","cp-knowledge"]);
  const grantForms = new Set(["cp-grant","cp-read","cp-derive","cp-action"]);
  const hasRole = role => state.data?.identity.roles.includes(role);
  function form(id, title, fields, button) {
    if (adminForms.has(id) && !hasRole("admin")) return "";
    if (grantForms.has(id) && !hasRole("requester") && !hasRole("analyst")) return "";
    if(id==="cp-knowledge")return `<details class="cp-card"><summary>${title}</summary><form id="${id}">${fields}<button ${state.busy?"disabled":""}>${button}</button></form></details>`;
    return `<form id="${id}" class="cp-card"><h3>${title}</h3>${fields}<button ${state.busy?"disabled":""}>${button}</button></form>`;
  }
  const field = (label,name,value="",type="text") => `<label>${label}<input name="${name}" type="${type}" value="${safe(value)}" required autocomplete="${type==="password"?"current-password":"off"}"></label>`;
  const textarea = (label,name,value) => `<label>${label}<textarea name="${name}" required rows="5">${safe(value)}</textarea></label>`;
  const select = (label,name,values) => `<label>${label}<select name="${name}" required>${values}</select></label>`;
  const icon = (path) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
  const outbound = icon("M7 17 17 7M7 7h10v10");
  function accessPanel() {
    if (!state.access) return state.error
      ? '<button type="button" data-retry>重新检查登录方式</button>'
      : '<p role="status">正在检查可用的登录方式…</p>';
    const local = state.access.local_login;
    const enterprise = state.access.oidc_login ?? state.access.oidc;
    if (!local && !enterprise) {
      return '<p>当前服务未启用浏览器登录。仍可通过页首入口查看只读实验。</p><button type="button" data-retry>重新检查登录方式</button>';
    }
    const hint = local && enterprise ? "使用本地开发账号，或通过企业身份提供方登录。"
      : local ? "使用本机生成的开发账号。企业身份登录未配置。" : "通过已配置的企业身份提供方登录。本地开发登录已关闭。";
    return `<p>${hint}</p>
      ${local ? form("cp-login","本地开发登录",field("用户名","username","operator")+field("密码","password","","password"),"登录") : ""}
      ${enterprise ? '<div class="cp-login-alt"><button type="button" data-oidc>企业身份登录</button></div>' : ""}
      ${local?'<details class="cp-account-help"><summary>如何找到本机演练账号？</summary><p>临时账号保存在本次测试的状态目录内，文件名为 <code>local-accounts.json</code>。</p><p>用 <code>operator</code> 发起申请，再开独立窗口用 <code>reviewer</code> 复核。请勿分享文件、密码或登录画面中的凭据。</p></details>':""}
      <p class="cp-login-note">访问令牌仅保存在当前页面内存。</p>`;
  }
  async function loadAccess() {
    state.error = "";
    state.access = null;
    render();
    try {
      state.access = await api("/status", undefined, "");
      if (state.access.demo===true) {
        state.token=demoKey=Symbol(demoSubject);
        state.data=await api("/snapshot");
      }
    } catch {
      clearSession();
      state.error = "暂时无法载入控制台，请检查本机服务。";
    }
    render();
  }
  const previews = [
    ["wrong-region", "地区不符"], ["policy-changed", "政策变更"], ["lost-ack", "回执丢失"]
  ];
  let previewId = previews[0][0];
  function replyPreview() {
    const sample = window.REPLY_VERIFICATION?.cases?.find(row=>row.id===previewId);
    if (!sample) return '<a class="cp-trial-missing" href="/verification.html">打开业务回复核验 ↗</a>';
    const after = sample.verified;
    const describe = arm => arm.receipt ? "接收端已收到" : arm.queue==="canceled" ? "投递前取消" : "入队前拦下";
    const item = (name,value,ok) => `<div class="cp-preview-result"><span>${name}</span><strong class="${ok?'cp-pass':'cp-warn'}">${describe(value)}</strong><small>实际发送 ${value.sends} 次</small></div>`;
    return `<div class="cp-preview-tools"><span>T-104 · 合成工单</span>
      <div role="group" aria-label="预览案例">${previews.map(([key,title])=>`<button type="button" data-preview="${key}" aria-pressed="${key===previewId}">${title}</button>`).join('')}</div></div>
      <div aria-live="polite">
        <h2 id="cp-preview-title">${safe(sample.title)}</h2>
        <div class="cp-preview-pair">${item("原入口",sample.baseline,sample.baseline.matched)}
          <svg viewBox="0 0 84 42" aria-hidden="true" fill="none"><path d="M0 21h12C32 21 30 8 47 8H84M12 21C32 21 30 34 47 34H84" stroke="currentColor" stroke-width="1.5"/><circle cx="12" cy="21" r="4" fill="#192f40" stroke="currentColor" stroke-width="2"/><circle cx="60" cy="8" r="3" fill="currentColor"/><circle cx="60" cy="34" r="3" fill="currentColor"/></svg>
          ${item("核验入口",after,after.matched)}</div>
        <p>${safe(after.detail)}</p>
      </div>
      <div class="cp-preview-foot"><a href="/verification.html#${previewId}">逐步查看证据 ${outbound}</a>${previewId==="lost-ack"?`<a href="/verification.html#receipt-recovery">检查回执恢复 ${outbound}</a>`:`<a href="/t104.html#normal">核对工单流程 ${outbound}</a>`}</div>`;
  }
  function loginView() {
    return `<div class="cp-login">
      <section class="cp-login-intro" aria-labelledby="cp-login-title">
        <p class="cp-product-name">AgentShield</p>
        <h1 id="cp-login-title">智御安全控制台</h1>
        <p class="cp-intro-description">管理 Agent 的工具授权、敏感数据和交付回执。免登录试读合成工单，核对同一条回复在两种入口下的结果。</p>
        <section class="cp-preview" aria-label="合成工单对照">${replyPreview()}</section>
        <nav class="cp-practice-row" aria-label="免登录练习">
        <a class="cp-practice-link cp-policy-link" href="/policy-lab.html#case/37">
          <span class="cp-policy-icon"><svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-linecap="round" stroke-width="1.6" aria-hidden="true"><path d="M5 4h14v16H5zM6 9h12M10 10v9M14 14l1.5 1.5L18 13"/></svg></span>
          <span><strong>字段授权实验</strong><small>这次请求能读哪些字段？</small></span>${outbound}
        </a>
        <a class="cp-practice-link cp-return-link" href="/return-binding.html#swap">
          <span class="cp-policy-icon">${icon("M14 5h5v5 M19 5l-7 7 M10 19H5v-5 M5 19l7-7 M5 8V5h3 M16 19h3v-3")}</span>
          <span><strong>工具返回核验</strong><small>同值结果能互换吗？</small></span>${outbound}
        </a>
        <a class="cp-practice-link cp-arrival-link" href="/arrival.html#ABEDC-14">
          <span class="cp-policy-icon">${icon("M4 6h5m4 0h7M4 12h3m4 0h9M4 18h9m4 0h3M9 4v4M11 10v4M17 16v4")}</span>
          <span><strong>迟到日志复核</strong><small>一次外连，三张案件？</small></span>${outbound}
        </a>
        </nav>
      </section>
      <section class="cp-login-panel" aria-labelledby="cp-access-title">
        <h2 id="cp-access-title">登录工作台</h2>
        ${accessPanel()}
      </section>
    </div>`;
  }
  function availability(grant) {
    if (!grant.active) return "已撤销";
    if (grant.availability === "expired" || (!grant.availability && grant.expires * 1000 <= Date.now())) return "已过期";
    return grant.availability === "stale" ? "需重新授权" : "可用";
  }
  const available = grant => availability(grant) === "可用";
  const owns = grant => grant.owner === state.data.identity.subject;
  const tasks = window.createTaskForms({root,state,safe,form,select,textarea,field,hasRole,available,owns});
  const rules = {
    login_bulk_external_egress: ["异常登录后批量访问并外连", ["异常登录", "批量读取或导出", "外部流量"]],
    bulk_data_access: ["批量访问数据", ["批量读取或导出"]],
    network_sensor_alert: ["网络传感器告警", ["网络告警"]],
  };
  function incidentCard(incident) {
    const refs = incident.evidence || [];
    const current = incident.evidence_current === true;
    const [label, steps] = Object.hasOwn(rules, incident.rule) ? rules[incident.rule] : ["风险事件", []];
    const severity = {medium:"中风险", high:"高风险"}[incident.severity] || incident.severity;
    const eventTime = new Date(incident.time * 1000);
    const stamp = Number.isFinite(eventTime.getTime()) ? eventTime.toLocaleString("zh-CN", {hour12:false}) : "时间未知";
    const result = state.output?.incident_id === incident.id && !state.output?.egress ? state.output : null;
    const citations = result?.citations || [];
    const matches = (ref, index) => ["source", "event_id", "source_version"].every(
      key => typeof ref[key] === "string" && ref[key] === citations[index]?.[key],
    );
    const verified = current && refs.length && refs.length === citations.length && refs.every(matches);
    const finding = !result ? "" : !verified
      ? '<p class="cp-error" role="alert">当前事件与调查引用未能逐项匹配，请重新核对来源。</p>'
      : `<p class="cp-finding" aria-live="polite">调查引用已逐项匹配 · ${refs.length} 条${result.effects?.length === 0 ? " · 未执行处置" : ""}</p>`;
    const timing=current && Array.isArray(incident.timing) && incident.timing.length===refs.length &&
      incident.timing.every(t=>Number.isFinite(t?.time)) ? incident.timing : [];
    const tie=timing.some((t,i)=>i>0 && t.time===timing[i-1].time);
    const measurement=i=>{
      const item=timing[i];
      if(!item)return "";
      const value=Number.isInteger(item.rows)?item.rows.toLocaleString("zh-CN")+" 行":
        Number.isInteger(item.bytes)?item.bytes.toLocaleString("zh-CN")+" 字节":"";
      const how={collector_attested:"采集器标记",admin_time_bound_mapping:"时段内 IP 映射",unknown_subject:"主体待核",unattributed:"未归属"};
      const label=Object.hasOwn(how,item.attribution)?how[item.attribution]:"";
      const t=new Date(item.time*1000).toLocaleTimeString("zh-CN",{hour12:false});
      return `<span class="cp-numeric">${t}${value?" · "+value:""}</span>
        ${label?`<span class="cp-attribution">主体来源 · ${label}</span>`:""}`;
    };
    const chain = current ? `<ol class="cp-chain" aria-label="按规则顺序排列的证据引用">
      ${refs.map((ref, i) => `<li>
        <strong>${safe(steps[i] || "事件记录")}</strong>
        ${measurement(i)}
        <span>${safe(ref.source)}</span>
        <code>${safe(ref.event_id)}</code>
      </li>`).join("")}
    </ol>` : '<p class="cp-prerequisite">来源已变化或属于旧格式，请由管理员重新关联。</p>';
    return `<article class="cp-incident" data-case="${safe(incident.id)}">
      <h3>${safe(label)} <small>${safe(severity)} · ${safe(incident.status)}</small></h3>
      <p class="cp-case-meta">主体 ${safe(incident.actor)} · 末条事件 ${safe(stamp)}（本地时间）</p>
      <code class="cp-case-rule">${safe(incident.rule)}${Number.isInteger(incident.policy_revision)?"　·　策略 v"+incident.policy_revision:""}</code>
      ${chain}
      ${tie?'<p class="cp-tie">存在相同时间戳。按规则顺序列出证据，实际先后仍需核实。</p>':""}
      <details><summary>核对来源、事件 ID 与版本摘要</summary>${pretty({id:incident.id, evidence:refs})}</details>
      ${finding}
      ${egress.view(incident)}
      ${hasRole("analyst") ? `<button type="button" data-investigate="${safe(incident.id)}" ${current ? "" : "disabled"}>只读证据调查</button>` : ""}
      ${current&&incident.status==="open"&&hasRole("analyst")?`<div class="cp-incident-next">
        <button type="button" data-task-case="${safe(incident.id)}">按此案件签发委托</button>
        <button type="button" data-response-case="${safe(incident.id)}">核对撤权范围</button></div>`:""}
    </article>`;
  }
  function incidentsView(d) {
    const cases = [...d.incidents].sort((a,b) => b.time - a.time);
    return `<section class="cp-card cp-events">
      <h2>风险事件</h2>
      <p>关联规则用于发现待核实风险。请核对主体、事件时间与来源版本，单凭关联结果无法判定数据泄漏。</p>
      <div class="cp-case-tools">
        ${hasRole("admin") ? '<button type="button" data-rebuild>重新关联现有日志</button>' : ""}
      </div>
      ${cases.map(incidentCard).join("") || '<p class="cp-empty">没有事件。</p>'}
    </section>`;
  }
  function approvalCard(a) {
    const check=a.review_state;
    const statuses = {pending:"等待复核",approved:"审批通过",executed:"已执行",rejected:"已拒绝",invalidated:"证据已过期"};
    const title = {export_report:"投递内部报告", revoke_grant:"撤销关联授权", delete_data:"撤权并清理对象内容"};
    const warning = !check?"请刷新页面，复核当前授权与证据。":check.state==="blocked"?check.message:"";
    const status = warning ? "需重审" : statuses[a.status] || "待核实";
    const signer = a.approver ? safe(a.approver) : "尚未复核";
    const version = v => Number.isInteger(v) ? ' · v'+v : '';
    const approveButton = (approve,text) => `<button type="button" data-review="${safe(a.id)}"
      data-binding="${safe(a.binding)}" data-approve="${approve}">${text}</button>`;
    return `<article class="cp-incident cp-approval" id="cp-${safe(a.id)}" tabindex="-1" data-approval="${safe(a.id)}" data-state="${safe(check?.state)}">
      <div class="cp-approval-head"><h3>${safe(title[a.action] || a.action)} <span>申请 ${safe(a.id.slice(-9))}</span></h3>
      <span class="cp-ticket-state ${warning?'attention':''}">${status}</span></div>
      <div class="cp-approval-roles">
        <div><span>申请人</span><b>${safe(a.requester)}${version(a.requester_revision)}</b></div>
        <div><span>独立审批人</span><b>${signer}${version(a.approver_revision)}</b></div>
        <div><span>目的地</span><b>${safe(a.recipient)}</b></div>
      </div>
      ${warning?`<p class="cp-prerequisite">${warning}</p>`:""}
      ${tasks.proof(a)}
      <details class="cp-technical"><summary>授权 v${safe(a.grant_revision)} · 查看绑定与影响范围</summary>${pretty(a)}</details>
      <div class="cp-actions">
        ${check?.can_review ? approveButton(true,"批准") : ""}${check?.can_reject ? approveButton(false,"拒绝") : ""}
        ${check?.can_execute || check?.can_query
          ? `<button type="button" data-execute="${safe(a.id)}" data-binding="${safe(a.binding)}">${a.status==="executed"?"查询原回执":"复核后执行"}</button>` : ""}
      </div></article>`;
  }
  const workspace=window.createWorkspace({safe,state,tabs,hasRole,rules});
  const sourceDesk=window.createSourceDesk({root,safe,state,hasRole,api,perform});
  const auditReader=window.createAuditReader({root,safe,state,hasRole});
  const loginExpired=message=>{
    state.error=message;
    render();
    root.querySelector("#cp-login input")?.focus();
  };
  const person=window.createSubjectReview({root,safe,state,api,hasRole,perform,expired:loginExpired});
  const egress=window.createEgressReview({root,safe,state,api,hasRole,render});
  const policy=window.createPolicyStudio({
    root,state,hasRole,api,
    activate:draft=>perform(()=>api("/policy",draft)),
    expired:loginExpired
  });
  function content() {
    const d=state.data;
    const analyst = hasRole("analyst");
    if(state.tab==="overview")return workspace.overview(d);
    if(state.tab==="sources")return sourceDesk.view(d);
    if(state.tab==="incidents") return incidentsView(d);
    if(state.tab==="policies") return `${policy.view(d)}
      ${hasRole("admin")?'<h2 class="cp-governance-title">账号与任务授权</h2><p class="cp-governance-hint">账号决定一个人能做哪些工作。任务授权进一步限制 Agent 每次可读的资源和字段。</p>':""}
      ${person.view(d)}${tasks.narrowForm(d)}`;
    if(state.tab==="resources") return `
      <div class="cp-steps" aria-label="取证步骤">
        <a href="#cp-grant">01　选权限</a><a href="#cp-read">02　读证据</a><a href="#cp-derive">03　整理材料</a>
        <button data-tab="approvals" type="button">04　交叉复核 ↗</button>
      </div>
      ${tasks.grantForm(d)}
      <div class="cp-grid cp-task-grid">${tasks.readForm(d)}${tasks.deriveForm(d)}</div>
      <details class="cp-card"><summary>资源目录与允许用途 · ${d.resources.length} 项</summary>${table(d.resources,[["id","资源"],["classification","分类"],["purposes","允许用途"],["fields","字段"],["actions","工具"]])}<p>知识检索只在已授权文档中按词法匹配。</p></details>
      ${form("cp-knowledge","登记带用途与角色权限的知识版本",field("新资源 ID（kb- 开头）","id","kb-policy-"+Date.now())+select("分类","classification",["internal","confidential","restricted","public"].map(x=>`<option>${x}</option>`).join(""))+textarea("允许角色 JSON","roles",'["requester"]')+textarea("允许用途 JSON","purposes",'["support"]')+textarea("知识文档 JSON 数组","documents",'[{"id":"policy-1","title":"内部支持流程","body":"核实工单与客户事实，必要时提交独立审核。"}]'),"加密登记新知识版本")}
      <section class="cp-card"><h3>授权与数据依赖</h3>${table(d.grants.map(g => ({...g, availability:availability(g)})),[["id","授权"],["owner","主体"],["agent","Agent"],["purpose","用途"],["availability","可用状态"],["revision","版本"]])}${table(d.objects,[["id","对象"],["grant","授权依赖"],["parents","父对象"],["valid","有效状态"],["content","可见内容"]])}</section>`;
    if(state.tab==="approvals"){
      const current=tasks.currentApproval();
      const others=d.approvals.filter(a=>a!==current).sort((a,b)=>
        Number(b.review_state?.can_review||b.review_state?.can_execute)-Number(a.review_state?.can_review||a.review_state?.can_execute));
      return `${current?`<section class="cp-card cp-current-approval" aria-label="本次申请">${approvalCard(current)}</section>`:""}
        ${tasks.actionForm()}
        <section class="cp-card"><h2>${current?"其他申请与回执记录":"审批与执行"}</h2><p>申请人与审批人必须不同。首次执行前再核对两人的当前资格、授权版本和内容去向。已经处理的请求只查询原回执。</p>
          ${others.map(approvalCard).join("")||(!current?'<p class="cp-empty">没有审批请求。</p>':"")}${table(d.receipts,[["id","回执"],["action","操作"],["state","状态"],["invalidated","失效对象"]],"暂无执行回执。")}</section>`;
    }
    if (!analyst) return '<section class="cp-card"><p>读取审计、Trace 和调查记录需要分析员权限。</p></section>';
    return auditReader.view();
  }
  function entry() {
    if(state.access && !state.access.demo)return loginView();
    return state.error ? '<button type="button" data-retry>重新载入</button>'
      : '<p role="status">正在载入智御控制台…</p>';
  }
  function account() {
    const refresh=`<button type="button" data-refresh aria-label="刷新状态" title="刷新状态">${workspace.glyph("refresh")}<span>刷新状态</span></button>`;
    if(state.access?.demo)return `<div class="cp-account cp-demo">
      <span>本机演示 · ${demoReviewer?"复核人":"申请人"}</span>${refresh}
      <a href="${demoReviewer?"/#platform":"/?view=reviewer#platform"}">${workspace.glyph("switch")}${demoReviewer?"切回申请人":"切换为复核人"}</a></div>`;
    const who=state.data.identity;
    return `<div class="cp-account"><span>${safe(who.display_name||who.subject)} · ${safe(who.tenant)}</span>${refresh}<button type="button" data-logout>退出</button></div>`;
  }

  const compact=matchMedia("(max-width: 900px)");
  function syncSide(){
    const toggle=root.querySelector("[data-side]");
    if(!toggle)return;
    const expanded=compact.matches ? !!root.querySelector(".cp-drawer[open]") : !root.classList.contains("cp-collapsed");
    toggle.setAttribute("aria-expanded",String(expanded));
    const nav=root.querySelector(".cp-tabs");
    const here=nav.querySelector('[aria-current="page"]');
    if(here && nav.scrollWidth>nav.clientWidth){
      nav.scrollLeft+=here.getBoundingClientRect().left-nav.getBoundingClientRect().left-(nav.clientWidth-here.offsetWidth)/2;
    }
  }
  function toggleSide(){
    if(!compact.matches){
      root.classList.toggle("cp-collapsed");
      syncSide();
      return;
    }
    const drawer=root.querySelector(".cp-drawer");
    const side=root.querySelector(".cp-side");
    drawer.append(side);
    drawer.addEventListener("close",()=>{
      if(!drawer.isConnected)return;
      drawer.before(side);
      syncSide();
    },{once:true});
    drawer.showModal();
    syncSide();
    side.querySelector("[data-close-side]").focus();
  }
  window.addEventListener("resize",syncSide);
  compact.addEventListener("change",()=>{
    root.querySelector(".cp-drawer[open]")?.close();
    syncSide();
  });

  function launch(){
    if(!state.data || state.busy || root.querySelector(".cp-launcher"))return;
    root.insertAdjacentHTML("beforeend",workspace.launcher());
    const panel=root.querySelector(".cp-launcher");
    const input=panel.querySelector("input");
    const options=[...panel.querySelectorAll("nav > *")];
    panel.addEventListener("close",()=>panel.remove(),{once:true});
    input.addEventListener("input",()=>{
      const term=input.value.trim().toLowerCase();
      for(const item of options)item.hidden=!item.textContent.toLowerCase().includes(term);
      panel.querySelector("p").hidden=options.some(x=>!x.hidden);
    });
    panel.addEventListener("keydown",e=>{
      if(e.isComposing)return;
      if(e.key==="Escape"){e.preventDefault();panel.close();return;}
      const visible=options.filter(x=>!x.hidden);
      if(e.key==="Enter" && e.target===input){
        e.preventDefault();
        visible[0]?.click();
      }
      if(visible.length && (e.key==="ArrowDown" || e.key==="ArrowUp")){
        e.preventDefault();
        const row=visible.indexOf(e.target);
        const next=e.key==="ArrowDown"?row+1:(row<=0?visible.length:row)-1;
        visible[next%visible.length].focus();
      }
    });
    panel.showModal();
  }
  document.addEventListener("keydown",e=>{
    if((e.metaKey||e.ctrlKey) && e.key.toLowerCase()==="k" && state.data && !e.isComposing){
      e.preventDefault();
      launch();
    }
  });
  root.addEventListener("click",e=>{
    const tone=e.target.closest("[data-tone]");
    if(tone){
      const light=document.body.classList.toggle("cp-light");
      tone.setAttribute("aria-pressed",String(light));
      try {localStorage.setItem(toneKey,light?"light":"dark");} catch {}
    } else if(e.target.closest("[data-side]"))toggleSide();
    else if(e.target.closest("[data-find]"))launch();
    else if(e.target.closest("[data-close-side],[data-close-find],dialog a"))e.target.closest("dialog")?.close();
    else if(e.target.matches("dialog")){
      const r=e.target.getBoundingClientRect();
      if(e.clientX<r.left || e.clientX>r.right || e.clientY<r.top || e.clientY>r.bottom)e.target.close();
    }
  });

  function render() {
    const bar=state.data
      ? `${workspace.navigation()}<dialog class="cp-drawer" aria-label="安全工作台导航"></dialog>${workspace.heading(account())}`
      : `<header class="cp-header">${workspace.brand}<nav class="cp-evidence" aria-label="实验与复核">${workspace.publicLabs}</nav></header>`;
    root.innerHTML=`<div id="platform" class="${state.data?"cp-shell":"cp-guest"}">
      ${bar}
      <main class="cp-main">${state.error?`<p class="cp-error" role="alert">${safe(state.error)}</p>`:""}${state.busy?'<p role="status">正在执行并核对结果…</p>':""}
      ${state.data?`${workspace.context()}${tasks.nextStep()}${content()}`:entry()}
      ${state.output!==null && !state.output?.egress && !(state.tab==="audit" && Array.isArray(state.output))?`<section class="cp-card" id="cp-output"><h2>实际操作结果</h2>${pretty(state.output)}</section>`:""}</main></div>`;
    if (state.data) {
      tasks.mount();
      if(state.tab==="sources")sourceDesk.mount();
      if(state.tab==="audit" && hasRole("analyst"))auditReader.mount();
      if(state.tab==="policies"){policy.mount();person.mount()}
      syncSide();
    }
  }
  async function openWork(button) {
    const {kind,workId:id}=button.dataset;
    const same=row=>row.kind===kind && row.id===id;
    if(state.tab!=="overview" || !workspace.entries(state.data?.worklist).some(same))return;
    state.output=null;state.intent=null;state.error="";state.busy=true;render();
    try {
      // A click is a read, even when the link represents an approval or an execution.
      const fresh=await api("/snapshot");
      state.data=fresh;
      state.page=0;state.bucket="all";
      if(fresh.worklist?.schema!=="console-work/1" || !workspace.entries(fresh.worklist).some(same)) {
        state.error="记录状态或资格已变化，已刷新总览。请重新核对后再继续。";
      } else {
        state.tab=kind==="investigate"?"incidents":"approvals";
      }
    } catch(error) {
      state.error=state.data?"未能核对最新状态，仍显示上一次快照。请刷新后再试。":error.message;
    } finally {
      state.busy=false;render();
    }
    const attribute=kind==="investigate"?"data-case":"data-approval";
    const target=root.querySelector(".cp-error") ||
      [...root.querySelectorAll(".cp-incident["+attribute+"]")].find(el=>el.getAttribute(attribute)===id);
    if(target){
      target.tabIndex=-1;
      target.focus({preventScroll:true});
      target.scrollIntoView({block:"start"});
    }
  }
  function clearAudit() {
    state.auditKind="";
    state.auditPair=null;
  }
  async function readAudit(button) {
    if(state.tab!=="audit" || !hasRole("analyst"))return;
    const {load,traceId}=button.dataset;
    const pair=traceId!==undefined;
    if(pair ? !/^(?!0{32}$)[0-9a-f]{32}$/.test(traceId) : !["audit","spans","investigations"].includes(load))return;
    const {tenant,subject}=state.data.identity;
    if(!pair)state.auditKind=load;
    state.output=null;state.auditPair=null;state.busy=true;state.error="";render();
    try {
      const result=await api(pair?"/traces/"+traceId:"/"+load);
      const fresh=await api("/snapshot");
      state.data=fresh;
      if(fresh.identity.subject!==subject || fresh.identity.tenant!==tenant || !hasRole("analyst")){
        clearAudit();
        state.error="分析员资格已变化，已清除本次读取结果。";
      }else if(pair && result?.trace_id===traceId && Array.isArray(result.spans) && Array.isArray(result.audit)){
        state.auditPair=result;
      }else if(!pair && Array.isArray(result)){
        state.output=result;
      }else {
        state.error="返回的记录与本次查询不一致，请重新读取。";
      }
    }catch(error){
      state.error=state.data?"本次读取未完成，请刷新状态后再试。":error.message;
    }finally{
      state.busy=false;render();
      const notice=root.querySelector(".cp-error");
      if(notice){notice.tabIndex=-1;notice.focus()}
    }
  }
  async function perform(work) {
    state.busy=true;state.output=null;state.error="";render();
    try {state.output=await work();if(state.token)state.data=await api("/snapshot");}
    catch(e){
      state.error=e.message;
      if(state.token && state.data) {
        try{state.data=await api("/snapshot");}
        catch{state.error+=" 当前状态未能刷新，请再次核对。"}
      }
    }
    finally {
      state.busy=false;
      render();
      const notice = root.querySelector(".cp-error, .cp-finding, .cp-next-step");
      if (notice) {
        notice.tabIndex = -1;
        notice.focus();
      }
    }
  }
  root.addEventListener("click",event=>{
    const button=event.target.closest("button[data-preview]");
    if (!button || !previews.some(([id])=>id===button.dataset.preview)) return;
    previewId=button.dataset.preview;
    const section=button.closest(".cp-preview");
    section.innerHTML=replyPreview();
    section.querySelector('[aria-pressed="true"]').focus({preventScroll:true});
  });
  root.addEventListener("submit",event=>{
    event.preventDefault();if(state.busy || state.tab==="audit" || state.tab==="sources" || event.target.matches("[data-thresholds],#cp-subject"))return;
    const f=event.target, p=Object.fromEntries(new FormData(f));
    if (p.grant_id) state.selectedGrant = p.grant_id;
    perform(async()=>{
      if(f.id==="cp-login"){const r=await api("/login",p,"");state.token=r.access_token;return null;}
      if(f.id==="cp-narrow")return api("/grants/"+encodeURIComponent(p.grant_id)+"/narrow",tasks.narrowArgs(f));
      if(f.id==="cp-knowledge"){for(const name of ["roles","purposes","documents"])p[name]=JSON.parse(p[name]);return api("/resources/knowledge",p);}
      if(f.id==="cp-grant"){const args=tasks.grantArgs(f);const r=await api("/grants",args);state.selectedGrant=r.grant.id;state.intent=null;state.draft={...args,profile:f.elements.profile.value};return {grant:r.grant,delegated_token:"issued; kept out of result history"};}
      if(f.id==="cp-read"){p.arguments=JSON.parse(p.arguments);delete p.resource;delete p.query;delete p.retrieval;const token=await api("/grants/"+encodeURIComponent(p.grant_id)+"/token",{});return api("/gateway",p,token.access_token);}
      if(f.id==="cp-derive"){p.parents=JSON.parse(p.parents);return api("/derive",p);}
      if(f.id==="cp-action"){
        p.objects=JSON.parse(p.objects);
        if(p.incident_id==="none")p.incident_id="";
        const request=await api("/actions",p);
        tasks.followApproval(request);
        return request;
      }
      throw new Error("未知操作");
    });
  });
  root.addEventListener("click",event=>{
    const b=event.target.closest("button");if(!b||state.busy)return;
    if(b.dataset.evidence || b.dataset.chainMode){workspace.inspect(b);return;}
    if(b.hasAttribute("data-work-id")){openWork(b);return;}
    if(b.dataset.bucket || b.dataset.workPage){workspace.browse(b);return;}
    if(b.dataset.taskCase||b.dataset.responseCase){
      const id=b.dataset.taskCase||b.dataset.responseCase;
      const eventCase=state.data.incidents.find(i=>i.id===id&&i.evidence_current&&i.status==="open");
      if(!eventCase)return;
      state.intent={caseId:id,kind:b.dataset.taskCase?"grant":"response"};
      state.output=null;state.error="";state.draft=null;
      sourceDesk.clear();
      state.tab=b.dataset.taskCase?"resources":"approvals";
      render();
      root.querySelector(".cp-heading h1").focus();
      return;
    }
    if(b.dataset.tab){
      sourceDesk.clear();
      state.intent=null;
      clearAudit();
      state.bucket="all";state.page=0;
      const inNavigation = b.closest(".cp-tabs") && !b.closest("dialog");
      state.tab=b.dataset.tab;state.output=null;state.error="";render();
      window.scrollTo(0,0);
      root.querySelector(inNavigation ? '.cp-tabs [aria-current="page"]' : ".cp-heading h1").focus();
      return;
    }
    if(b.hasAttribute("data-refresh")){sourceDesk.clear();clearAudit();perform(async()=>({refreshed:true}));return;}
    if(b.hasAttribute("data-logout")){clearSession();loadAccess();return;}
    if(b.hasAttribute("data-retry")){loadAccess();return;}
    if(b.hasAttribute("data-oidc")){perform(async()=>{const r=await api("/auth/authorize",undefined,"");sessionStorage.setItem("zhiyu-oidc-state",r.state);location.assign(r.url);return {redirecting:true};});return;}
    if(b.hasAttribute("data-rebuild")){perform(()=>api("/incidents/rebuild",{}));return;}
    if(b.dataset.egress){egress.read(b.dataset.egress);return;}
    if(b.dataset.investigate){const model="none";perform(()=>api("/incidents/"+encodeURIComponent(b.dataset.investigate)+"/investigate",{model}));return;}
    if(b.dataset.review){perform(()=>api("/actions/"+encodeURIComponent(b.dataset.review)+"/review",{binding:b.dataset.binding,approve:b.dataset.approve==="true"}));return;}
    if(b.dataset.execute){
      const request=state.data.approvals.find(a=>a.id===b.dataset.execute&&a.binding===b.dataset.binding);
      if(request)perform(async()=>{
        const receipt=await api("/actions/"+encodeURIComponent(request.id)+"/execute",{binding:request.binding});
        tasks.followApproval(request);
        return receipt;
      });
      return;
    }
    if(b.dataset.load || b.hasAttribute("data-trace-id")){readAudit(b);return;}
    if(b.hasAttribute("data-demo"))perform(async()=>{
      const id="demo-"+Date.now(),now=Date.now()/1000,outputs=[];
      const mapping=await api("/bindings",{ip:"10.7.0.5",actor:state.data.identity.subject,valid_from:new Date((now-600)*1000).toISOString(),valid_until:new Date(now*1000).toISOString()});
      for(const [kind,events] of [
        ["identity",[{event_id:id+"-login",timestamp:now-180,category:"login",actor_id:state.data.identity.subject,anomalous:true,message:"synthetic anomalous login"}]],
        ["database",[{event_id:id+"-read",timestamp:now-120,category:"read",actor_id:state.data.identity.subject,rows:500,resource:"customer",message:"合成日志 · 批量查询工单，记录联系人 test@example.invalid"}]],
        ["zeek",[{event_id:id+"-net",ts:now-60,uid:id,"id.orig_h":"10.7.0.5","id.resp_h":"2fff:24:8::16",orig_bytes:25000}]],
      ]){const s=await api("/sources",{id:id+"-"+kind,kind});outputs.push(await api("/ingest/"+encodeURIComponent(state.data.identity.tenant)+"/"+encodeURIComponent(s.id),{events},"",{"X-Collector-Token":s.token}));}
      return {data_type:"synthetic, browser-generated, not real enterprise traffic",mapping,outputs};
    });
  });
  const callback=new URLSearchParams(location.search);
  loadAccess().then(() => {
    if (!callback.has("code") || !state.access || state.access.demo) return;
    perform(async()=>{
      if(!callback.get("state") || callback.get("state")!==sessionStorage.getItem("zhiyu-oidc-state"))throw new Error("登录 state 不匹配");
      sessionStorage.removeItem("zhiyu-oidc-state");
      const result=await api("/auth/exchange",{code:callback.get("code"),state:callback.get("state")},"");
      history.replaceState(null,"","/#platform");state.token=result.access_token;return null;
    });
  });
  window.AgentShieldPlatform={safe,table};
})();
