/* A preview compares the same event set. Version changes require a separate, explicit action. */
"use strict";
(() => {
  const fields = [
    ["bulk_rows","批量读取或导出","行",10,1000000],
    ["egress_bytes","外连流量","字节",1024,1000000000],
    ["window_seconds","关联窗口","秒",60,3600]
  ];
  const rules = {
    bulk_data_access:"批量访问",
    login_bulk_external_egress:"登录 → 读取 → 外连",
    network_sensor_alert:"传感器告警"
  };
  const n = v => Number.isFinite(v)?v.toLocaleString("zh-CN",{maximumFractionDigits:3}):"—";
  const windowLength = sec => sec%60 ? n(sec)+" 秒" : n(sec/60)+" 分钟";
  const format = (key,value) => key==="window_seconds"?windowLength(value):n(value);
  const same = (x,y) => fields.every(([key])=>x?.[key]===y?.[key]);
  const icon = path => `<svg aria-hidden="true" viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${path}"/></svg>`;
  const icons = [
    icon("M12 3 4 6v5c0 5 4 8 8 10 4-2 8-5 8-10V6z M12 8v4 M12 15v.2"),
    icon("M4 6c0-4 16-4 16 0v12c0 4-16 4-16 0z M4 6c0 4 16 4 16 0 M4 12c0 4 16 4 16 0"),
    icon("M14 4h6v6 M11 13l9-9 M19 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h4")
  ];
  const arrow=icon("M4 12h15 M14 7l5 5-5 5");
  const clock=icon("M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2");
  const names={added:"新增",removed:"不再触发",relinked:"证据变化"};
  const countKeys=["before","after","added","removed","relinked","unchanged"];
  function isReport(result, policy, draft) {
    const valid = r => r && countKeys.every(k=>Number.isSafeInteger(r[k]) && r[k]>=0) &&
      r.before===r.removed+r.relinked+r.unchanged && r.after===r.added+r.relinked+r.unchanged;
    return result?.schema==="detection-preview/1" && result.revision===policy.revision &&
      same(result.current,policy) && same(result.proposed,draft) &&
      Number.isSafeInteger(result.events) && result.events>=0 && Number.isFinite(result.as_of) &&
      Array.isArray(result.rules) && result.rules.length===Object.keys(rules).length &&
      valid(result.totals) && result.rules.every(valid) &&
      Object.keys(rules).every(name=>result.rules.filter(r=>r.rule===name).length===1) &&
      countKeys.every(k=>result.totals[k]===result.rules.reduce((sum,row)=>sum+row[k],0)) &&
      result.totals.before<=result.events && result.totals.after<=result.events;
  }
  function signal(p) {
    const steps=[["异常登录","登录记录标记异常"],["批量读取或导出","≥ "+n(p.bulk_rows)+" 行"],["外部连接","≥ "+n(p.egress_bytes)+" 字节"]];
    return `<section class="cp-rule-band" aria-label="当前检测策略">
      <div class="cp-rule-title"><h2>生效规则 <small>v${n(p.revision)}</small></h2>
        <span>${clock} 同一主体　${windowLength(p.window_seconds)}内</span></div>
      <ol>${steps.map(([label,value],i)=>`<li><i>${icons[i]}</i><div><span>${label}</span><b>${value}</b></div>${i<2?arrow:""}</li>`).join("")}</ol>
      <p>达到批量阈值可单独触发告警。三步均匹配时再生成关联线索，仍需核实数据去向。</p>
    </section>`;
  }
  function example(v) {
    if(!v || !Number.isFinite(v.rows))return "";
    return n(v.rows)+" 行"+(Number.isFinite(v.bytes)?` · ${n(v.bytes)} 字节 · ${n(v.elapsed_seconds)} 秒${v.timestamp_tie?"（有相同时间戳）":""}`:"");
  }
  function report(r) {
    const t=r.totals;
    const stamp=new Date(r.as_of*1000).toLocaleString("zh-CN",{hour12:false});
    const changed=t.added+t.removed+t.relinked;
    const summary=same(r.current,r.proposed)?"草稿与生效值相同":changed?"有 "+n(changed)+" 条线索发生变化":"未发现触发或证据变化";
    const sample=r.rules.flatMap(row=>Object.entries(names).flatMap(([kind,label])=>{
      const ex=row.examples?.[kind];
      if(!row[kind] || !ex)return [];
      const values=[example(ex.before),example(ex.after)].filter(Boolean);
      return values.length?[`<li><b>${rules[row.rule]} · ${label}</b><span>${values.join(" → ")}</span></li>`]:[];
    }));
    return `<header><span>试算结果 · 仅查看</span><small>依据 v${n(r.revision)}</small></header>
      <h3 tabindex="-1">${r.events?summary:"暂无可用于试算的日志"}</h3>
      <p class="cp-trial-asof">${n(r.events)} 条留存日志　·　${stamp} 本地时间</p>
      ${r.events?`<div class="cp-trial-totals"><div>当前触发 <b>${n(t.before)}</b></div>${arrow}<div>草稿触发 <b>${n(t.after)}</b></div></div>
      <ul class="cp-trial-rows">${r.rules.map(row=>`<li><div><b>${rules[row.rule]}</b>
        <span>${n(row.before)}　→　${n(row.after)}</span></div>
        <small>${Object.entries(names).filter(([k])=>row[k]).map(([k,label])=>label+" "+n(row[k])).join("　·　")||"无变化"}</small></li>`).join("")}</ul>
      ${sample.length?`<details class="cp-trial-examples"><summary>核对变化样例 · 每类最近一条</summary><ul>${sample.join("")}</ul></details>`:""}
      <p>以规则和末条事件对齐。触发数相同，也可能换了登录或读取证据。历史案件保留原记录。</p>`:
      '<p>先在总览载入合成日志或从日志接入页导入。当前没有可比较的样本，无法评估阈值影响。</p><button type="button" data-tab="overview">回到总览</button>'}`;
  }
  function hint(analyst) {
    if(!analyst)return '<header>权限说明</header><h3>按版本发布</h3><p>当前账号可维护阈值。试算会使用留存的行为日志，需要分析员权限。</p>';
    return `<header>如何试算</header><h3>改一个阈值，观察两条线索</h3>
      <p>总览的合成日志中有一次 500 行的读取。把批量阈值调到 600 行，这条读取还会触发告警吗？它参与的外连关联呢？</p>
      <button type="button" data-trial-example>将草稿设为 600 行</button>
      <p>试算只读取当前租户的留存日志。不会创建案件、修改生效策略或改变工具权限。</p>`;
  }

  window.createPolicyStudio=function({root,state,hasRole,api,activate,expired}) {
    function view(d) {
      const p=d.detection_policy, admin=hasRole("admin"), analyst=hasRole("analyst");
      const published=state.output?.id==="detection" && state.output.revision===p.revision;
      return `${published?`<p tabindex="-1" class="cp-finding cp-threshold-success">检测策略 v${n(p.revision)} 已发布。已有案件保留原证据，可在“风险与调查”重新关联留存日志。</p>`:""}
        ${signal(p)}${admin||analyst?`<section class="cp-policy-pair">
        <form class="cp-card cp-policy-edit" id="${admin?"cp-policy":"cp-policy-try"}" data-thresholds>
          <div><h2>阈值草稿</h2><button type="button" data-policy-reset>还原生效值</button></div>
          ${fields.map(([key,label,unit,min,max])=>`<label><span>${label}<small>${n(min)} – ${n(max)} ${unit}</small></span>
            <input type="number" inputmode="numeric" name="${key}" value="${p[key]}" min="${min}" max="${max}" step="1" required></label>`).join("")}
          <footer>${analyst?'<button type="submit" data-policy-preview>只读试算</button>':""}
            ${admin?'<button type="button" data-policy-stage disabled>检查并发布</button>':"<small>仅管理员可发布</small>"}</footer>
          <div data-policy-confirm hidden></div>
        </form>
        <section class="cp-card cp-trial" aria-label="试算影响" aria-live="polite">${hint(analyst)}</section>
        </section>`:'<p class="cp-card">试算需要分析员权限，发布需要管理员权限。</p>'}`;
    }
    function mount() {
      const f=root.querySelector("form[data-thresholds]");
      if(!f)return;
      const admin=hasRole("admin"),analyst=hasRole("analyst"),p=state.data.detection_policy;
      const panel=root.querySelector(".cp-trial");
      const confirm=f.querySelector("[data-policy-confirm]");
      const stage=f.querySelector("[data-policy-stage]");
      const reset=f.querySelector("[data-policy-reset]");
      const values=()=>Object.fromEntries(fields.map(([key])=>[key,f.elements[key].valueAsNumber]));
      let staged=null,run=0,last=null;
      function cancel(){
        staged=null;confirm.hidden=true;confirm.replaceChildren();
      }
      function sync(){
        if(stage)stage.disabled=state.busy || !f.checkValidity() || same(p,values());
        reset.disabled=state.busy || same(p,values());
        const submit=f.querySelector("[data-policy-preview]");
        if(submit)submit.disabled=state.busy;
      }
      function changed(){
        ++run;last=null;cancel();sync();
        panel.removeAttribute("aria-busy");panel.innerHTML=hint(analyst);
      }
      f.addEventListener("input",changed);
      reset.addEventListener("click",()=>{
        fields.forEach(([key])=>f.elements[key].value=p[key]);changed();
        f.elements.bulk_rows.focus();
      });
      panel.addEventListener("click",event=>{
        if(!event.target.closest("[data-trial-example]") || state.busy)return;
        f.elements.bulk_rows.value=600;changed();f.elements.bulk_rows.focus();
      });
      f.addEventListener("submit",async event=>{
        event.preventDefault();event.stopPropagation();
        if(!analyst || state.busy || state.tab!=="policies" || !f.reportValidity())return;
        const draft=values(),ticket=++run,token=state.token;
        cancel();last=null;
        f.querySelector("[data-policy-preview]").disabled=true;
        if(stage)stage.disabled=true;
        panel.setAttribute("aria-busy","true");
        panel.innerHTML='<p role="status">正在用同一批日志比较两组阈值…</p>';
        try{
          const result=await api("/policy/preview",{...draft,revision:p.revision});
          if(ticket!==run || !f.isConnected || token!==state.token)return;
          if(!isReport(result,p,draft) || !same(draft,values()))throw new Error("Mismatch");
          last=draft;panel.innerHTML=report(result);
        }catch(error){
          if(!state.token){expired(error.message);return}
          if(ticket!==run || !f.isConnected || token!==state.token)return;
          const message=error.status===403?"当前身份没有试算权限，请刷新状态。":
            error.status===429?"正在处理另一次试算，请稍后重试。":
            error.message.includes("revision changed")?"生效版本已变化，请刷新状态再编辑。":
            "未取得可核对的完整结果。草稿已保留，请稍后重试。";
          panel.innerHTML=`<h3 tabindex="-1">未完成试算</h3><p role="alert">${message}</p>`;
        }finally{
          if(ticket===run && f.isConnected){
            panel.removeAttribute("aria-busy");sync();
            panel.querySelector("h3")?.focus({preventScroll:window.innerWidth>980});
          }
        }
      });
      stage?.addEventListener("click",()=>{
        if(!admin || state.busy || !f.reportValidity() || same(p,values()))return;
        staged=values();
        confirm.hidden=false;
        confirm.innerHTML=`<h3 tabindex="-1">发布为 v${n(p.revision+1)}？</h3>
          ${fields.filter(([k])=>staged[k]!==p[k]).map(([k,label,unit])=>`<p>${label}　${format(k,p[k])} → <b>${format(k,staged[k])}${k==="window_seconds"?"":" "+unit}</b></p>`).join("")}
          <p>${same(last,staged)?"已按本次草稿试算。":"这份草稿尚未试算。"}发布后用于新日志与后续重新关联，既有案件不会删除。</p>
          <div><button type="button" data-policy-cancel>取消</button>
          <button type="button" data-policy-commit>确认发布 v${n(p.revision+1)}</button></div>`;
        confirm.querySelector("h3").focus();
      });
      confirm.addEventListener("click",event=>{
        if(event.target.closest("[data-policy-cancel]")){cancel();stage.focus();return}
        if(!event.target.closest("[data-policy-commit]") || state.busy || !staged)return;
        if(!admin || p.revision!==state.data?.detection_policy?.revision ||
          !f.reportValidity() || !same(staged,values())){changed();return}
        activate({...staged,revision:p.revision});
      });
      sync();
    }
    return {view,mount};
  };
})();
