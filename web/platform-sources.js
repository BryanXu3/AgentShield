/* Collector secrets are scoped to this desk. Only confirmed operations reach the service. */
"use strict";
(() => {
  const formats = {
    identity:"身份登录", database:"数据库", application:"应用", zeek:"Zeek", suricata:"Suricata", syslog:"Syslog"
  };
  const glyph = path => `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor"
    stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
  const database = glyph("M4 6c0-4 16-4 16 0v12c0 4-16 4-16 0z M4 6c0 4 16 4 16 0 M4 12c0 4 16 4 16 0");
  const clock = glyph("M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2");
  const warning = glyph("M12 8v5m0 3v.3M4 20a1.5 1.5 0 0 1-1.3-2.2L10.6 4a1.6 1.6 0 0 1 2.8 0l7.9 13.8A1.5 1.5 0 0 1 20 20Z");
  const arrow = glyph("M5 12h14m-5-5 5 5-5 5");
  const stamp = s => {
    const date=new Date(s*1000);
    return Number.isFinite(s) && s>0 && Number.isFinite(date.getTime()) ?
      date.toLocaleString("zh-CN",{hour12:false}) : "暂无水位";
  };
  const validId = id => id && id===id.trim() && [...id].length<=80 && !/[/\\\p{Cc}\p{Cs}]/u.test(id)
    && id!=="." && id!==".." && !/collector-[\w-]{20}/.test(id);
  const iso = value => /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})$/.test(value)
    ? Date.parse(value) : NaN;
  const captions = {accepted:"新收",duplicate:"重复",quarantined:"隔离",late:"新收中迟到",incidents:"新增风险事件"};

  function sample(kind, subject) {
    const timestamp=new Date(Date.now()-60000).toISOString();
    const item={event_id:"sample-"+Date.now(), timestamp, message:"合成日志"};
    if(kind==="zeek")return {...item, "id.orig_h":"192.0.2.5", "id.resp_h":"192.0.2.7", orig_bytes:300};
    if(kind==="suricata")return {...item, event_type:"flow", src_ip:"192.0.2.5", flow:{bytes_toserver:300}};
    const category=kind==="identity"?"login":kind==="database"?"read":"tool_call";
    return {...item,category,actor_id:subject,...(category==="read"?{rows:5,resource:"customer"}:{})};
  }
  function parseBatch(text) {
    let events, bytes;
    try {
      events=JSON.parse(text,(_key,value)=>{
        if(typeof value==="number" && (!Number.isFinite(value) ||
          (Number.isInteger(value) && !Number.isSafeInteger(value))))throw new RangeError();
        return value;
      });
      bytes=new TextEncoder().encode(JSON.stringify({events})).length;
    } catch(error) {
      return {error:error instanceof RangeError ? "请检查 JSON 层级和数值范围。长整数 ID 请改用字符串。" :
        "JSON 格式错误，请检查引号、逗号和方括号。"};
    }
    if(!Array.isArray(events) || !events.length || events.length>500)return {error:"请填写含 1 至 500 条事件的 JSON 数组。"};
    if(bytes>2000000)return {error:"请求超过 2 MB，请拆成较小的批次。"};
    return {events,bytes};
  }
  function counts(reply, size) {
    if(!Object.keys(captions).every(k=>Number.isSafeInteger(reply?.[k]) && reply[k]>=0) ||
      reply.accepted+reply.duplicate+reply.quarantined!==size || reply.late>reply.accepted)return null;
    return Object.fromEntries(Object.keys(captions).map(k=>[k,reply[k]]));
  }
  function failure(error, action) {
    const code=error.status;
    if(action==="cp-ingest"){
      if(code===401 || code===403)return "采集器鉴权失败，请核对日志源、启用状态与专属凭据。";
      if(code===413)return "请求过大，请拆分日志批次后再试。";
      if(code===429)return "接收容量不足。请保留源日志与断点，确认恢复后再试。";
      if(code===400)return "服务未接受这个批次，请核对事件格式与时间。";
    }
    if(code===403)return "当前身份无权执行此操作，请刷新状态并核对管理员资格。";
    if(code===400 && action==="cp-source")return error.message.startsWith("Collector exists") ?
      "该名称已注册。请使用原采集器凭据导入，或选择新名称。" : "请检查采集器名称和日志格式。";
    if(code===400 && action==="cp-binding")return error.message==="Unknown subject" ?
      "未找到这个主体。请填写已登记的主体 ID。" : "请核对 IP 地址及映射时段。";
    return "未能确认操作结果，请先刷新状态核对，避免重复提交。";
  }

  window.createSourceDesk = function({root,safe,state,hasRole,api,perform}) {
    let credential=null, selected="", receipt=null, binding=null, owner="", generation=0;
    const canRead=()=>["admin","analyst","approver"].some(hasRole);
    const session=d=>JSON.stringify([d.identity.tenant,d.identity.subject,d.identity.roles.includes("admin")]);
    const current=ticket=>ticket===generation && state.tab==="sources" && state.data && owner===session(state.data);
    function hideSecret() {
      const field=root.querySelector("[data-source-secret]");
      if(!field)return;
      field.value="";field.hidden=true;
      const button=root.querySelector("[data-source-reveal]");
      button.textContent="显示凭据";button.setAttribute("aria-expanded","false");
    }
    function clear() {
      ++generation;
      hideSecret();
      root.querySelectorAll(".cp-sources input,.cp-sources textarea").forEach(field=>field.value="");
      root.querySelectorAll(".cp-sources form").forEach(form=>form.dispatchEvent(new Event("input")));
      credential=receipt=binding=null;
      selected=owner="";
    }
    window.addEventListener("pagehide",clear);
    window.addEventListener("pageshow",event=>{
      if(event.persisted && state.tab==="sources" && state.data && !state.busy)perform(async()=>null);
    });
    document.addEventListener("visibilitychange",()=>{if(document.hidden)hideSecret()});

    function band(sources,letters) {
      const active=sources.filter(s=>s.active).length, received=sources.filter(s=>s.watermark>0).length;
      const metric=(target,icon,title,value)=>`<button type="button" data-source-jump="${target}">
        <i>${icon}</i><span>${title}<strong>${value}</strong></span>${arrow}</button>`;
      return `<section class="cp-source-band" aria-label="采集状态">
        <div>${metric("cp-source-list",database,"启用的日志源",active+" / "+sources.length)}
          ${metric("cp-source-list",clock,"已有事件水位",received+" 个源")}
          ${metric("cp-source-letters",warning,"错误隔离",canRead()?letters.length+" 条":"无查看权限")}</div>
        <p>每类取最近 100 条记录，再按当前身份筛选。水位显示该源已接收的最新事件时间。</p>
      </section>`;
    }
    function registration() {
      return `<section class="cp-card">
        <h2>注册日志源</h2>
        ${credential?`<section class="cp-source-key">
          <h3 tabindex="-1">已签发凭据 · ${safe(credential.id)}</h3>
          <p>仅在本页暂存，导入同一日志源时可直接使用。离开、刷新或注册其他源会清除凭据，请妥善保存。</p>
          <div class="cp-source-actions">
            <button type="button" aria-expanded="false" aria-controls="cp-source-secret" data-source-reveal>显示凭据</button>
            <button type="button" data-source-copy>复制凭据</button>
            <button type="button" data-source-discard>清除凭据</button>
          </div>
          <input id="cp-source-secret" data-source-secret type="text" aria-label="新签发的采集器凭据" readonly autocomplete="off" spellcheck="false" hidden>
          <p aria-live="polite" data-source-copy-note></p>
        </section>`:""}
        <form id="cp-source" autocomplete="off" method="post">
          <label>采集器名称<input name="id" required placeholder="例如 audit-db" spellcheck="false"></label>
          <label>日志格式<select name="kind" required><option value="">选择源日志格式</option>
            ${Object.entries(formats).map(([kind,label])=>`<option value="${kind}">${label} · ${kind}</option>`).join("")}
          </select></label>
          <p>每个采集器使用独立凭据。名称最长 80 个字符，不能与现有日志源重名。</p>
          <button type="submit">核对注册信息</button><div data-source-stage hidden></div>
        </form>
      </section>`;
    }
    function result() {
      if(!receipt)return "";
      const {id,stats}=receipt;
      return `<section class="cp-source-result" aria-label="最近一次导入">
        <h3 tabindex="-1">本批回执 · ${safe(id)}</h3>
        <dl>${Object.entries(captions).map(([k,label])=>`<div><dt>${label}</dt><dd>${stats[k]}</dd></div>`).join("")}</dl>
        ${stats.quarantined?`<p>隔离的事件未入库。请核对格式和 ID 冲突，修正后使用新的事件 ID 单独重发。</p>
          ${canRead()?'<button type="button" data-source-jump="cp-source-letters">查看隔离索引</button>':""}`:""}
        ${stats.incidents && canRead()?'<button type="button" data-tab="incidents">查看风险事件</button>':""}
      </section>`;
    }
    function ingestion(sources) {
      return `<section class="cp-card">
        <h2>导入日志批次</h2>
        ${hasRole("admin")?"":"<p>使用对应采集器的专属凭据导入，登录口令无法用于采集。注册日志源或登记网络身份映射需要管理员权限。</p>"}
        ${result()}
        <form id="cp-ingest" autocomplete="off" method="post">
          <div class="cp-source-fields">
            <label>已注册采集器<input name="source" list="cp-source-options" required spellcheck="false" placeholder="选择或输入名称"></label>
            <datalist id="cp-source-options">${sources.filter(s=>s.active).map(s=>`<option value="${safe(s.id)}">${safe(s.kind)}</option>`).join("")}</datalist>
            <label>采集器凭据<input name="token" type="password" required autocomplete="off" placeholder="此日志源的专属凭据"></label>
          </div>
          <div class="cp-source-actions"><label for="cp-source-events">事件 JSON 数组</label>
            <button type="button" data-source-sample>填入合成样例</button>
          </div>
          <textarea name="events" id="cp-source-events" required rows="5" spellcheck="false" placeholder="每批 1 至 500 条，时间戳请用带时区的 ISO 8601 或 Unix 秒。"></textarea>
          <p aria-live="polite" data-source-hint></p>
          <div class="cp-source-actions">
            <button type="submit">检查批次</button><button type="button" data-source-reset>清空输入</button>
          </div><div data-source-stage hidden></div>
        </form>
      </section>`;
    }
    function continuous() {
      return `<section class="cp-card cp-source-otlp">
        <h2>持续采集与断点恢复</h2>
        <p>为选中的采集器配置 OpenTelemetry Collector。向下方 OTLP/HTTP 地址发送 Protobuf 或 JSON，支持 gzip。业务日志放在记录的 body 中。</p>
        <code data-source-endpoint></code>
        <p>将该源凭据放入 <code>X-Collector-Token</code> 请求头。请保护采集端磁盘，保留源日志备份。</p>
        <ol>${[
          ["文件断点","记录已读取的位置，重启后从断点继续。"],
          ["持久队列","保存待发送数据，接收端恢复后重试。"],
          ["接收回执","同一源、同一 ID 且内容相同会去重。部分成功时只修正隔离项。"]
        ].map(([label,tip],i)=>`<li><strong><small>0${i+1}</small>${label}</strong><p>${tip}</p></li>`).join("")}</ol>
      </section>`;
    }
    function mapping() {
      return `<details class="cp-card cp-source-map" ${binding?"open":""}><summary>网络身份映射 · 仅管理员</summary>
        <p>先确认 IP 与主体的对应关系，再导入网络日志。仅在事件时间落入此时段且唯一匹配时归属。已有事件不会自动更新。</p>
        ${binding?`<p class="cp-source-bound" tabindex="-1">映射已登记 · ${safe(stamp(binding.from))} 至 ${safe(stamp(binding.until))}（本地时间）</p>`:""}
        <form id="cp-binding" method="post" autocomplete="off">
          <div class="cp-source-fields">
            <label>源 IP<input name="ip" required spellcheck="false" placeholder="例如 192.0.2.5"></label>
            <label>已登记主体<input name="actor" required spellcheck="false" placeholder="输入主体 ID"></label>
            <label>起始时间（含）<input name="valid_from" required placeholder="YYYY-MM-DDTHH:mm:ssZ"></label>
            <label>结束时间（不含）<input name="valid_until" required placeholder="YYYY-MM-DDTHH:mm:ssZ"></label>
          </div>
          <p>请使用带时区的 ISO 8601 时间。时段最长 24 小时，结束时间不晚于当前时间。</p>
          <div class="cp-source-actions"><button type="submit">核对映射</button>
            <button type="button" data-source-hour>填入最近一小时（UTC）</button></div>
          <div data-source-stage hidden></div>
        </form>
      </details>`;
    }
    function index(sources,letters) {
      const reason=item=>/^(ValueError|TypeError|KeyError): event normalization or identity collision rejected$/.test(item.reason)
        ? "格式校验失败或事件 ID 冲突 · "+item.reason.split(":")[0] : "事件被拒绝，请核对源日志";
      return `<section id="cp-source-list" class="cp-card">
        <h2 tabindex="-1">采集状态 <small>本地时间</small></h2>
        <p>早于水位的新事件会标为迟到。水位只反映事件时间，不能用来推断文件读取进度或采集器是否在线。</p>
        ${sources.length?`<ul>${sources.map((s,i)=>`<li>
          <div><b>${safe(s.id)}</b><code>${safe(s.kind)}</code></div>
          <span class="cp-source-state" data-active="${s.active===true}">${s.active?"启用":"停用"}</span>
          <div><small>事件时间水位</small><span>${safe(stamp(s.watermark))}</span></div>
          ${s.active?`<button type="button" data-source-use="${i}">选择此源</button>`:""}
        </li>`).join("")}</ul>`:"<p>暂无日志源。注册后即可选择采集器并检查首批日志。</p>"}
      </section>
      <section id="cp-source-letters" class="cp-card">
        <h2 tabindex="-1">错误隔离</h2>
        ${!canRead()?"<p>当前身份无法查看隔离索引，请联系管理员、分析员或审批人核对。</p>":
          !letters.length?"<p>当前快照中没有隔离记录。</p>":`<p>按采集器和原事件哈希核对源日志。同一错误重复上报可能只保留一条索引。修正后用新的事件 ID 重发。</p>
          <ul>${letters.map(item=>`<li><div><b>${safe(item.source)}</b><span>${reason(item)}</span></div>
            <div><small>原事件哈希</small><code>${/^[a-f0-9]{64}$/.test(item.raw_hash)?item.raw_hash:"暂无可核对的哈希"}</code></div></li>`).join("")}</ul>`}
      </section>`;
    }
    function view(d) {
      if(owner && owner!==session(d))clear();
      owner=session(d);
      hideSecret();
      return `<div class="cp-sources">${band(d.sources,d.dead_letters)}
        ${hasRole("admin")?
          `<div class="cp-source-work">${registration()}${ingestion(d.sources)}</div>${continuous()}${mapping()}`:
          `<div class="cp-source-work cp-source-shared">${ingestion(d.sources)}${continuous()}</div>`}
        ${index(d.sources,d.dead_letters)}
      </div>`;
    }
    function check(action, p) {
      const tenant=state.data.identity.tenant;
      if(action==="cp-source"){
        if(!validId(p.id) || !Object.hasOwn(formats,p.kind))return {error:"请填写可用于地址的名称和格式。名称不能含斜线、前后空格或凭据。"};
        return {summary:`为租户 ${tenant} 注册 ${p.id}（${p.kind}）。`+
          (credential?"注册成功会清除上一次签发的凭据，请先妥善保存。":"注册后请妥善保存新凭据。"),label:"确认注册"};
      }
      if(action==="cp-binding"){
        const from=iso(p.valid_from), until=iso(p.valid_until);
        if(!p.actor.trim() || !p.ip.trim())return {error:"请填写源 IP 与已登记的主体 ID。"};
        if(!(from>0 && until>from && until-from<=86400000 && until<=Date.now()))
          return {error:"请核对时区与起止时间。结束时间须晚于起始时间且不晚于现在，时段最长 24 小时。"};
        return {summary:`为租户 ${tenant} 登记 ${p.ip} → ${p.actor}。从 ${p.valid_from}（含）到 ${p.valid_until}（不含）。`,label:"确认登记映射"};
      }
      const source=state.data.sources.find(s=>s.id===p.source);
      if(!validId(p.source) || source?.active===false)return {error:"请选择启用的采集器，或输入已知名称。"};
      if(credential?.id!==p.source && !p.token.trim())return {error:"请填写该采集器的凭据。"};
      const batch=parseBatch(p.events);
      if(batch.error)return batch;
      return {summary:`将向租户 ${tenant} 的 ${p.source} 写入 ${batch.events.length} 条事件（${batch.bytes.toLocaleString("zh-CN")} 字节）。本地只检查批次格式和大小，提交后服务会校验每条日志、隔离错误项并关联风险。仅在演练环境提交样例。`,
        label:"确认导入",events:batch.events};
    }
    async function commit(action,p,events,ticket) {
      const ingest=action==="cp-ingest",register=action==="cp-source";
      const usingKey=ingest && credential?.id===p.source;
      const changed="身份或权限已变化，已清除临时凭据。请刷新状态后重新检查批次。";
      let done=false;
      await perform(async()=>{
        let response;
        try{
          if(ingest){
            // The ingestion endpoint checks the collector, not the browser session.
            const fresh=await api("/snapshot");
            if(!current(ticket) || owner!==session(fresh)){
              clear();
              throw new Error(changed);
            }
            const path="/ingest/"+encodeURIComponent(fresh.identity.tenant)+"/"+encodeURIComponent(p.source);
            response=await api(path,{events},"",{"X-Collector-Token":usingKey?credential.token:p.token.trim()});
          }else response=await api(register?"/sources":"/bindings",p);
        }catch(error){
          if(!current(ticket))throw new Error(state.token?changed:"当前登录已失效，请重新登录并刷新工作状态。");
          if((error.status===403 && (!ingest || usingKey)) || (usingKey && error.status===401))credential=null;
          throw new Error(failure(error,action));
        }
        if(!current(ticket))return null;
        const mismatch="未能核对服务回执，请先刷新状态确认结果，避免重复提交。";
        if(ingest){
          const stats=counts(response,events.length);
          if(!stats)throw new Error(mismatch);
          receipt={id:p.source,stats};
        }else if(register){
          if(response?.id!==p.id || response.kind!==p.kind || typeof response.token!=="string" || !response.token)throw new Error(mismatch);
          credential={id:p.id,token:response.token};
          selected=p.id;
          receipt=null;
        }else{
          const from=response?.valid_from,until=response?.valid_until;
          if(!Number.isFinite(from) || !Number.isFinite(until) || response.actor!==p.actor ||
            Math.abs(from*1000-iso(p.valid_from))>=1 || Math.abs(until*1000-iso(p.valid_until))>=1)throw new Error(mismatch);
          binding={from,until};
        }
        done=true;
        return null;
      });
      if(!current(ticket))return;
      if(!done){
        // Restore only editable fields in the current document. A supplied key is never replayed.
        const form=root.querySelector("#"+action);
        if(form){
          if(form.closest("details"))form.closest("details").open=true;
          for(const [name,value] of Object.entries(p))if(name!=="token")form.elements[name].value=value;
          form.elements.events?.dispatchEvent(new Event("input",{bubbles:true}));
        }
      }else if(!state.error)root.querySelector(ingest?".cp-source-result h3":register?".cp-source-key h3":".cp-source-bound")?.focus();
    }
    function mount() {
      const desk=root.querySelector(".cp-sources");
      if(!desk)return;
      const ticket=generation;
      if(state.busy){
        desk.querySelectorAll("input,select,textarea,button").forEach(field=>field.disabled=true);
        return;
      }
      const {sources,identity}=state.data;
      const form=desk.querySelector("#cp-ingest");
      const {source,token,events}=form.elements;
      const hint=form.querySelector("[data-source-hint]");
      const example=form.querySelector("[data-source-sample]");
      const active=()=>current(ticket) && desk.isConnected && !state.busy;
      const known=()=>sources.find(s=>s.id===source.value);
      const setHint=()=>{
        const item=known();
        example.disabled=!!events.value || !item?.active || !Object.hasOwn(formats,item.kind);
        hint.textContent=item && !item.active?"此日志源已停用，请选择其他源。":
          !item?"选择可见的日志源后可填入合成样例。已知的其他源可手动输入。":
          `当前格式 ${item.kind}。样例只填入草稿，确认导入会写入当前租户。`;
      };
      function select() {
        selected=source.value;
        token.value="";
        token.readOnly=credential?.id===selected;
        token.required=!token.readOnly;
        token.placeholder=token.readOnly?"使用本页新签发的凭据":"此日志源的专属凭据";
        const prefix=location.origin+"/api/platform/otlp/"+encodeURIComponent(identity.tenant)+"/";
        desk.querySelector("[data-source-endpoint]").textContent=prefix+(validId(selected)?encodeURIComponent(selected):"{采集器ID}")+"/v1/logs";
        setHint();
      }
      source.value=selected;
      select();
      source.addEventListener("input",select);
      events.addEventListener("input",setHint);
      const edit=(field,value)=>{
        field.value=value;
        field.dispatchEvent(new Event("input",{bubbles:true}));
      };
      for(const f of desk.querySelectorAll("form")){
        const action=f.getAttribute("id"), stage=f.querySelector("[data-source-stage]");
        const values=()=>Object.fromEntries(new FormData(f));
        let draft=null;
        function cancel(){
          draft=null;
          stage.hidden=true;stage.replaceChildren();
        }
        f.addEventListener("input",cancel);
        f.addEventListener("submit",event=>{
          event.preventDefault();event.stopPropagation();
          if(!active() || !f.reportValidity() || (f!==form && !hasRole("admin")))return;
          draft=values();
          const preview=check(action,draft);
          stage.hidden=false;
          stage.innerHTML=preview.error?`<p role="alert" tabindex="-1">${safe(preview.error)}</p>`:
            `<p tabindex="-1">${safe(preview.summary)}</p><div class="cp-source-actions">
              <button type="button" data-source-cancel>取消</button>
              <button type="button" data-source-confirm>${preview.label}</button></div>`;
          stage.querySelector("p").focus();
        });
        stage.addEventListener("click",event=>{
          if(!active())return;
          if(event.target.closest("[data-source-cancel]")){cancel();f.querySelector("[type=submit]").focus();return}
          if(!draft || !event.target.closest("[data-source-confirm]"))return;
          const p=values();
          if(!f.reportValidity() || Object.keys(draft).some(k=>draft[k]!==p[k]) || (f!==form && !hasRole("admin"))){cancel();return}
          const preview=check(action,p);
          cancel();
          if(preview.error){f.requestSubmit();return}
          if(f===form){selected=p.source;token.value="";events.value="";receipt=null}
          if(action==="cp-binding")binding=null;
          hideSecret();
          commit(action,p,preview.events,ticket);
        });
      }
      desk.addEventListener("click",async event=>{
        const button=event.target.closest("button");
        if(!button || !active())return;
        const action=button.dataset;
        if(action.sourceJump){desk.querySelector("#"+action.sourceJump+" h2")?.focus();return}
        if(action.sourceUse!==undefined){
          const item=sources[Number(action.sourceUse)];
          if(item?.active){edit(source,item.id);source.focus()}
        }
        if(action.sourceReset!==undefined){token.value="";edit(events,"");events.focus()}
        if(action.sourceSample!==undefined && !events.value && known()?.active){
          edit(events,JSON.stringify([sample(known().kind,identity.subject)],null,2));events.focus();
        }
        if(!hasRole("admin"))return;
        if(action.sourceHour!==undefined){
          const fields=desk.querySelector("#cp-binding").elements;
          const now=Date.now();
          edit(fields.valid_from,new Date(now-3600000).toISOString());
          edit(fields.valid_until,new Date(now).toISOString());
        }
        if(!credential)return;
        if(action.sourceDiscard!==undefined){
          hideSecret();
          credential=null;
          desk.querySelector(".cp-source-key").remove();
          edit(source,source.value);
          token.focus();
        }
        if(action.sourceReveal!==undefined){
          const field=desk.querySelector("[data-source-secret]");
          if(!field.hidden){hideSecret();return}
          field.value=credential.token;field.hidden=false;
          button.textContent="隐藏凭据";button.setAttribute("aria-expanded","true");
          field.select();
        }
        if(action.sourceCopy!==undefined){
          const note=desk.querySelector("[data-source-copy-note]");
          try{
            await navigator.clipboard.writeText(credential.token);
            if(active())note.textContent="已复制。请妥善管理剪贴板中的凭据。";
          }catch{
            if(active())note.textContent="浏览器不允许复制。可点击显示凭据后手动复制。";
          }
        }
      });
    }
    return {view,mount,clear};
  };
})();
