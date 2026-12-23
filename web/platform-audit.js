(() => {
  'use strict';
  const sources = {
    audit: {
      label:'读取审计', title:'操作审计', limit:'最近 200 条', hint:'操作者、操作、目标或 Trace ID',
      note:'按审计序号从新到旧排列，时间为本地审计时间。',
      empty:'暂无审计记录。登记日志源或签发授权后，可在这里查看操作记录。',
      icon:'<path d="M4 7v-4h4M3 7a10 10 0 1 1-1 7M12 6v6l4 2"/>'
    },
    spans: {
      label:'读取 Trace', title:'Trace 记录', limit:'最近 100 个 Span', hint:'操作、状态、Span 或 Trace ID',
      note:'显示 Span 的本地导出时间和操作耗时。Span 状态 ok 只表示调用正常结束，不能证明授权通过。',
      empty:'暂无 Span。签发授权或运行只读调查后再读取。部分操作只写入审计。',
      icon:'<path d="M3 12h4l3-8 4 16 3-8h4"/>'
    },
    investigations: {
      label:'读取调查记录', title:'我的调查记录', limit:'最多 200 条', hint:'调查 ID、事件、来源或摘要',
      note:'只列出本人当前可见的调查。记录未提供时间，按接口顺序展示。调查建议需要另行复核。',
      empty:'当前没有可见的调查记录。可在「风险与调查」运行只读调查，再回来核对引用。'
    }
  };
  const operations = {
    'identity.provision':'更新主体资格', 'identity.bind_ip':'登记网络身份映射',
    'collector.register':'注册日志源', 'collector.rotate':'更新采集器凭据',
    'telemetry.ingest':'导入日志', 'telemetry.retention':'清理过期日志',
    'policy.activate':'发布检测策略', 'incident.rebuild':'重新关联日志',
    'incident.investigate':'只读证据调查', 'grant.issue':'签发授权', 'grant.narrow':'收窄授权',
    'gateway.call':'调用工具网关', 'gateway.allow':'网关允许调用', 'gateway.deny':'网关拒绝调用',
    'gateway.return':'核对工具返回', 'resource.publish':'发布知识资源', 'resource.retire':'停用资源', 'data.derive':'生成派生对象',
    'model.egress':'发起模型请求', 'approval.request':'提交审批申请', 'approval.review':'复核申请',
    'response.execute':'执行处置'
  };
  const modes = {
    'deterministic-evidence-workflow':'确定性证据调查',
    'local-llm-readonly-agent':'本地模型只读调查',
    'local-llm-tool-budget-reached':'模型达到调用上限'
  };
  const labels = {
    trace_id:'Trace ID', investigation:'调查 ID', mode:'调查方式', tool:'工具', grant:'授权 ID',
    engine:'策略引擎', version:'策略版本', reason:'原因', allow:'策略允许', duration_ms:'耗时（ms）',
    approved:'审批通过', verified:'返回与原请求匹配', binding:'绑定摘要', action:'处置', invalidated:'失效对象',
    accepted:'接收', duplicate:'重复', quarantined:'隔离', late:'迟到', created:'新增事件'
  };
  const icon = body => `<svg class="cp-glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
  const search = icon('<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>');
  const arrow = icon('<path d="M4 12h16m-6-6 6 6-6 6"/>');
  const named = (map,key,fallback) => typeof key==='string' && Object.hasOwn(map,key) ? map[key] : fallback;
  const validTrace = id => typeof id==='string' && /^[0-9a-f]{32}$/.test(id) && !/^0+$/.test(id);
  const pageSize = 6;

  function detailOf({detail}) {
    try {
      const parsed=typeof detail==='string' ? JSON.parse(detail) : detail;
      if(parsed && typeof parsed==='object' && !Array.isArray(parsed))return parsed;
    } catch { /* A legacy value cannot establish a trace link. */ }
    return {};
  }
  function traceOf(kind,row) {
    if(kind==='audit')return detailOf(row).trace_id;
    const parts=typeof row.id==='string' ? row.id.split(':') : [];
    return parts.length===2 && /^[0-9a-f]{16}$/.test(parts[1]) && !/^0+$/.test(parts[1]) ? parts[0] : '';
  }
  function timestamp(seconds) {
    if(!Number.isFinite(seconds))return '未记录';
    const d=new Date(seconds*1000);
    if(!Number.isFinite(d.getTime()))return '未记录';
    const pad=n=>String(n).padStart(2,'0');
    const day=[d.getFullYear(),pad(d.getMonth()+1),pad(d.getDate())].join('-');
    const time=[d.getHours(),d.getMinutes(),d.getSeconds()].map(pad).join(':');
    return `<time datetime="${d.toISOString()}">${day} <b>${time}.${String(d.getMilliseconds()).padStart(3,'0')}</b></time>`;
  }
  function operation(kind,row) {
    if(kind==='investigations')return named(modes,row.mode,'调查记录');
    return named(operations,kind==='audit'?row.action:row.attributes?.operation||row.name,'其他操作');
  }

  window.createAuditReader = function({root,safe,state,hasRole}) {
    const available=()=>state.tab==='audit' && hasRole('analyst');
    const value=v=>v===undefined || v===null || v==='' ? '未记录'
      : typeof v==='boolean' ? (v?'是':'否') : safe(typeof v==='object' ? JSON.stringify(v) : v);
    const field=(key,v)=>`<div><dt>${safe(key)}</dt><dd><bdi>${value(v)}</bdi></dd></div>`;
    const facts=body=>`<dl class="cp-audit-facts">${body}</dl>`;
    const badge=(text,tone='')=>`<span class="cp-audit-tag ${tone}">${safe(text)}</span>`;
    const more=(label,body)=>`<details><summary>${label}</summary>${body}</details>`;
    const sourceButtons=()=>`<div class="cp-audit-sources" role="group" aria-label="选择并读取当前租户的记录">
      ${Object.entries(sources).map(([kind,source])=>`<button type="button" data-load="${kind}"
        aria-label="${source.label}" aria-describedby="cp-limit-${kind}" aria-pressed="${state.auditKind===kind}" ${state.busy?'disabled':''}>
        <span>${source.icon?icon(source.icon):search}</span>
        <span>${source.label}<small id="cp-limit-${kind}">${source.limit}</small></span>${arrow}
      </button>`).join('')}</div>`;
    const guide=`<section class="cp-audit-guide">
      <div><h2>核对一次请求</h2>
        <p>先读取审计，找到操作者和目标。选择「核对关联」，查看同一 Trace ID 下的操作和耗时。</p>
        <p>要核实案件来源，请读取调查记录并展开证据引用。</p></div>
      <div class="cp-audit-map">
        <span>同一租户 · 完整 Trace ID</span>
        <div><strong>审计</strong>操作者、操作与目标</div>
        <div><strong>Span</strong>调用状态与耗时</div>
      </div>
    </section>`;

    function evidence(row,details) {
      const policy=details.policy && typeof details.policy==='object' ? details.policy : {};
      const lines=[...Object.entries(details).filter(([key])=>key!=='policy'),...Object.entries(policy)]
        .map(([key,v])=>field(named(labels,key,key),v)).join('');
      const proof=row.action==='gateway.return' && details.verified===true
        ? '<p>该对象与原始工具请求匹配。本次核验已使用一次性凭证，不能重复使用。</p>' : '';
      return more('审计详情',proof+facts(field('审计序号',row.seq)+lines));
    }
    function investigation(row) {
      const refs=Array.isArray(row.citations)?row.citations:[];
      const citations=refs.map(ref=>facts(field('来源',ref?.source)+field('事件 ID',ref?.event_id)+
        field('来源版本摘要',ref?.source_version))).join('');
      const advice=row.next_step==='Verify identity and purpose; request reviewed grant revocation if confirmed'
        ? '先核实身份和用途。若风险属实，提交撤权申请并交由独立审批人复核。' : row.next_step;
      const effects=Array.isArray(row.effects) && !row.effects.length ? badge('未执行处置','mint') : '';
      return `<article class="cp-audit-entry cp-investigation"><div class="cp-audit-name">
          <h3>${operation('investigations',row)}</h3>${effects}
          ${row.narrative_verified===false?badge('模型摘要未经核实','amber'):''}</div>
        ${facts(field('调查人',row.actor)+field('风险事件 ID',row.incident_id)+field('调查 ID',row.id))}
        ${more(`证据引用（${refs.length}）与调查摘要`,`<div class="cp-audit-citations">${citations}</div>`+
          facts(field('摘要',row.summary)+field('调查方式',row.mode)+field('后续建议',advice)))}
      </article>`;
    }
    function entry(kind,row,paired) {
      if(kind==='investigations')return investigation(row);
      const audit=kind==='audit', attrs=row.attributes||{}, detail=audit?detailOf(row):{};
      const key=audit?row.action:attrs.operation||row.name;
      const trace=audit?detail.trace_id:traceOf(kind,row);
      let status='';
      if(!audit)status=badge(`状态 ${attrs.status||'未记录'}`,attrs.status==='error'?'amber':'');
      else if(key==='approval.review' && typeof detail.approved==='boolean')
        status=detail.approved?badge('已批准','mint'):badge('已拒绝','amber');
      else if(key==='gateway.return' && detail.verified===true)status=badge('已匹配原请求','mint');
      const duration=Number.isFinite(row.duration_ms) && row.duration_ms>=0
        ? (row.duration_ms>0 && row.duration_ms<0.001?'<0.001':Number(row.duration_ms.toFixed(3)))+' ms' : null;
      const data=audit ? field('操作者',row.actor)+field(key==='gateway.return'?'目标对象 ID':'目标',row.target)
        : field('Span ID',validTrace(trace)?row.id.split(':')[1]:row.id)+field('耗时',duration);
      const button=validTrace(trace) ? `<button type="button" data-trace-id="${trace}" aria-label="核对关联 · Trace ID ${trace}">
        核对关联 ${arrow}<code>${trace.slice(0,8)}…${trace.slice(-4)}</code></button>`
        : '<span class="cp-no-trace">无有效 Trace ID</span>';
      const extra=audit ? evidence(row,detail) : more('Span 详情',facts(
        field('完整标识',row.id)+field('Span 名称',row.name)+field('租户',attrs.tenant)+field('耗时（ms）',row.duration_ms)));
      return `<article class="cp-audit-entry">
        <div class="cp-audit-name"><h3>${operation(kind,row)}</h3>${status}<code>${value(key)}</code></div>
        <div class="cp-audit-record">
          ${facts(data+`<div><dt>${audit?'审计时间':'Span 导出时间'}</dt><dd>${timestamp(row.time)}</dd></div>`)}
          ${paired?'':button}
        </div>${extra}
      </article>`;
    }

    function panel(kind,rows,paired=false) {
      const source=sources[kind];
      const filter=rows.length>0 && (!paired || rows.length>pageSize);
      const empty=paired?'本次未查到关联的'+(kind==='audit'?'审计记录':' Span')+'。':source.empty;
      const truncated=paired && state.auditPair.truncated[kind];
      return `<section class="cp-card cp-audit-list" data-audit-list="${kind}">
        <div class="cp-audit-head">
          <h2 tabindex="-1">${source.title}<span>${rows.length} 条</span></h2>
          ${filter?`<div class="cp-audit-filter">${search}
            <input type="search" autocomplete="off" spellcheck="false" aria-label="搜索本次${source.title}" placeholder="${source.hint}">
            <button type="button" data-clear-filter hidden>清空</button>
          </div>`:''}
        </div>
        ${paired?'':`<p><span class="cp-audit-scope">${source.limit}。</span>${source.note}</p>`}
        ${truncated?'<p class="cp-audit-limited">本栏已截断，仅显示本次返回的 100 条记录。</p>':''}
        ${rows.length?`<div class="cp-audit-count" aria-live="polite" tabindex="-1"></div>
          <div class="cp-audit-rows"></div><div class="cp-audit-pager"></div>`
          :`<p class="cp-audit-empty">${empty}</p>`}
      </section>`;
    }
    function pairView(pair) {
      const {trace_id:id,audit,spans,truncated}=pair;
      if(!validTrace(id) || !['audit','spans'].every(kind=>Array.isArray(pair[kind]) &&
        typeof truncated?.[kind]==='boolean' && pair[kind].every(row=>row && traceOf(kind,row)===id)) ||
        spans.some(row=>row.attributes?.tenant!==state.data.identity.tenant)){
        return '<p class="cp-error" role="alert">关联记录与当前租户或 Trace ID 不匹配，请重新读取。</p>';
      }
      const missing=!audit.length || !spans.length;
      return `<section class="cp-trace-review">
        <div class="cp-audit-match"><h2 tabindex="-1">关联复核</h2>
          <span>当前租户 · ${safe(state.data.identity.tenant)}</span>
          <div>Trace ID <code>${id}</code></div>
          <p>按完整 ID 查询，每类最多 100 条。审计时间与 Span 导出时间均为本地时间。Span 状态 ok 只表示调用正常结束，不能证明授权通过。</p>
          ${missing?'<p class="cp-audit-missing">本次关联记录不全，无法据此推断缺失一侧的结果。</p>':''}
        </div>
        <div class="cp-audit-compare">${panel('audit',audit,true)}${panel('spans',spans,true)}</div>
      </section>`;
    }
    function view() {
      if(!available())return '';
      const kind=state.auditKind;
      let content='';
      if(!state.busy && !state.error) {
        if(state.auditPair)content=pairView(state.auditPair);
        else if(Array.isArray(state.output) && Object.hasOwn(sources,kind)){
          content=panel(kind,state.output)+`<details class="cp-card" id="cp-output">
            <summary>查看本次读取的全部原始记录（JSON）</summary>
            <pre class="cp-json" tabindex="0">${safe(JSON.stringify(state.output,null,2))}</pre></details>`;
        } else content=guide;
      }
      return `<div class="cp-audit-reader">${sourceButtons()}${content}</div>`;
    }
    function mountList(container) {
      const kind=container.dataset.auditList;
      const paired=Boolean(state.auditPair);
      const rows=paired?state.auditPair[kind]:state.output;
      if(!rows.length)return;
      if(!rows.every(row=>row && typeof row==='object' && !Array.isArray(row))){
        container.querySelector('.cp-audit-count').textContent='记录格式不完整，请重新读取或核对原始记录。';
        container.querySelector('.cp-audit-filter')?.remove();
        return;
      }
      const searchText=rows.map(row=>(operation(kind,row)+' '+JSON.stringify(row)).toLowerCase());
      const input=container.querySelector('input'), clear=container.querySelector('[data-clear-filter]');
      const count=container.querySelector('.cp-audit-count'), pager=container.querySelector('.cp-audit-pager');
      let page=0;
      function update() {
        const query=input?.value.trim().toLowerCase()||'';
        if(clear)clear.hidden=!input.value;
        const selected=query?rows.filter((_,i)=>searchText[i].includes(query)):rows;
        const pages=Math.max(1,Math.ceil(selected.length/pageSize));
        page=Math.min(pages-1,Math.max(0,page));
        const start=page*pageSize;
        const shown=selected.slice(start,start+pageSize);
        const range=pages>1?`第 ${start+1}–${start+shown.length} 条，`:'';
        count.textContent=!selected.length?'本次读取中没有匹配记录，请更换关键词或清空搜索。'
          : range+(query?`匹配 ${selected.length} 条`:range?`共 ${selected.length} 条`:'');
        container.querySelector('.cp-audit-rows').innerHTML=shown.map(row=>entry(kind,row,paired)).join('');
        pager.innerHTML=pages===1?'':`<button type="button" data-page="-1" ${page===0?'disabled':''}>上一页</button>
          <span>${page+1} / ${pages}</span>
          <button type="button" data-page="1" ${page===pages-1?'disabled':''}>下一页</button>`;
      }
      input?.addEventListener('input',()=>{page=0;update();});
      clear?.addEventListener('click',()=>{input.value='';page=0;update();input.focus();});
      pager.addEventListener('click',e=>{
        const button=e.target.closest('[data-page]');
        if(!button)return;
        page+=Number(button.dataset.page);update();
        count.focus({preventScroll:true});count.scrollIntoView({block:'start'});
      });
      update();
    }
    function mount() {
      if(!available())return;
      const reader=root.querySelector('.cp-audit-reader');
      if(!reader)return;
      reader.querySelectorAll('[data-audit-list]').forEach(mountList);
      const title=reader.querySelector('h2[tabindex]');
      if(title){
        title.focus({preventScroll:true});
        if(reader.getBoundingClientRect().top<0 || title.getBoundingClientRect().bottom>innerHeight)
          reader.scrollIntoView({block:'start'});
      }
    }
    return {view,mount};
  };
})();
