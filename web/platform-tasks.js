(() => {
  "use strict";
  if (!document.querySelector('meta[name="agentshield-app"][content="control-plane"]')) return;

  const taskTitles = {support:"客服核对",investigation:"调查取证",analytics:"统计分析"};
  const resourceTitles = {"C-0000001":"客户记录","knowledge-support":"退款政策","security-events":"审计事件",analytics:"匿名统计"};
  const columns = {
    customer_ref:"客户编号",segment:"客群",region:"地区",service_status:"服务状态",title:"标题",body:"正文",
    event_id:"事件 ID",category:"事件类型",summary:"事件摘要",time:"发生时间",actor:"事件主体",group:"分组",count:"数量"
  };
  const useNames = {report:"内部报告"};
  const types = {customer:"客户记录",knowledge:"内部知识",logs:"审计日志",aggregate:"汇总数据",derived:"派生材料"};
  const toolLabels={query_customer:"查客户",search_knowledge:"查政策与知识",query_events:"查事件",aggregate:"取统计结果"};
  const accessNames={"internal-case":"内部工单","internal-analytics":"内部分析","local-agent":"本地 Agent","local-model":"本机模型","local-embedding":"向量检索","control-plane":"本地控制台"};
  const classification={confidential:"机密",internal:"内部",public:"公开",restricted:"严格受限"};
  const profiles = {
    support:[
      {id:"region",title:"只查地区",agent:"support-agent",ttl:180,fields:{"C-0000001":["region"]},uses:[]},
      {id:"refund",title:"核对退款条件并提交报告",agent:"support-agent",ttl:600,fields:{"C-0000001":["segment","region"],"knowledge-support":["title","body"]},uses:["report"]},
      {id:"knowledge",title:"只查政策",agent:"knowledge-agent",ttl:300,fields:{"knowledge-support":["title","body"]},uses:[]}
    ],
    investigation:[
      {id:"evidence",title:"核对单个案件引用",agent:"investigation-agent",ttl:300,fields:{"security-events":["event_id","category","time"]},uses:[]},
      {id:"case",title:"调查已关联事件并提交报告",agent:"investigation-agent",ttl:600,fields:{"security-events":["event_id","category","time","actor","summary"]},uses:["report"]}
    ],
    analytics:[{id:"aggregate",title:"只读分组统计",agent:"analytics-agent",ttl:180,fields:{analytics:["group","count"]},uses:[]}]
  };
  const caseTitle = {login_bulk_external_egress:"登录、批量访问与外连",bulk_data_access:"批量访问",network_sensor_alert:"网络告警"};
  const target = purpose=>purpose==="analytics"?"internal-analytics":"internal-case";
  const short = id=>String(id||"").slice(-9);
  const list = value=>[...value];
  const nameOf=(dict,key)=>Object.hasOwn(dict,key)?dict[key]:key;
  const kind = (d,o)=>o.resource==="derived"?"derived":d.resources.find(r=>r.id===o.resource)?.type||"source";
  const ready = d=>d.incidents.filter(c=>c.evidence_current===true && c.status==="open").sort((a,b)=>b.time-a.time);
  const allowed=(grant,id)=>(grant?.resource_fields?.[id]||grant?.fields||[]).filter(k=>grant.fields.includes(k));
  const canReport=g=>g.actions.includes("export_report") && g.recipients.includes(target(g.purpose));
  const stored=(d,grant)=>d.objects.filter(o=>o.valid && o.grant===grant?.id && o.owner===d.identity.subject).sort((a,b)=>b.created-a.created);

  window.createTaskForms = ({root,state,safe,form,select,textarea,field,hasRole,available,owns})=>{
    const option=(key,text,selected=false)=>`<option value="${safe(key)}" ${selected?"selected":""}>${safe(text)}</option>`;
    const check=(prop,key,label,chosen=false,help="")=>`<label class="cp-choice">
      <input type="checkbox" ${prop}="${safe(key)}" ${chosen?"checked":""}>
      <span><b>${safe(label)}</b>${help?`<small>${safe(help)}</small>`:""}</span></label>`;
    const message=(form,text)=>{
      const submit=form.querySelector("button");
      const p=form.querySelector(".cp-prerequisite");
      p.textContent=text;
      p.hidden=!text;
      submit.disabled=Boolean(state.busy||text);
    };
    const prerequisite='<p class="cp-prerequisite" hidden></p>';
    const myGrants=d=>d.grants.filter(g=>available(g)&&owns(g));
    const scopeName=g=>({evidence:"仅案件引用",window:"同主体时间窗",tenant:"租户范围"}[g.event_scope]||nameOf(taskTitles,g.purpose));
    const grantOption=(g,s)=>option(g.id,`${short(g.id)} · ${scopeName(g)} · ${g.agent} · v${g.revision}`,g.id===s);
    const grantOptions=(gs,s)=>gs.map(g=>grantOption(g,s)).join("");
    const incidentOptions=(items,s)=>items.map(i=>option(i.id,`${short(i.id)} · ${nameOf(caseTitle,i.rule)} · ${i.actor} · ${i.evidence.length} 条`,i.id===s)).join("");
    const availableResources=d=>d.resources.filter(r=>r.active!==false&&r.roles.some(hasRole));
    const objectLabel=(d,o)=>`${nameOf(types,kind(d,o))} · ${short(o.id)} · ${nameOf(classification,o.classification)}`;
    const fieldList=(r,picked)=>`<fieldset class="cp-resource" data-resource="${safe(r.id)}">
      <legend>${safe(nameOf(resourceTitles,r.id))} <small>${safe(r.id)}</small></legend><div>
      ${r.fields.map(f=>check("data-column",f,nameOf(columns,f),picked.includes(f),f)).join("")}</div></fieldset>`;
    const checked=(form,attr)=>list(form.querySelectorAll(`[${attr}]:checked:not(:disabled)`)).map(e=>e.getAttribute(attr));
    const matrix=(form,all=false)=>Object.fromEntries(list(form.querySelectorAll("[data-resource]"))
      .map(r=>[r.dataset.resource,checked(r,"data-column")]).filter(([,selection])=>all||selection.length));
    const countFields=fields=>Object.values(fields).reduce((n,a)=>n+a.length,0);

    function grantForm(d) {
      const purposes=Object.keys(profiles).filter(k=>availableResources(d).some(r=>r.purposes.includes(k)));
      const purpose=state.intent?.caseId?"investigation":state.draft?.purpose;
      const choose=purposes.map(k=>option(k,nameOf(taskTitles,k),k===purpose)).join("");
      return form("cp-grant","按任务签发委托",
        `<div class="cp-task-layout"><div><div class="cp-task-row">
          ${select("业务用途","purpose",choose)}${select("从一个任务开始","profile","")}
        </div><div data-scope-fields></div>
        <div class="cp-case-grant" hidden>
          ${select("关联事件","incident_id",incidentOptions(ready(d),state.intent?.caseId))}
          ${select("允许查询的日志范围","event_scope",option("evidence","仅案件引用的原始事件")+option("window","同一主体在案件时间窗内的事件"))}
          <p data-case-caption></p>
        </div>
        <fieldset class="cp-resource cp-permits"><legend>允许后续使用 <small>按需单独勾选</small></legend><div>
          ${Object.entries(useNames).map(([k,n])=>check("data-use",k,n)).join("")}
        </div></fieldset></div>
        <div class="cp-scope-aside">
          ${field("Agent 名称","agent","support-agent")}
          ${select("有效期","ttl_seconds",[60,180,300,600,900].map(s=>option(s,s/60+" 分钟")).join(""))}
          <div class="cp-scope-summary" aria-live="polite"></div>
        </div></div>${prerequisite}`,"签发当前权限范围的委托");
    }
    function grantArgs(f) {
      const el=f.elements;
      const fields=matrix(f);
      const scope={fields,uses:checked(f,"data-use"),ttl_seconds:Number(el.ttl_seconds.value)};
      const result={agent:el.agent.value.trim(),purpose:el.purpose.value,resources:Object.keys(fields),scope};
      if(fields["security-events"]){
        result.incident_id=el.incident_id.value;
        scope.event_scope=el.event_scope.value;
      }
      return result;
    }
    function bindGrant(f,d) {
      const el=f.elements, resources=availableResources(d);
      const eligible=()=>resources.filter(r=>r.purposes.includes(el.purpose.value));
      const plan=()=>profiles[el.purpose.value]?.find(x=>x.id===el.profile.value);
      const scopeBox=f.querySelector("[data-scope-fields]");
      const incidentBox=f.querySelector(".cp-case-grant");
      const draft=state.intent?.caseId?null:state.draft;
      function summarize(save=true){
        const fields=matrix(f), n=countFields(fields), total=eligible().reduce((v,r)=>v+r.fields.length,0);
        const hasEvents=Boolean(fields["security-events"]);
        incidentBox.hidden=!hasEvents;
        el.incident_id.disabled=el.event_scope.disabled=!hasEvents;
        const incident=ready(d).find(c=>c.id===el.incident_id.value);
        if(incident?.actor.startsWith("unattributed:")){
          el.event_scope.value="evidence";
          el.event_scope.options[1].disabled=true;
        }else el.event_scope.options[1].disabled=false;
        f.querySelector("[data-case-caption]").textContent=incident?
          (el.event_scope.value==="evidence"?`仅限已绑定的 ${incident.evidence.length} 条事件，不扩展到相邻日志。`:
           `包含主体 ${incident.actor} 的补充日志，范围为末条事件前 ${incident.window_seconds||900} 秒至后 60 秒。`):
           "先在风险与调查选择仍有效的事件。";
        const request=grantArgs(f), uses=request.scope.uses;
        const names=uses.map(k=>k==="report"?nameOf(accessNames,target(request.purpose)):useNames[k]);
        const targetList=names.length?names.join("、"):"仅本地 Agent 读取";
        const resourcesText=Object.keys(fields).length+" 项资源";
        const level=uses.length?"限定用途":"只读";
        f.querySelector(".cp-scope-summary").innerHTML=`<div><span>本次范围</span><strong>${level}</strong></div>
          <b>${n}<small> / ${total} 项可选字段</small></b><p>${resourcesText} · ${request.scope.ttl_seconds/60} 分钟</p>
          <p class="cp-destinations">${safe(targetList)}</p>
          <p>${uses.includes("report")?"提交内部报告需要独立审批。":"没有内部报告投递权限。"}</p>`;
        let reason = !n?"请至少选择一个字段。":Object.keys(fields).length>20?"一次最多选择 20 项资源。":"";
        if(hasEvents&&!incident)reason="请先在「风险与调查」选择有原始证据的未关闭事件。";
        if(!request.agent)reason="请填写 Agent 名称。";
        message(f,reason);
        if(save)state.draft={...request,profile:el.profile.value};
      }
      function preset(restore=false) {
        const p=plan(), custom=restore&&draft?.purpose===el.purpose.value;
        const fields=custom?draft.scope.fields:(p?.fields||{});
        scopeBox.innerHTML=eligible().map(r=>fieldList(r,fields[r.id]||[])).join("")||'<p>当前身份没有与该用途匹配的资源。</p>';
        el.agent.value=custom?draft.agent:p?.agent||"task-agent";
        el.ttl_seconds.value=String(custom?draft.scope.ttl_seconds:p?.ttl||180);
        if(custom&&draft.incident_id)el.incident_id.value=draft.incident_id;
        el.event_scope.value=custom?draft.scope.event_scope||"evidence":"evidence";
        for(const input of f.querySelectorAll("[data-use]"))input.checked=(custom?draft.scope.uses:p?.uses||[]).includes(input.dataset.use);
        summarize(!restore);
      }
      function purpose(restore=false){
        const choices=profiles[el.purpose.value]||[];
        el.profile.innerHTML=choices.map(p=>option(p.id,p.title,restore&&draft?.profile===p.id)).join("");
        preset(restore);
      }
      f.addEventListener("change",event=>{
        if(event.target===el.purpose)purpose();
        else if(event.target===el.profile)preset();
        else summarize();
      });
      el.agent.addEventListener("input",()=>summarize());
      purpose(true);
    }

    function readForm(d) {
      return form("cp-read","在委托范围内读取",
        `${select("自己的授权","grant_id",grantOptions(myGrants(d),state.selectedGrant))}
        <div class="cp-task-row">${select("工具","tool","")}${select("资源","resource","")}</div>
        <div data-read-columns></div>
        <div data-lookup hidden>${field("检索词","query","退款")}${select("检索方式","retrieval",option("lexical","词法匹配"))}</div>
        <details class="cp-technical"><summary>查看本次工具参数</summary>${textarea("工具参数 JSON","arguments","{}")}</details>
        ${prerequisite}`,"委托调用并记录来源");
    }
    function bindRead(f,d){
      const el=f.elements;
      const choose=()=>myGrants(d).find(g=>g.id===el.grant_id.value);
      const resourceBox=f.querySelector("[data-read-columns]");
      function request(){
        const g=choose(), search=el.tool.value==="search_knowledge";
        const fields=checked(f,"data-read");
        const call={resource:el.resource.value,fields};
        if(search)Object.assign(call,{query:el.query.value,retrieval:el.retrieval.value});
        el.namedItem("arguments").value=JSON.stringify(call,null,2);
        const disabled=!g?"请先签发一项有效委托。":!fields.length?"请在授权范围中选择需要的字段。":"";
        message(f,disabled);
      }
      function update(mode){
        const g=choose(),previous=el.tool.value;
        const resources=d.resources.filter(r=>r.active!==false&&g?.resources.includes(r.id)&&
          allowed(g,r.id).length&&r.actions.some(a=>g.actions.includes(a)));
        if(mode==="grant"){
          const tools=Object.keys(toolLabels).filter(k=>resources.some(r=>r.actions.includes(k)&&g.actions.includes(k)));
          el.tool.innerHTML=tools.map(k=>option(k,toolLabels[k],k===previous)).join("");
        }
        const items=resources.filter(r=>r.actions.includes(el.tool.value));
        const last=el.resource.value;
        el.resource.innerHTML=items.map(r=>option(r.id,nameOf(resourceTitles,r.id),r.id===last)).join("");
        const r=items.find(item=>item.id===el.resource.value);
        const keys=r?r.fields.filter(k=>allowed(g,r.id).includes(k)):[];
        const searching=el.tool.value==="search_knowledge";
        f.querySelector("[data-lookup]").hidden=!searching;
        el.query.disabled=el.retrieval.disabled=!searching;
        el.retrieval.value="lexical";
        const eventMode={evidence:"仅限原始引用",window:"同主体案件窗口",tenant:"租户范围 · 兼容委托"};
        resourceBox.innerHTML=keys.length?`<fieldset class="cp-resource"><legend>本次实际返回</legend><div>${keys.map(k=>check("data-read",k,nameOf(columns,k),true)).join("")}</div></fieldset>
          <p class="cp-target-note">${g?.scope_mode==="task"?"按任务限定":"早期兼容授权"} · ${g.event_scope?safe(eventMode[g.event_scope])+" · ":""}${safe(g.agent)} · 有效至 ${safe(new Date(g.expires*1000).toLocaleTimeString())}</p>`:"";
        request();
      }
      f.addEventListener("change",event=>{
        const t=event.target;
        if(t===el.grant_id)update("grant");
        else if(t===el.tool||t===el.resource)update("tool");
        else if(t!==el.namedItem("arguments"))request();
      });
      el.query.addEventListener("input",request);
      update("grant");
    }

    function objectPicker(d,items,chosen){
      return items.length?`<fieldset class="cp-resource cp-object-picker"><legend>选择证据 <small>只列本次有效对象</small></legend>
        <div>${items.map(o=>check("data-object",o.id,objectLabel(d,o),chosen.has(o.id),
          preview(o.content))).join("")}</div></fieldset>`:"";
    }
    function preview(value){
      const text=typeof value==="string"?value:value==null?"":JSON.stringify(value);
      return text.length>128?text.slice(0,128)+"…":text;
    }
    function deriveForm(d){
      return form("cp-derive","整理带来源的材料",
        `${select("自己的授权","grant_id",grantOptions(myGrants(d),state.selectedGrant))}
        <div data-object-picker></div>
        <details class="cp-technical"><summary>核对父对象编号</summary>${textarea("父对象 ID","parents","[]")}</details>
        <p class="cp-target-note">这里只绑定所选证据。请自行核对事实，避免在报告里加入材料没有支持的结论。</p>
        ${textarea("内部说明","text","请复核所附材料，确认后再处理。")}${prerequisite}`,"保存派生对象");
    }
    function bindEvidence(f,d){
      const el=f.elements;
      function update(){
        const g=myGrants(d).find(g=>g.id===el.grant_id.value);
        const items=stored(d,g);
        let reason=!g?"请先签发一项有效委托。":!items.length?"请在此委托下完成一次读取。":"";
        const selected=new Set();
        const seen=new Set();
        for(const o of items){
          if(selected.size>=30)break;
          if(o.resource==="derived"||seen.has(o.resource))continue;
          seen.add(o.resource);selected.add(o.id);
        }
        if(items.length&&!selected.size)selected.add(items[0].id);
        f.querySelector("[data-object-picker]").innerHTML=objectPicker(d,items,selected);
        el.parents.value=JSON.stringify([...selected]);el.parents.readOnly=true;
        message(f,reason);
      }
      f.addEventListener("change",event=>{
        if(event.target===el.grant_id)update();
        if(event.target.hasAttribute("data-object")){
          const ids=checked(f,"data-object");el.parents.value=JSON.stringify(ids);
          message(f,ids.length&&ids.length<=30?"":"请选择 1 到 30 个来源。");
        }
      });
      update();
    }

    function narrowForm(d) {
      if(!hasRole("admin"))return "";
      const grants=d.grants.filter(available);
      if(!grants.length)return `<section class="cp-card cp-narrow-empty">
        <div><h3>收窄任务授权</h3><p>当前列表中没有可调整的授权。已有授权可按资源取消字段，旧令牌和关联对象随之失效。</p></div>
        ${hasRole("requester")||hasRole("analyst")?'<button type="button" data-tab="resources">查看任务授权</button>':""}
      </section>`;
      return form("cp-narrow","收窄已有授权",select("有效授权","grant_id",grantOptions(grants,state.selectedGrant))+
        '<div data-retain></div><p class="cp-target-note" data-impact></p>'+prerequisite,"收窄字段并使旧上下文失效");
    }
    function bindNarrow(f,d){
      const el=f.elements;
      const current=()=>d.grants.find(g=>g.id===el.grant_id.value);
      function summary(){
        const grant=current();
        if(!grant){message(f,"暂无可调整的有效授权。");return}
        const count=countFields(matrix(f,true));
        const before=grant.resources.reduce((n,id)=>n+allowed(grant,id).length,0);
        const open=d.approvals.filter(a=>a.grant_id===grant.id&&["review","execute"].includes(a.review_state?.state)).length;
        f.querySelector("[data-impact]").textContent=`保留 ${count} / ${before} 项字段。确认后，旧令牌、${d.objects.filter(o=>o.valid&&o.grant===grant.id).length} 个有效对象、${open} 张未执行申请将失效。`;
        message(f,!count?"至少保留一个字段。需关闭授权时请发起撤权审批。":count>=before?"取消勾选希望移除的字段后再提交。":"");
      }
      const render=()=>{
        const g=current();
        f.querySelector("[data-retain]").innerHTML=(g?.resources||[]).map(id=>{
          const keys=allowed(g,id);
          return keys.length?fieldList({id,fields:keys},keys):`<div data-resource="${safe(id)}" hidden></div>`;
        }).join("");
        summary();
      };
      f.addEventListener("change",e=>e.target===el.grant_id?render():summary());
      render();
    }

    function followApproval(a){
      state.intent={kind:"approval",id:a.id,binding:a.binding,action:a.action,
        grantId:a.grant_id,revision:a.grant_revision,caseId:a.incident_id};
    }
    function currentApproval(){
      const i=state.intent;
      if(i?.kind!=="approval")return;
      return state.data.approvals.find(a=>a.id===i.id&&a.binding===i.binding&&a.requester===state.data.identity.subject);
    }
    function actionForm(){
      return form("cp-action",state.intent?.kind==="approval"?"另发一张申请":"申请精确操作",`<div class="cp-task-row">${select("操作","action",
          option("export_report","投递内部报告")+(hasRole("analyst")?option("revoke_grant","撤销事件相关授权")+option("delete_data","撤权并删除授权下对象内容"):""))}
          ${select("目标授权","grant_id","")}</div>
        <div data-action-pick></div>
        <details class="cp-technical"><summary>本次报告对象编号</summary>${textarea("报告对象 ID","objects","[]")}</details>
        <div class="cp-task-row">${field("实际目的地","recipient","internal-case")}${select("绑定事件","incident_id",option("none","无"))}</div>
        <div class="cp-impact" data-review-target></div>${prerequisite}`,"发起审批并暂停工作流");
    }
    function bindAction(f,d){
      const el=f.elements;
      const action=el.namedItem("action"),dest=el.recipient;
      const intent=state.intent;
      const pool=d.grants.filter(g=>available(g));
      const incidentCases=ready(d);
      dest.readOnly=el.objects.readOnly=true;
      const following=intent?.kind==="approval";
      const response=intent?.kind==="response" || following&&intent.action!=="export_report";
      if(response&&hasRole("analyst"))action.value="revoke_grant";
      const incident=intent?.caseId&&incidentCases.find(i=>i.id===intent.caseId);
      // A closed case or unavailable grant must not select the next candidate by position.
      const original=following&&pool.find(g=>g.id===intent.grantId&&g.revision===intent.revision);
      const reset=response&&(!incident||following&&original?.owner!==incident.actor);
      function selectedGrant(from,choices,report){
        if(from==="grant")return choices.find(g=>g.id===el.grant_id.value);
        if(!report&&(reset||intent?.kind==="response"&&choices.length>1))return;
        if(from==="init"&&following)return choices.find(g=>g===original);
        const requested=from==="init"?state.selectedGrant:el.grant_id.value;
        return choices.find(g=>g.id===requested)||choices[0];
      }
      function update(from="init"){
        const report=action.value==="export_report";
        const choices=pool.filter(g=>report?(owns(g)&&canReport(g)):
          incidentCases.some(i=>i.actor===g.owner)&&(!response||reset||g.owner===incident.actor));
        const g=selectedGrant(from,choices,report);
        el.grant_id.innerHTML=(!g&&choices.length?option("","请明确选择目标授权",true):"")+grantOptions(choices,g?.id);
        const items=stored(d,g);
        const picker=f.querySelector("[data-action-pick]");
        let reason="";
        picker.hidden=!report;
        el.objects.closest("details").hidden=!report;
        if(report){
          const ids=items.slice(0,1).map(o=>o.id);
          picker.innerHTML=objectPicker(d,items,new Set(ids));
          el.objects.value=JSON.stringify(ids);
          dest.value=g?target(g.purpose):"";
          el.incident_id.innerHTML=option(g?.case_id||"none",g?.case_id?short(g.case_id)+" · 原授权绑定":"报告未绑定案件");
          if(!g)reason=choices.length?"请重新选择投递报告的授权。":"没有允许内部报告的有效委托，请先按任务签发。";
          else if(!ids.length)reason="先读取证据或整理派生材料，再选择要投递的对象。";
        }else{
          const matches=incidentCases.filter(i=>i.actor===g?.owner);
          const chooseCase=reset&&matches.length>0;
          el.incident_id.innerHTML=(!g?option("","请先选择授权"):chooseCase?option("","请重新选择案件",true):"")+
            incidentOptions(matches,chooseCase?"":incident?.id||el.incident_id.value);
          picker.innerHTML="";
          el.objects.value="[]";
          dest.value="control-plane";
          if(!choices.length)reason="没有与事件主体匹配的有效授权。请回到「风险与调查」核对主体和原始事件。";
          else if(!g)reason=reset?"原目标已不可用。如需另发处置申请，请重新选择授权和案件。":"同一主体有多份授权，请按编号和范围选择本次处置的目标。";
          else if(chooseCase)reason="请核对新目标并选择要绑定的案件。";
        }
        message(f,reason);
        impact();
      }
      function impact(){
        const g=pool.find(grant=>grant.id===el.grant_id.value);
        const report=action.value==="export_report";
        const selected=JSON.parse(el.objects.value);
        const affected=d.objects.filter(o=>o.valid&&o.grant===g?.id).length;
        const linked=incidentCases.find(i=>i.id===el.incident_id.value);
        const text=report?`投递 ${selected.length} 份材料到${nameOf(accessNames,dest.value)}。正文和来源摘要在提交时固定。`:
          (linked?`关联 ${linked.evidence.length} 条事件。`:"尚未选择案件。")+
          `快照中可见 ${affected} 个有效对象。执行时该授权下的对象将失效${action.value==="delete_data"?"，并清理对象内容":""}。`;
        f.querySelector("[data-review-target]").innerHTML=g?`<b>${safe(g.owner)} · ${safe(g.agent)} · v${g.revision}</b>
          <p>委托 ${safe(short(g.id))} · ${safe(scopeName(g))}${g.case_id?" · 原案件 "+safe(short(g.case_id)):""}</p>
          <p>${safe(text)}需经他人复核，申请人再执行。</p>
          ${report?"":"<p>按事件主体筛选授权，请单独核实要撤销的目标。</p>"}`:"";
      }
      f.addEventListener("change",e=>{
        if(e.target.hasAttribute("data-object")){
          const ids=checked(f,"data-object");
          el.objects.value=JSON.stringify(ids);
          message(f,ids.length&&ids.length<=30?"":"请选择 1 到 30 个报告对象。");impact();
        }else if(e.target===el.incident_id){
          if(action.value!=="export_report")message(f,el.grant_id.value&&el.incident_id.value?"":"请选择本次处置的授权和案件。");
          impact();
        }
        else if(e.target===action||e.target===el.grant_id)update(e.target===action?"action":"grant");
      });
      update();
    }

    const targetText=a=>`授权 ${short(a.grant_id)} · v${a.grant_revision}`+
      (a.incident_id?`　·　案件 ${short(a.incident_id)}`:"");
    const confirmed=a=>a.status==="executed"&&a.review_state?.state==="closed"&&
      a.review_state.receipt?.verified===true&&a.review_state.receipt.state==="delivered";
    function receiptFor(a){
      const matches=r=>r?.id===a.id&&r.binding===a.binding&&r.action===a.action&&r.state==="delivered";
      return matches(state.output)?state.output:state.data.receipts.find(matches);
    }
    function receiptImpact(a){
      if(a.action==="export_report")return `已投递 ${a.objects.length} 份材料到${nameOf(accessNames,a.recipient)}`;
      const ids=receiptFor(a)?.invalidated;
      const effect=a.action==="delete_data"?"已撤权并清理对象内容":"已撤销授权";
      return effect+(Array.isArray(ids)?` · ${ids.length} 个失效对象`:"");
    }
    function proof(a) {
      const review=a.review_state;
      if(!review)return "";
      const evidence=review.evidence;
      if(confirmed(a)){
        const report=a.action==="export_report";
        const ids=report?a.objects:receiptFor(a)?.invalidated;
        const showIds=(review.can_query||hasRole("analyst"))&&Array.isArray(ids)&&ids.length;
        const digest=report?"内容摘要 "+a.content_hash?.slice(0,12):"申请绑定 "+a.binding.slice(0,12);
        return `<div class="cp-verified-receipt">
          <b>${safe(targetText(a))}</b><p>${safe(receiptImpact(a))}</p>
          ${showIds?`<p>${report?"材料":"对象"}编号　${safe(ids.slice(0,3).map(short).join("、"))}${ids.length>3?" 等":""}</p>`:""}
          <p>已核对原回执 · ${safe(digest)}${review.can_query?" · 重查不会重复执行":""}</p></div>`;
      }
      if(!["review","execute"].includes(review.state)||!evidence?.verified)return "";
      if(a.action!=="export_report"){
        const affected=state.data.grants.find(g=>g.id===a.grant_id&&g.revision===a.grant_revision);
        const count=state.data.objects.filter(o=>o.valid&&o.grant===a.grant_id&&o.grant_revision===a.grant_revision).length;
        return `<div class="cp-impact"><b>${safe(targetText(a))}</b>
          <p>${affected?safe([affected.owner,affected.agent,scopeName(affected)].join(" · ")):"当前快照未列出目标授权详情。"}
          ${affected?.case_id&&affected.case_id!==a.incident_id?" · 授权原案件 "+safe(short(affected.case_id)):""}</p>
          <p>${evidence.source_count} 条事件引用已复核。快照中可见 ${count} 个有效对象。执行时该授权下的对象将失效。${a.action==="delete_data"?"对象正文也会被清理。":""}</p></div>`;
      }
      const visible=evidence.visibility==="preview";
      return `<details class="cp-approval-proof" open>
       <summary>${evidence.count} 份材料 · ${evidence.source_count} 个来源 · ${visible?"核对投递预览":"核对证据摘要"}</summary>
       <p>${safe(targetText(a))}</p>
       <p>${visible?"展示已净化的节选，全文按内容摘要核对。":"当前身份只可见摘要和分级。"}来源一致不保证自由撰写的结论正确。</p>
       ${evidence.items.map(item=>`<article>
         <b>${safe(nameOf(types,item.kind))} · ${safe(nameOf(classification,item.classification))}${visible?" · "+safe(short(item.id)):""}</b>
         <span>${item.source_count} 个来源</span>
         ${visible?`<p>${safe(item.preview)}${item.truncated?"…":""}</p>
          <small>${item.parents.length?"父对象　"+item.parents.map(id=>safe(short(id))).join("、"):"直接读取"}　${item.sources.map(s=>safe(s)).join("、")}</small>`:""}
       </article>`).join("")}
       <code>内容 SHA-256　${safe(evidence.content_hash)}</code></details>`;
    }
    function nextStep(){
      const result=state.output;
      if(state.busy || state.error || !result)return "";
      let label="",text="",button="";
      const jump=(href,word)=>`<a href="${href}">${word} →</a>`;
      if(result.grant?.id){
        const g=result.grant;
        label="委托已签发";
        text=`${short(g.id)} · ${scopeName(g)} · ${countFields(g.resource_fields)} 项字段 · ${g.ttl_seconds/60} 分钟`;
        button=jump("#cp-read","选择工具读取");
      }else if(result.object?.id){
        label="证据已登记";
        text=`${objectLabel(state.data,result.object)} · ${result.object.source_refs.length} 条来源`;
        button=jump("#cp-derive","核对可见内容");
      }else if(result.parents&&result.content_hash){
        label="已保存派生材料";
        text=`${short(result.id)} · 已绑定 ${result.parents.length} 个父对象`;
        const g=state.data.grants.find(g=>g.id===result.grant);
        if(g&&canReport(g))button='<button type="button" data-tab="approvals">准备报告申请 →</button>';
        else text+=" · 当前委托没有报告投递权限";
      }else if(state.tab==="approvals"&&state.intent?.kind==="approval"){
        const a=currentApproval(), review=a?.review_state;
        if(!review)return "";
        const href="#cp-"+encodeURIComponent(a.id);
        if(a.status==="pending"&&review.state==="review"){
          label="等待他人复核";text=`申请 ${short(a.id)} · 请在他人复核后刷新状态。审批通过前不会执行。`;
          button=jump(href,"查看本次申请");
        }else if(a.status==="approved"&&review.state==="execute"&&review.can_execute){
          label="审批已通过，等待你执行";text=`申请 ${short(a.id)} · ${targetText(a)}`;
          button=jump(href,"核对执行对象");
        }else if(confirmed(a)&&review.can_query&&
          (result.refreshed||receiptFor(a)===result)){
          label="已确认本地回执";text=`申请 ${short(a.id)} · ${receiptImpact(a)}`;
          button=jump(href,"定位原回执");
        }else return "";
      }else if(result.reauthorization_required){
        label="权限已收窄";text="旧令牌和旧证据对象已失效。重新读取后再提交报告。";
      }else return "";
      return `<div class="cp-next-step" tabindex="-1" aria-live="polite"><div><strong>${label}</strong><p>${safe(text)}</p></div>${button}</div>`;
    }
    function mount(){
      for(const [id,fn] of [["cp-grant",bindGrant],["cp-read",bindRead],["cp-derive",bindEvidence],["cp-narrow",bindNarrow],["cp-action",bindAction]]){
        const item=root.querySelector("form#"+id);if(item)fn(item,state.data);
      }
    }
    return {grantForm,grantArgs,readForm,deriveForm,actionForm,followApproval,currentApproval,narrowForm,narrowArgs:f=>({resource_fields:matrix(f,true)}),mount,proof,nextStep};
  };
})();
