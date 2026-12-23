(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const data = window.TASK_POLICY;
  const names = {"kb-one":"知识库 A", "kb-two":"知识库 B", "kb-third":"知识库 C"};
  const columns = {title:"标题", body:"正文", "title,body":"标题和正文"};
  const recipients = {"local-agent":"当前 Agent", "local-model":"本机模型", "internal-case":"内部工单"};
  const template = {"kb-one":["title"],"kb-two":["body"],"kb-third":[]};
  const keys = ["active","model","reduced","opa","expected","union_opa","union_expected"];
  const signature = row => [row.resource, row.fields.join(","), row.recipient, row.active, row.model, row.reduced].join("/");
  const registry = new Map();
  const idOf = row => registry.get(signature(row));
  const rowAt = id => data.cases[id-1];
  const local = location.protocol === "file:";
  function assess(row) {
    const source = template[row.resource];
    const allowed = row.reduced ? ["title"] : ["title","body"];
    const global = row.fields.every(f => allowed.includes(f));
    const scoped = row.fields.every(f => source.includes(f));
    const resource = source.length > 0;
    const recipient = row.recipient === "local-agent" || (row.recipient === "local-model" && row.model);
    const union = row.active && resource && global && recipient;
    return {global, scoped, recipient, resource, union, valid:union && scoped};
  }

  function verify() {
    if (data?.schema !== "scope-policy/1" || !Array.isArray(data.cases) || data.cases.length !== 216 ||
        !/^[0-9a-f]{64}$/.test(data.policy_sha256)) return false;
    let permitted=0, extra=0;
    const rows=data.cases;
    for (let i=0; i<rows.length; i++) {
      const item=rows[i];
      if (!Object.hasOwn(names,item.resource) || !Object.hasOwn(recipients,item.recipient) ||
          !Array.isArray(item.fields) || !Object.hasOwn(columns,item.fields.join(",")) ||
          item.fields.some(v => v !== "title" && v !== "body") ||
          !keys.every(key=>typeof item[key] === "boolean") || registry.has(signature(item))) return false;
      // Reconstruct the published product order so shared case links remain unambiguous.
      const index=((Object.keys(names).indexOf(item.resource)*3+
        Object.keys(columns).indexOf(item.fields.join(",")))*8+
        Number(item.active)*4+Number(item.model)*2+Number(item.reduced))*3+
        Object.keys(recipients).indexOf(item.recipient);
      if(index!==i)return false;
      registry.set(signature(item),i+1);
      const reference=assess(item);
      if (item.expected !== reference.valid || item.opa !== reference.valid ||
          item.union_expected !== reference.union || item.union_opa !== reference.union) return false;
      if(item.opa)permitted++;
      if(!item.opa && item.union_opa)extra++;
    }
    if (permitted!==9 || extra!==15) return false;
    $("total").textContent=registry.size;
    $("scoped-total").textContent=permitted;
    $("extra-total").textContent="+"+extra;
    $("digest").textContent=data.policy_sha256;
    return true;
  }
  let ready=false;
  try {ready=verify()} catch {ready=false}
  if(!ready){$("error").hidden=false;return}
  $("lab").hidden=false;
  $("home").hidden=local;
  $("docs").hidden=!local;
  const form=$("form");
  const control=k=>form.elements.namedItem(k);
  const numbered=n=>String(n).padStart(3,"0");
  const presets=[
    [37,"字段串用","A 库能用 B 库的正文权限吗？"],
    [110,"换接收方","B 库正文能交给模型吗？"],
    [112,"收窄权限","只留标题后还能读 B 库吗？"],
    [157,"换来源","同名字段能从第三个库读吗？"]
  ];
  $("presets").innerHTML=presets.map(([id,label,info])=>
    `<button type="button" data-pick="${id}"><span>${label} ↗</span>${info}</button>`).join("");
  const matrix=$("matrix");
  for (const [id,name] of Object.entries(names)) {
    const line=document.createElement("tr");
    line.innerHTML=`<th scope="row">${name}</th>`;
    for(const field of ["title","body"]) {
      const td=document.createElement("td");
      const b=document.createElement("button");
      b.type="button";
      b.dataset.resource=id;
      b.dataset.field=field;
      td.append(b);
      line.append(td);
    }
    matrix.append(line);
  }
  let current=37, page=0;
  const size=8;
  const filters={
    extra:r=>!r.opa&&r.union_opa,allowed:r=>r.opa,blocked:r=>!r.union_opa,all:()=>true
  };
  const target=(id)=>"#case/"+id;
  function records() {
    const rows=data.cases.filter(filters[$("subset").value]);
    page=Math.max(0,Math.min(page,Math.ceil(rows.length/size)-1));
    const from=page*size, to=Math.min(rows.length,from+size);
    $("page-label").textContent=`${from+1}–${to} / ${rows.length}`;
    $("prev").disabled=page===0;
    $("next").disabled=to===rows.length;
    $("records").innerHTML=rows.slice(from,to).map(row=>{
      const id=idOf(row);
      return `<button type="button" data-pick="${id}" aria-pressed="${id===current}">
        <span class="number">${numbered(id)}</span>
        <span>${names[row.resource]} · ${columns[row.fields.join(",")]} → ${recipients[row.recipient]}</span>
        <small>${row.active?"有效":"失效"} · ${row.model?"可交模型":"不交模型"} · ${row.reduced?"只留标题":"未收窄"}</small>
        <span class="sides">逐来源${row.opa?"放行":"拒绝"} · 合并${row.union_opa?"放行":"拒绝"}</span>
      </button>`;
    }).join("");
  }
  function explain(r,c) {
    if(!r.active)return "当前委托已经失效。即使来源、字段和接收方都匹配，也不能继续读取。";
    if(!c.resource)return "C 库不在这份委托中。另两个知识库给过同名字段，仍然不能替它授权。";
    if(!c.global)return "全局字段已经收窄到标题，正文权限不再有效。B 库原先只给正文，此时没有可读字段。";
    if(!c.recipient)return r.recipient==="internal-case"
      ?"读取权限没有包含工单接收方。向工单写入内容还需要单独申请和审批。"
      :"允许当前 Agent 读取，不代表模型可以接收。打开“允许本机模型接收”，再核对字段条件。";
    if(!c.scoped)return r.resource==="kb-one"
      ?"正文只在 B 库获批。合并字段会把 B 库的正文权限带到 A 库，多放行这次读取。"
      :"标题只在 A 库获批。合并字段会把 A 库的标题权限带到 B 库，多放行这次读取。";
    return `${names[r.resource]}明确授予了${columns[r.fields.join(",")]}，且${recipients[r.recipient]}在委托范围内。只放行本次读取，后续使用仍需核对用途和接收方。`;
  }
  function verdict(id,outcome){
    const el=$(id);
    el.textContent=outcome?"放行":"拒绝";
    el.className=outcome?"pass":"deny";
  }
  function show(id) {
    const r=rowAt(id), cond=assess(r);
    current=id;
    for(const key of ["active","model","reduced"])control(key).checked=r[key];
    for(const key of ["resource","recipient"])control(key).value=r[key];
    control("fields").value=r.fields.join(",");
    document.title="第 "+id+" 组 · Agent 字段授权 · 智御";
    $("row-number").textContent="请求 "+numbered(id)+" / "+registry.size;
    $("request-title").textContent=`${names[r.resource]} · ${columns[r.fields.join(",")]} → ${recipients[r.recipient]}`;
    verdict("per-resource",r.opa);
    verdict("combined",r.union_opa);
    verdict("compact-scoped",r.opa);
    verdict("compact-union",r.union_opa);
    $("rule-detail").textContent="按当前来源核对字段";
    $("union-detail").textContent=r.union_opa!==r.opa?"多放行本次请求":"两种判定相同";
    $("reason").textContent=explain(r,cond);
    for(const button of matrix.querySelectorAll("button")){
      const {resource,field}=button.dataset;
      const present=template[resource].includes(field);
      const reduced=present&&r.reduced&&field==="body";
      const allowed=present&&!reduced;
      const chosen=r.resource===resource && r.fields.includes(field);
      button.textContent=allowed?"已授予":reduced?"已收窄":resource==="kb-third"?"不在范围":"未授予";
      button.className=allowed?"yes":"no";
      button.setAttribute("aria-pressed",String(chosen));
      button.setAttribute("aria-label",names[resource]+" "+columns[field]+" "+button.textContent);
    }
    const gates=[
      ["委托有效",r.active],["来源",cond.resource],["来源内字段",cond.scoped&&cond.global],["接收方",cond.recipient]
    ];
    $("checks").innerHTML=gates.map(([name,ok])=>
      `<li class="${ok?"met":"missed"}"><span aria-hidden="true">${ok?"✓":"×"}</span>${name}<i>${ok?"通过":"不通过"}</i></li>`).join("");
    for(const b of $("presets").querySelectorAll("button"))b.setAttribute("aria-pressed",String(Number(b.dataset.pick)===id));
    records();
  }
  function choose(id,historyMode="replaceState") {
    if(!Number.isInteger(id)||id<1||id>data.cases.length)id=37;
    show(id);
    if(location.hash!==target(id))history[historyMode](null,"",target(id));
  }
  function restore(){
    if(location.hash==="#request"){$("request").focus();return}
    const match=location.hash.match(/^#case\/([1-9]\d{0,2})$/);
    choose(match?Number(match[1]):37);
  }
  function read(){
    const entry={resource:control("resource").value,fields:control("fields").value.split(","),
      recipient:control("recipient").value};
    for(const key of ["active","model","reduced"])entry[key]=control(key).checked;
    choose(idOf(entry));
  }
  form.addEventListener("change",read);
  form.addEventListener("submit",e=>e.preventDefault());
  $("reset").addEventListener("click",()=>choose(37));
  matrix.addEventListener("click",e=>{
    const b=e.target.closest("button");
    if(!b)return;
    control("resource").value=b.dataset.resource;
    control("fields").value=b.dataset.field;
    read();
  });
  $("prev").addEventListener("click",()=>{page--;records()});
  $("next").addEventListener("click",()=>{page++;records()});
  $("subset").addEventListener("change",()=>{page=0;records()});
  $("lab").addEventListener("click",e=>{
    const b=e.target.closest("[data-pick]");
    if(!b)return;
    choose(Number(b.dataset.pick),"pushState");
    $("request").focus({preventScroll:true});
    document.querySelector(".stage").scrollIntoView({block:"start"});
  });
  window.addEventListener("hashchange",restore);
  if(location.hash==="#request")show(37);
  restore();
})();
