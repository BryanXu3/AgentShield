/* A role preview belongs to one subject revision, operator session and exact form state. */
"use strict";
(() => {
  const roles = {
    requester: ["申请人", "发起业务委托，在授权范围内调用工具"],
    analyst: ["分析员", "读取审计、调查案件并试算检测策略"],
    approver: ["审批人", "复核他人的操作，不能批准自己的申请"],
    admin: ["管理员", "维护账号、日志源、检测策略与授权"]
  };
  const counters = {
    bound_grants: "持有的授权",
    pending_requests: "发起待审",
    approved_requests: "获批待执行",
    signed_approvals: "签署待执行"
  };
  const everyone = Object.keys(roles);
  const number = n => Number.isSafeInteger(n) && n >= 0;
  const validRoles = a => Array.isArray(a) && a.every(k=>Object.hasOwn(roles,k)) && new Set(a).size === a.length;
  const equal = (a,b) => validRoles(a) && validRoles(b) && a.length===b.length && a.every(v=>b.includes(v));
  const diff = (a,b) => a.filter(r=>!b.includes(r));
  const status = active => active?"启用":"停用";
  const names = list => list.map(k=>roles[k][0]).join("、") || "无";
  const proper = (r,subject) => r && r.subject===subject && number(r.revision) && validRoles(r.roles) &&
    typeof r.active==="boolean" && (r.revision>0?r.roles.length>0:r.roles.length===0&&!r.active);
  const same = (a,b) => a && b && a.subject===b.subject && a.expected_revision===b.expected_revision &&
    a.active===b.active && equal(a.roles,b.roles);
  function matches(r,base,draft) {
    return r && r.subject===base.subject && r.revision===base.revision &&
      r.before?.revision===base.revision && r.before.active===base.active && equal(r.before.roles,base.roles) &&
      r.active===draft.active && equal(r.roles,draft.roles) && r.changed===true &&
      equal(r.added,diff(draft.roles,base.roles)) && equal(r.removed,diff(base.roles,draft.roles)) &&
      r.impact && Object.keys(counters).every(k=>number(r.impact[k])) &&
      Number.isFinite(r.as_of) && Number.isFinite(new Date(r.as_of*1000).getTime());
  }
  window.createSubjectReview = function({root,safe,state,api,hasRole,perform,expired}) {
    function view(d) {
      if(!hasRole("admin"))return "";
      const done=state.output, updated=done?.subject && validRoles(done.roles) && typeof done.active==="boolean";
      const locked=state.busy?"disabled":"";
      return `<form class="cp-card cp-people" id="cp-subject" autocomplete="off">
        <div class="cp-person-head"><div><h3>账号与角色</h3>
          <p>按账号核对当前角色，再查看变动会牵涉哪些授权和审批。</p></div>
          <span>租户　<b>${safe(d.identity.tenant)}</b></span></div>
        ${updated?`<p role="status" tabindex="-1" class="cp-finding cp-person-done"><b>${safe(done.subject)}</b> 的角色记录已保存　·　${status(done.active)}　·　${names(done.roles)}</p>`:""}
        <div class="cp-person-entry">
          <label>本机用户名或身份提供方的主体编号
            <input name="subject" placeholder="输入完整账号" required maxlength="200" spellcheck="false" autocapitalize="off" ${locked}></label>
          <button type="submit" data-person-read ${locked}>读取当前角色</button>
        </div>
        <p class="cp-person-tip" data-person-tip>新登记只建立角色映射，不会创建本机密码。演练可输入 <code>reviewer</code> 查看审批人的配置。</p>
        <div data-person-grid></div>
        <p tabindex="-1" role="status" data-person-alert hidden></p>
      </form>`;
    }

    function editor(base) {
      const registered=base.revision>0;
      return `<section class="cp-person-edit">
        <div class="cp-person-snapshot"><span>${safe(base.subject)}</span>
          <b>${registered?"v"+base.revision+" · "+status(base.active):"尚未登记"}</b>
          <span>${registered?names(base.roles):"请按职责选择初始角色"}</span></div>
        <fieldset><legend>调整后的角色</legend>
          <div class="cp-person-roles">${everyone.map(k=>`<label>
            <input type="checkbox" name="roles" value="${k}" ${base.roles.includes(k)?"checked":""}>
            <span><b>${roles[k][0]}</b><small>${roles[k][1]}</small></span></label>`).join("")}</div>
        </fieldset>
        <div class="cp-person-choose">
          <label>账号状态<select name="active">
            <option value="true">启用</option>
            <option value="false" ${registered&&!base.active?"selected":""}>停用</option>
          </select></label>
          <button type="button" data-person-preview disabled>预览变更影响</button>
        </div>
      </section><section class="cp-person-impact" data-person-impact aria-live="polite"></section>`;
    }
    function advice(base,draft) {
      const added=diff(draft.roles,base.roles),removed=diff(base.roles,draft.roles);
      const own=base.subject===state.data.identity.subject;
      const blocked=!draft.roles.length?"至少保留一种角色。停用账号可在下方选择账号状态。":
        own && (!draft.roles.includes("admin")||!draft.active)?"请由另一名管理员停用你的账号或撤下你的管理员角色。":
        base.revision && !added.length && !removed.length && base.active===draft.active?"账号与原配置相同，没有可提交的变更。":"";
      const hint=added.includes("admin")?"增加管理员将允许该账号维护其他人的角色。请先确认确有这一职责。":
        !draft.active?"停用后该账号不能继续通过身份校验。角色记录仍保留，重新启用会再次更新版本。":
        draft.roles.includes("approver") && (draft.roles.includes("requester")||draft.roles.includes("analyst"))?
          "同时具备申请和审批能力时，仍需另一名合格审批人处理本人的申请。":
          "身份版本变化后，依赖原版本的任务需要重新核验。即使将来恢复相同角色，原来的版本号也不会恢复。";
      return {blocked,hint,added,removed};
    }
    function changes(base,draft,info) {
      return `<div class="cp-person-diff">
        <span>增加　<b>${names(info.added)}</b></span>
        <span>移除　<b>${names(info.removed)}</b></span>
        <span>状态　<b>${base.revision?status(base.active):"未登记"} → ${status(draft.active)}</b></span>
      </div>`;
    }
    function impact(base,draft,info,r) {
      if(!r)return `<h4>变更草稿</h4>${changes(base,draft,info)}
        <p>${info.blocked||info.hint}</p>
        <p class="cp-person-foot">预览会读取当前账号关联的任务，提交前可以随时改选。</p>`;
      const when=new Date(r.as_of*1000).toLocaleString("zh-CN",{hour12:false});
      return `<h4 tabindex="-1">${safe(r.subject)}　·　${r.revision?"v"+r.revision+" → ":""}v${r.revision+1}</h4>
        ${changes(base,draft,info)}
        <div class="cp-person-metrics">${Object.entries(counters).map(([key,label])=>`<span><b>${r.impact[key].toLocaleString("zh-CN")}</b>${label}</span>`).join("")}</div>
        <p>${info.hint}</p>
        <p class="cp-person-foot">${when} 本地时间。按当前身份版本统计未过期的关联记录。它们还可能受到其他条件限制，数量不代表新增失败次数。</p>
        <div class="cp-actions">
          <button type="button" data-person-cancel>返回修改</button>
          <button type="button" data-person-apply>确认${!r.revision?"登记":base.active&&!r.active?"停用":"变更"}账号</button>
        </div>`;
    }

    function mount() {
      const f=root.querySelector("#cp-subject");
      if(!f || state.busy || !hasRole("admin"))return;
      const input=f.elements.subject, id=state.data.identity, token=state.token;
      const grid=f.querySelector("[data-person-grid]"), alert=f.querySelector("[data-person-alert]");
      const tip=f.querySelector("[data-person-tip]"), read=f.querySelector("[data-person-read]");
      let generation=0, base=null, staged=null;
      const live=ticket=>ticket===generation && f.isConnected && token===state.token &&
        state.tab==="policies" && !state.busy && state.data?.identity===id && hasRole("admin");
      function note(message="",focus=false) {
        alert.textContent=message;
        alert.hidden=!message;
        if(focus && message)alert.focus();
      }
      function reset() {
        generation++;base=null;staged=null;
        grid.replaceChildren();
        grid.removeAttribute("aria-busy");
        tip.hidden=false;
        read.disabled=false;note();
        f.querySelector(".cp-person-done")?.remove();
        if(state.output?.subject && state.output?.roles) {
          state.output=null;
          root.querySelector("#cp-output")?.remove();
        }
      }
      function draft() {
        if(!base || input.value!==base.subject)return null;
        return {subject:base.subject,expected_revision:base.revision,active:f.elements.active.value==="true",
          roles:[...f.querySelectorAll("[name=roles]:checked")].map(el=>el.value)};
      }
      function edit() {
        ++generation;
        staged=null;
        const value=draft();
        if(!value){reset();return}
        const info=advice(base,value);
        grid.removeAttribute("aria-busy");
        const preview=f.querySelector("[data-person-preview]");
        preview.disabled=Boolean(info.blocked);
        f.querySelector("[data-person-impact]").innerHTML=impact(base,value,info,null);
        note(info.blocked && (!equal(base.roles,value.roles)||base.active!==value.active)?info.blocked:"");
      }
      function failed(error,ticket) {
        if(!state.token){expired("登录已失效，请重新登录再读取账号。");return}
        if(!live(ticket))return;
        if(error.status===403 || error.status===409)reset();
        if(base)edit();
        note(error.status===409?"账号版本已变化，请重新读取后核对。":
          error.status===403?"当前账号没有权限执行此操作，请刷新并确认管理员资格。":
          error.status===400?"请检查账号与角色。账号不能包含控制字符或首尾空格。":
          "未取得一致的账号信息，请重新读取。",true);
      }
      input.addEventListener("input",reset);
      f.addEventListener("submit",async event=>{
        event.preventDefault();event.stopPropagation();
        if(!live(generation) || read.disabled)return;
        reset();
        const subject=input.value;
        if(!subject || subject!==subject.trim()){note("请输入完整账号，不要添加首尾空格。",true);return}
        const ticket=generation;
        read.disabled=true;note("正在读取当前角色…");
        try{
          const result=await api("/subjects/inspect",{subject});
          if(!live(ticket) || input.value!==subject)return;
          if(!proper(result,subject))throw new Error("Inconsistent subject");
          base=result;tip.hidden=true;read.disabled=false;
          grid.innerHTML=editor(base);
          edit();
          const first=grid.querySelector("input");
          first.focus({preventScroll:innerWidth>850});
        }catch(error){
          if(live(ticket))read.disabled=false;
          failed(error,ticket);
        }
      });
      grid.addEventListener("change",edit);
      grid.addEventListener("click",async event=>{
        const action=event.target.closest("button");
        if(!action || action.disabled || !live(generation) || !base)return;
        const value=draft();
        if(!value){reset();return}
        const info=advice(base,value);
        if(action.hasAttribute("data-person-cancel")){
          edit();grid.querySelector("[data-person-preview]").focus();return;
        }
        if(info.blocked){edit();return}
        if(action.hasAttribute("data-person-preview")){
          edit();
          const ticket=generation;
          action.disabled=true;grid.setAttribute("aria-busy","true");note("正在核对授权与审批记录…");
          try{
            const result=await api("/subjects/preview",value);
            if(!live(ticket))return;
            if(!same(value,draft()) || !matches(result,base,value))throw new Error("Mismatched preview");
            staged=value;note();grid.removeAttribute("aria-busy");
            const panel=grid.querySelector("[data-person-impact]");
            panel.innerHTML=impact(base,value,info,result);
            panel.querySelector("h4").focus({preventScroll:innerWidth>850});
          }catch(error){failed(error,ticket)}
          return;
        }
        if(!action.hasAttribute("data-person-apply") || !same(value,staged)){edit();return}
        ++generation;
        await perform(async()=>{
          try{
            const result=await api("/subjects",value);
            if(result?.subject!==value.subject || result.active!==value.active || !equal(result.roles,value.roles))throw new Error();
            return result;
          }catch(error){
            if(!state.token)throw error;
            throw new Error(error.status===409?"账号版本已变化，本次更改未保存。请重新读取当前角色后再预览。":
              error.status===403?"账号变更被拒绝，请核对当前管理员资格。":
              "未能确认账号变更结果。请先重新读取账号，避免重复提交。");
          }
        });
      });
    }
    return {view,mount};
  };
})();
