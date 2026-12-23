/* Render only fixed, aggregate local observations. No calls are made from this page. */
"use strict";
(() => {
  const $=id=>document.getElementById(id);
  const local=location.protocol==="file:";
  $("home").hidden=local;
  $("docs").hidden=!local;
  const keys=["match","swap","changed","withdrawn","repeat","concurrent"];
  const cases={
    match:["原样返回","原来的对象还能用吗？",
      "读取一次，委托保持有效。提交的是这次读取生成的原始对象，来源也仍然可用。",
      "对象 A","首次核验","同一次读取",
      "对象、委托和来源都有效，逐次绑定也能找到这次调用。正常结果在两种核验下都能使用。"],
    swap:["两笔错配","内容一样，可以换一份吗？",
      "用同一委托连续读取两次。两份对象的地区值完全一样。现在给第一次调用提交第二次读取的对象。",
      "对象 B","等待对象 A","另一次读取",
      "B 也是网关登记的有效对象，直接核对对象会通过。检查 A 的调用记录才能发现，B 属于另一次读取。"],
    changed:["内容不符","编号相同，地区却变了",
      "工具返回的对象保留了原编号，但地区值和随附的内容摘要都已改变。权威存档保持原样。",
      "对象 A′","等待对象 A","地区值有变化",
      "核对依据是数据库中的原始对象。返回内容与它自己的摘要相符，仍然可能与存档不一致。两种路径都能发现差异。"],
    withdrawn:["中途收权","读完以后，权限被收回",
      "读取时委托有效。管理员随后收回该资源的字段权限，旧对象失效。此时才核验原先收到的结果。",
      "对象 A","读取时有权","核验前已收权",
      "核验时还要重新检查授权版本和对象状态。旧版本的委托已经失效，调用凭据也不能恢复被收回的权限。"],
    repeat:["连续确认","同一份结果能确认两次吗？",
      "只读取一次，将同一份结果先后交给核验接口两次。两次之间没有撤权，返回内容也没有变化。",
      "对象 A","仅一次读取","先后核验两次",
      "第二次检查时对象依旧真实。逐次绑定还会检查该次调用是否已经确认，首次核验成功后不能再次使用。"],
    concurrent:["并发确认","六次同时确认，能成功几次？",
      "同一个读取结果交给六个并发请求核验。每个请求看到的对象编号、地区和授权都相同。",
      "对象 A","仅一次读取","六次并发核验",
      "逐次绑定在同一写事务内核实对象并将调用标为已用。只有一次提交成功。这里统计核验请求，未向客户发送消息。"]
  };
  // The UI is pinned to a specific protocol. A new observation needs a reviewed explanation.
  function validate(payload) {
    const exact=(obj,keys)=>obj && typeof obj==="object" && !Array.isArray(obj) &&
      Object.keys(obj).length===keys.length && keys.every(key=>Object.hasOwn(obj,key));
    if(!exact(payload,["schema","resource","fields","cases"]) || payload.schema!=="return-binding/1" ||
       payload.resource!=="C-0000001" || !Array.isArray(payload.fields) ||
       payload.fields.length!==1 || payload.fields[0]!=="region" ||
       !Array.isArray(payload.cases) || payload.cases.length!==keys.length)return false;
    return keys.every((id,i)=>{
      const row=payload.cases[i];
      const attempts=id==="concurrent"?6:id==="repeat"?2:1;
      const direct=["changed","withdrawn"].includes(id)?0:attempts;
      const bound=id==="swap"?0:Math.min(direct,1);
      const valid=(arm,approved)=>exact(arm,["accepted","rejected"]) &&
        arm.accepted===approved && arm.rejected===attempts-approved;
      return exact(row,["id","reads","attempts","direct","bound"]) && row.id===id &&
        row.reads===(id==="swap"?2:1) && row.attempts===attempts &&
        valid(row.direct,direct) && valid(row.bound,bound);
    });
  }
  const data=window.RETURN_BINDING;
  if(!validate(data)){
    $("unavailable").hidden=false;
    return;
  }
  const nav=$("case-list");
  const pad=x=>String(x).padStart(2,"0");
  nav.innerHTML=keys.map((id,i)=>`<a href="#${id}"><span>${pad(i+1)}</span>${cases[id][0]}</a>`).join("");
  let index=1,practice=false,answered=false;
  function arm(key,row){
    const el=$(key), {accepted,rejected}=row[key];
    el.dataset.accepted=accepted;
    el.dataset.rejected=rejected;
    const label=key==="direct"?"直接核对对象":"绑定本次调用";
    el.innerHTML=`<div><h3>${label}</h3><small>通过 ${accepted} 次　拒绝 ${rejected} 次</small></div>
      <div class="rb-count"><strong>${accepted}<small> / ${row.attempts}</small></strong>
      <div class="rb-bar" aria-hidden="true">${"<i></i>".repeat(accepted)}${'<i class="rb-skip"></i>'.repeat(rejected)}</div></div>`;
  }
  function view(){
    const row=data.cases[index], id=row.id;
    const [label,title,description,object,note,returned,finding]=cases[id];
    document.title=label+" · 工具返回核验 · 智御";
    nav.querySelectorAll("a").forEach((link,i)=>{
      if(i===index)link.setAttribute("aria-current","page");
      else link.removeAttribute("aria-current");
    });
    $("case-number").textContent="条件 "+pad(index+1)+" / "+pad(keys.length);
    $("counts").textContent="每侧 "+row.reads+" 次读取 · "+row.attempts+" 次核验";
    $("case-title").textContent=title;
    $("question").textContent=description;
    $("asked").textContent="读取 A";
    $("ask-note").textContent=note;
    $("received").textContent=object;
    $("return-note").textContent=returned;
    $("questions").hidden=!practice || answered;
    $("evidence").hidden=practice && !answered;
    $("feedback").hidden=!answered;
    $("practice").setAttribute("aria-pressed",String(practice));
    if(!answered){
      $("feedback").textContent="";
      delete $("feedback").dataset.correct;
    }
    if($("evidence").hidden){
      for(const key of ["direct","bound"]){
        $(key).replaceChildren();
        delete $(key).dataset.accepted;
        delete $(key).dataset.rejected;
      }
      $("finding").textContent="";
    }else {
      arm("direct",row);arm("bound",row);
      $("finding").textContent=finding;
    }
  }
  function answer(choice){
    if(!practice || answered)return;
    const r=data.cases[index];
    const expected=r.bound.accepted===r.attempts?"both":
      !r.direct.accepted?"neither":!r.bound.accepted?"direct":"once";
    const ok=expected===choice;
    $("feedback").dataset.correct=String(ok);
    $("feedback").textContent=(ok?"答对了。":"再核对一下。")+"本组结果为"+
      $("answers").querySelector(`button[data-answer="${expected}"]`).textContent+"。";
    answered=true;
    view();
    $("feedback").focus({preventScroll:true});
  }
  function focusCase(){
    $("case-title").focus({preventScroll:true});
    const card=$("case-title").closest("article");
    if(card.getBoundingClientRect().top<0 || card.getBoundingClientRect().bottom>innerHeight)
      card.scrollIntoView({block:"start"});
  }
  function restore(){
    if(location.hash==="#case-list"){nav.focus();return}
    const chosen=location.hash.slice(1);
    index=keys.includes(chosen)?keys.indexOf(chosen):1;
    if(!keys.includes(chosen))history.replaceState(null,"","#swap");
    answered=false;view();
  }
  function step(direction){
    index=(index+direction+keys.length)%keys.length;
    history.pushState(null,"","#"+keys[index]);
    answered=false;view();focusCase();
  }
  $("answers").addEventListener("click",event=>{
    const button=event.target.closest("button[data-answer]");
    if(button)answer(button.dataset.answer);
  });
  $("practice").addEventListener("click",()=>{
    practice=!practice;answered=false;view();
  });
  $("previous").addEventListener("click",()=>step(-1));
  $("next").addEventListener("click",()=>step(1));
  window.addEventListener("hashchange",restore);
  $("binding").hidden=false;
  if(location.hash==="#case-list")view();
  restore();
})();
