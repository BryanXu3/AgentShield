/* Review a single version of an outbound record. Never turn a comparison into an action. */
"use strict";
(() => {
  const labels = {
    same:"仍匹配原来的三条记录",
    policy_changed:"策略已换，引用的三条记录相同",
    relinked:"同一笔外连，关联记录有变化",
    no_match:"按当前策略未匹配到完整链路",
    egress_unavailable:"原外连的版本已无法核实"
  };
  const fieldNames={login:"登录",read:"批量读取或导出"};
  const rule="login_bulk_external_egress";
  const natural=n=>Number.isSafeInteger(n)&&n>=0;
  const metric=o=>o && natural(o.rows)&&natural(o.bytes)&&[o.elapsed_seconds,o.read_to_egress_seconds]
    .every(n=>Number.isFinite(n)&&n>=0)&&o.elapsed_seconds>=o.read_to_egress_seconds;
  const sameEvidence=(a,b)=>Array.isArray(a)&&a.length===3&&Array.isArray(b)&&b.length===3 && a.every((v,i)=>
    ["source","event_id","source_version"].every(k=>typeof v?.[k]==="string"&&v[k]===b?.[i]?.[k]));
  function agreesWithCard(measured,card){
    if(!metric(measured)||!Array.isArray(card.timing)||card.timing.length!==3||
       !card.timing.every(t=>Number.isFinite(t?.time)))return false;
    const [login,read,outbound]=card.timing;
    return measured.rows===read.rows && measured.bytes===outbound.bytes &&
      measured.elapsed_seconds===outbound.time-login.time &&
      measured.read_to_egress_seconds===outbound.time-read.time &&
      (!Object.hasOwn(card,"window_seconds") || measured.elapsed_seconds<=card.window_seconds);
  }
  function agreesWithPolicy(measured,policy){
    return metric(measured) &&
      [policy.window_seconds,policy.bulk_rows,policy.egress_bytes].every(n=>natural(n)&&n>0) &&
      measured.elapsed_seconds<=policy.window_seconds && measured.rows>=policy.bulk_rows &&
      measured.bytes>=policy.egress_bytes;
  }
  const seconds=n=>n>0&&n<.001?"不足 0.001 秒":n.toLocaleString("zh-CN",{maximumFractionDigits:3})+" 秒";
  function valid(d,original,fresh){
    const f=fresh.incidents.find(c=>c.id===original.id);
    if(!f || f.rule!==rule || !sameEvidence(f.evidence,original.evidence) || d?.schema!=="egress-review/1" ||
      d.incident_id!==original.id || !Object.hasOwn(labels,d.match_status) ||
      d.policy_revision!==f.policy_revision || d.policy_revision!==original.policy_revision ||
      d.current_policy_revision!==fresh.detection_policy?.revision ||
      ![d.policy_revision,d.current_policy_revision,d.history_count,d.policy_count].every(natural) ||
      d.policy_count<1 || d.policy_count>d.history_count || typeof d.current_case_exists!=="boolean" ||
      typeof d.evidence_current!=="boolean" || d.evidence_current!==f.evidence_current ||
      !(d.evidence_current?agreesWithCard(d.recorded,f):d.recorded===null) ||
      !Array.isArray(d.changed_steps) || new Set(d.changed_steps).size!==d.changed_steps.length ||
      !d.changed_steps.every(v=>typeof v==="string"&&Object.hasOwn(fieldNames,v)))return false;
    if(["egress_unavailable","no_match"].includes(d.match_status)){
      return !d.changed_steps.length && !d.current_case_exists && d.current===null &&
        (d.match_status!=="egress_unavailable"||!d.evidence_current);
    }
    if(!agreesWithPolicy(d.current,fresh.detection_policy))return false;
    if(d.recorded && (d.current.bytes!==d.recorded.bytes ||
       (!d.changed_steps.includes("login") && d.current.elapsed_seconds!==d.recorded.elapsed_seconds) ||
       (!d.changed_steps.includes("read") && (d.current.rows!==d.recorded.rows ||
         d.current.read_to_egress_seconds!==d.recorded.read_to_egress_seconds))))return false;
    if(d.current_case_exists && ((d.match_status!=="same" && d.history_count<2) ||
       (d.policy_revision!==d.current_policy_revision && d.policy_count<2)))return false;
    if(d.match_status==="relinked")return d.changed_steps.length>0;
    return d.changed_steps.length===0 && d.evidence_current &&
      ["rows","elapsed_seconds","read_to_egress_seconds"].every(k=>d.current[k]===d.recorded[k]) &&
      (d.match_status==="same"?d.policy_revision===d.current_policy_revision&&d.current_case_exists:
        d.policy_revision!==d.current_policy_revision);
  }
  function reason(d){
    if(d.match_status==="egress_unavailable")return "原始外连已缺失或版本不同。不能用同号新记录替代，请先核对留存和来源。";
    if(d.match_status==="no_match")return "请结合规则阈值和证据留存期复核。当前未匹配，不能据此否定已记录的外连。";
    const steps=d.changed_steps.map(v=>fieldNames[v]).join("、");
    const first=steps?steps+"的引用有变化。请先核对日志到达顺序和策略版本。":
      "比较的是同一外连引用的三个证据版本。";
    return first+(d.current_case_exists?"现行组合已有对应案件。":"现行组合尚未建案。对照只读，不会自动重新关联。");
  }
  function comparison(d){
    const measure=(name,v,missing)=>`<div><b>${name}</b>${v?`
      <strong>${v.rows.toLocaleString("zh-CN")} <small>行</small></strong>
      <span>登录至外连　${seconds(v.elapsed_seconds)}</span>
      <span>读取至外连　${seconds(v.read_to_egress_seconds)}</span>`:`<span>${missing}</span>`}</div>`;
    return `<section class="cp-eg-result" data-match="${d.match_status}" tabindex="-1" aria-label="同一外连复核结果">
        <div class="cp-eg-label"><span>同一外连　·　${d.history_count} 张关联案件　·　${d.policy_count} 个策略版本</span>
          <span>${d.evidence_current?"原证据版本可核":"原证据待核"}</span></div>
        <h4>${labels[d.match_status]}</h4><p>${reason(d)}</p>
        <div class="cp-eg-pair">${measure("记录时 · v"+d.policy_revision,d.recorded,"原证据未齐，不重建数值")}
          ${measure("本次复算 · v"+d.current_policy_revision,d.current,d.match_status==="no_match"?"没有完整匹配":"外连不可核对")}</div>
        <p>按来源、事件编号和原始版本核对同一次外连。历史张数含本案，不含单条批量告警。结果以本次查询时留存的数据为准。</p>
      </section>`;
  }
  window.createEgressReview=({root,safe,state,api,hasRole,render})=>{
    function view(incident){
      if(incident.rule!==rule || !hasRole("analyst") || !natural(incident.policy_revision) ||
        !sameEvidence(incident.evidence,incident.evidence))return "";
      const matching=state.output?.egress?.incident_id===incident.id?state.output.egress:null;
      return `<div class="cp-eg-review">
        <div class="cp-eg-tools"><button type="button" data-egress="${safe(incident.id)}" ${state.busy?"disabled":""}>${matching?"重新核对同一外连":"核对同一外连"}</button>
          <a href="/arrival.html#ABEDC-14" target="_blank" rel="noopener">一次外连为什么有三张案件 ↗</a></div>
        ${matching?comparison(matching):""}</div>`;
    }
    async function read(id){
      const original=state.data?.incidents.find(c=>c.id===id&&c.rule===rule);
      if(!original||!hasRole("analyst")||state.tab!=="incidents"||state.busy)return;
      const user=state.data.identity;
      state.busy=true;state.output=null;state.error="";render();
      let result,error;
      try {
        result=await api("/incidents/"+encodeURIComponent(id)+"/egress-review");
      } catch(e){error=e}
      try{
        if(state.token){
          const fresh=await api("/snapshot");
          state.data=fresh;
          if(error || user.tenant!==fresh.identity.tenant || user.subject!==fresh.identity.subject ||
             !hasRole("analyst") || !valid(result,original,fresh)){
            state.error=error?.status===429?"另一项复核正在进行，请稍后重试。":
              "未能核对这次外连的有效证据和权限。请在最新案件中重新选择。";
          } else {
            state.output={egress:result};
          }
        }else state.error="当前登录已失效，请重新登录并刷新工作状态。";
      } catch {
        state.error=state.token?"无法确认最新权限和案件状态。请刷新后重试。":"当前登录已失效，请重新登录并刷新工作状态。";
      } finally {
        state.busy=false;render();
        const target=root.querySelector(".cp-error, .cp-eg-result");
        if(target){target.tabIndex=-1;target.focus()}
      }
    }
    return {view,read};
  };
})();
