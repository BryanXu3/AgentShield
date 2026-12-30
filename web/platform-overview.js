/* Render only the signed-in viewer's filtered snapshot. Navigation never executes an action. */
(() => {
  'use strict';
  // Three local illustrations. The labels and times come from the selected case.
  const illustrations=[
    `<g transform="rotate(-10 48 40)">
      <rect x="18" y="13" width="59" height="46" rx="8" fill="url(#cp-enamel)" stroke="#5378ba"/>
      <rect x="13" y="21" width="64" height="46" rx="8" fill="url(#cp-porcelain)" stroke="#9cb0cd"/>
      <path d="M16 30H74" stroke="#c1cee2"/><circle cx="21" cy="26" r="1.3" fill="#6a88c4"/>
      <circle cx="26" cy="26" r="1.3" fill="#adc3e1"/>
      <circle cx="31" cy="42" r="6" fill="url(#cp-enamel)"/>
      <path d="M20 57c0-12 22-12 22 0V58H20Z" fill="url(#cp-enamel)"/>
      <path d="M48 41h19m-19 6h13m-13 6h9" stroke="#95acd1" stroke-width="2.8" stroke-linecap="round"/>
     </g>
     <circle cx="73" cy="54" r="13" fill="url(#cp-blue-ink)" stroke="white" stroke-width="2"/>
     <path d="M67 54h11m-5-5 5 5-5 5" stroke="white" stroke-width="2.5" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`,
    [43,28,13].map((y,i)=>`<g transform="translate(19 ${y})">
      <path d="M0 5v15a29 9 0 0 0 58 0V5" fill="url(#cp-rim)" stroke="#97add0"/>
      <ellipse cx="29" cy="5" rx="29" ry="9" fill="url(#cp-porcelain)" stroke="#a2b7d7"/>
      <circle cx="12" cy="20" r="2.3" fill="#fff"/>
      <path d="M19 22l4 .5" stroke="#7496ca" stroke-width="2" stroke-linecap="round"/>
      ${i===2?'<ellipse cx="29" cy="5" rx="22" ry="5.3" fill="url(#cp-enamel)" opacity=".76"/>':''}
     </g>`).join(''),
    `<circle cx="44" cy="40" r="30" fill="url(#cp-orb)" stroke="#91aedb"/>
     <g transform="rotate(16 44 40)" stroke="#fcfdff" fill="none" stroke-width="1.8">
       <ellipse cx="44" cy="40" rx="15" ry="29.5"/>
       <path d="M14 40H74M19 24Q44 31 69 24M19 56Q44 49 69 56M44 11v58"/>
     </g>
     <path d="m41 52 46-24-15 42-11-15-8 9-3-9Z" fill="url(#cp-porcelain)" stroke="#6389c3" stroke-width="1.2" stroke-linejoin="round"/>
     <path d="m52 55 35-27-27 29-7 7Z" fill="#476ebc"/>
     <path d="M60 57 87 28 72 70Z" fill="#d1dffa" stroke="#7a97ca" stroke-linejoin="round"/>`
  ];
  const ceramicDefs=`<svg width="0" height="0" aria-hidden="true" focusable="false" class="cp-paints"><defs>
    <linearGradient id="cp-enamel" x1=".2" y1="0" x2=".85" y2="1"><stop stop-color="#9abeea"/><stop offset="1" stop-color="#4966aa"/></linearGradient>
    <linearGradient id="cp-blue-ink" x2=".8" y2="1"><stop stop-color="#7197dc"/><stop offset="1" stop-color="#33518f"/></linearGradient>
    <linearGradient id="cp-porcelain" x1=".15" y1=".05" x2=".8" y2="1"><stop stop-color="#fff"/><stop offset="1" stop-color="#e0e9f9"/></linearGradient>
    <linearGradient id="cp-rim"><stop stop-color="#a5bdea"/><stop offset=".3" stop-color="#f5f9ff"/><stop offset=".68" stop-color="#aec6ea"/><stop offset="1" stop-color="#6d91cf"/></linearGradient>
    <radialGradient id="cp-orb" cx=".35" cy=".25" r=".8"><stop stop-color="#ddeeff"/><stop offset=".72" stop-color="#80a4e1"/><stop offset="1" stop-color="#5476ba"/></radialGradient>
   </defs></svg>`;

  const icons = {
    branches:'<circle cx="5" cy="6" r="2.5"/><circle cx="5" cy="18" r="2.5"/><circle cx="18" cy="12" r="3"/><path d="M8 6c4 0 3 6 7 6m-7 6c4 0 3-6 7-6"/>',
    sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>',
    moon:'<path d="M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z"/>',
    overview:'<rect x="3" y="3" width="7" height="7" rx="1.4"/><rect x="14" y="3" width="7" height="7" rx="1.4"/><rect x="3" y="14" width="7" height="7" rx="1.4"/><rect x="14" y="14" width="7" height="7" rx="1.4"/>',
    sources:'<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 4 16 4 16 0V5M4 12c0 4 16 4 16 0"/>',
    policies:'<path d="M12 2 4 5v6c0 5 3 8 8 11 5-3 8-6 8-11V5L12 2Zm-3 9.5 2.3 2.3 4.4-4.6"/>',
    incidents:'<circle cx="10.5" cy="10.5" r="7.5"/><path d="M16 16l5 5M4 11h3l1.6-3.1 3 6 1.6-3h4"/>',
    resources:'<path d="M5 7v12h6M6 5h6m5 3v5"/><rect x="2" y="2" width="6" height="6" rx="1.4"/><rect x="13" y="2" width="8" height="6" rx="1.4"/><rect x="11" y="14" width="10" height="8" rx="1.4"/>',
    approvals:'<rect x="4" y="4" width="16" height="17" rx="2"/><rect x="8" y="2" width="8" height="5" rx="1.4" fill="var(--cp-paper)"/><path d="m8.5 14 2.2 2.2 4.8-5"/>',
    audit:'<path d="M4 8a9 9 0 1 1-.6 6M3 3v6h6m3-2v5l3 2"/>',
    east:'<path d="M4 12h16m-6-6 6 6-6 6"/>',
    right:'<path d="m9 5 7 7-7 7"/>',
    login:'<circle cx="12" cy="7" r="4"/><path d="M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2"/>',
    network:'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 4 5 14 0 18-5-4-5-14 0-18Z"/>',
    stop:'<path d="M12 8v5m0 3v.3M4 20a1.5 1.5 0 0 1-1.3-2.2L10.6 4a1.6 1.6 0 0 1 2.8 0l7.9 13.8A1.5 1.5 0 0 1 20 20Z"/>',
    time:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    receipt:'<path d="M5 3h14v18l-3-2-4 2-4-2-3 2ZM9 8h6m-6 4h6"/>',
    panel:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    refresh:'<path d="M20 10a8 8 0 1 0-1 6M20 4v6h-6"/>',
    switch:'<path d="M3 8h17l-4-4m5 12H4l4 4"/>',
    close:'<path d="m6 6 12 12M18 6 6 18"/>',
    search:'<circle cx="10.5" cy="10.5" r="7"/><path d="m16 16 5 5"/>',
    ticket:'<path d="M3 5h18v5a2 2 0 0 0 0 4v5H3v-5a2 2 0 0 0 0-4Zm12 0v3m0 3v2m0 3v3"/>',
    fields:'<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M4 9h16M10 9v11m3-6 1.5 1.5 3-3"/>',
    binding:'<path d="m8 6 2-2a6 6 0 0 1 8 8l-2 2m0 4-2 2a6 6 0 0 1-8-8l2-2m1 5 6-6"/>',
    order:'<path d="M4 5h8m-8 7h5m-5 7h8m6-14v14l-3-3m3 3 3-3"/>',
    external:'<path d="M6 18 18 6M7 6h11v11"/>',
    send:'<path d="m3 11 18-8-8 18-2-8-8-2Zm8 2L21 3"/>'
  };
  const glyph = name => `<svg class="cp-glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name]}</svg>`;
  const hints = {
    sources:'登记日志源，导入事件，核对身份与采集状态。',
    policies:'设置检测阈值，按资源收窄授权，维护主体资格。',
    incidents:'沿来源与事件时间核查证据，先判断是否需要进一步处理。',
    resources:'为本次任务选择必要的字段、接收方与期限。',
    approvals:'核对证据和接收方，由申请人与审批人分别操作。',
    audit:'追踪一次请求的状态、来源和决策依据。'
  };
  const groups = [
    ['review','待我复核','approvals'],['execute','待我执行','send'],
    ['investigate','待调查','incidents'],['waiting','等他人复核','time'],
    ['blocked','需要复查','stop'],['receipt','原回执','receipt']
  ];
  const roleLabel = {admin:'管理员',analyst:'分析员',requester:'申请人',approver:'审批人'};
  const actionLabel = {export_report:'投递内部报告',revoke_grant:'撤销关联授权',delete_data:'撤销授权并清理对象'};
  const metrics = [
    ['sources','日志源','sources'],['incidents','待调查事件','incidents'],
    ['grants','可用授权','resources'],['pending','待审批','approvals']
  ];
  const rolesOf = d => d.identity.roles.filter(r=>Object.hasOwn(roleLabel,r)).map(r=>roleLabel[r]);
  const time = stamp => {
    const when = new Date(stamp*1000);
    return Number.isFinite(when.getTime())?when.toLocaleTimeString('zh-CN',{hour12:false}):'未记录';
  };

  window.createWorkspace = function({safe,state,tabs,hasRole,rules}) {
    const experiments = [
      ['policies','联合提交','/joint.html#host_late'],
      ['branches','同库提交','/continuity.html#silent'],
      ['approvals','值班摘要','/project.html#reassigned'],
      ['sources','直查收件箱','/witness.html#relabel'],
      ['receipt','业务回复核验','/verification.html#wrong-region'],
      ['ticket','T-104 工单实验','/t104.html#normal'],
      ['fields','字段授权实验','/policy-lab.html#case/37'],
      ['binding','工具返回核验','/return-binding.html#swap'],
      ['order','迟到日志复核','/arrival.html#ABEDC-14']
    ];
    const brand = `<a class="cp-brand" href="#platform" aria-label="智御 AgentShield"><img src="/assets/zhiyu-mark.svg" width="34" height="34" alt="">
      <span>智御 <small>AgentShield</small></span></a>`;
    const label = (key,name) => `${glyph(key)}<span>${name}</span>`;
    const labLink = ([key,name,href]) => `<a class="cp-matrix" href="${href}" target="_blank" rel="noopener"
      title="${name}（新标签页）" aria-label="${name}">${label(key,name)}${glyph('external')}</a>`;
    function navigation(){
      const who=state.data.identity;
      const buttons=Object.entries(tabs).map(([key,name])=>
        `<button type="button" data-tab="${key}" title="${name}" aria-label="${name}"
          aria-current="${state.tab===key?'page':'false'}">${label(key,name)}</button>`).join('');
      return `<aside id="cp-sidebar" class="cp-side" aria-label="安全工作台">
        <div class="cp-brand-row">${brand}<button type="button" data-close-side aria-label="关闭导航">${glyph('close')}</button></div>
        <button type="button" class="cp-find" aria-label="快速查找" title="快速查找" data-find>${label('search','快速查找')}<kbd>${navigator.platform.includes('Mac')?'⌘ K':'Ctrl K'}</kbd></button>
        <span class="cp-rail-title">安全工作台</span>
        <nav class="cp-tabs" aria-label="控制台导航">${buttons}</nav>
        <span class="cp-rail-title">实验与复核</span>
        <nav class="cp-evidence" aria-label="实验与复核">${experiments.map(labLink).join('')}</nav>
        <div class="cp-who" title="${safe(who.display_name||who.subject)} · ${safe(who.tenant)}"><i>${glyph('login')}</i><div><b>${safe(who.display_name||who.subject)}</b>
          <span>${rolesOf(state.data).join(' · ') || '权限待核实'}</span></div></div>
      </aside>`;
    }
    function heading(account){
      const title = state.tab==='overview' ? '工作总览' : tabs[state.tab];
      return `<header class="cp-toolbar cp-heading">
        <button type="button" data-side aria-controls="cp-sidebar" aria-label="切换侧栏" title="切换侧栏">${glyph('panel')}</button>
        <h1 tabindex="-1">${title}</h1>
        ${state.tab==='overview'?stamp():''}
        <button type="button" data-tone title="切换明暗主题" aria-label="浅色模式" aria-pressed="${document.body.classList.contains('cp-light')}">${glyph('sun')}${glyph('moon')}</button>
        ${account}
      </header>`;
    }
    function stamp(){
      const current = state.data.worklist;
      const snapshot = current?.schema==='console-work/1' ? `<span>${glyph('time')} 快照 ${time(current.as_of)}</span>` : '';
      return `<div class="cp-stamp">${snapshot}<span>${glyph('policies')} ${state.data.policy_engine==='opa'?'OPA 策略':'Python 参考策略'}</span></div>`;
    }
    function context(){
      if(state.tab==='overview')return '';
      return `<div class="cp-context"><p>${hints[state.tab]}</p>${stamp()}</div>`;
    }

    // The launcher uses only local navigation targets. No task or form actions.
    function launcher(){
      return `<dialog class="cp-launcher" aria-label="快速查找">
        <div>${glyph('search')}<input type="search" aria-label="查找页面" placeholder="搜索工作台或实验…" autocomplete="off" autofocus>
        <button type="button" data-close-find aria-label="关闭查找">${glyph('close')}</button></div>
        <nav aria-label="匹配的页面">${Object.entries(tabs).map(([key,name])=>
          `<button type="button" data-tab="${key}">${label(key,name)}</button>`).join('')}${experiments.map(labLink).join('')}</nav>
        <p hidden>没有匹配的页面</p>
      </dialog>`;
    }

    function start() {
      const allowed=hasRole('admin');
      const lead=allowed?'从一条异常登录开始':'先核对资料，再处理申请';
      const text=allowed?'载入三条合成日志，查看登录、批量读取和外连如何关联成风险事件。':'当前快照没有可供你处理的事件或申请。有新任务时，刷新状态再检查证据与权限。';
      return `<section class="cp-start">
        <div class="cp-start-copy"><small>${allowed?'本机演练　/　合成日志':'操作指南　/　当前身份'}</small>
          <h2>${lead}</h2><p>${text}</p>
          <div>${allowed?'<button type="button" data-demo>载入一组标注的合成日志</button>':''}
            <button type="button" data-tab="${allowed?'sources':'approvals'}">${allowed?'自行接入日志':'查看审批记录'} ${glyph('east')}</button>
          </div>
        </div>
        <div class="cp-story">
          <div class="cp-story-head"><span>示例事件链</span><span>未载入</span></div>
          <ol>${[['login','异常登录','身份日志'],['sources','批量读取','数据库'],['network','外部流量','网络日志']].map(
            ([icon,label,type])=>`<li><span>${glyph(icon)}</span><b>${label}</b><small>${type}</small></li>`
          ).join('')}</ol>
        </div>
      </section>`;
    }
    function workflow() {
      const isAdmin=hasRole('admin'), canReview=hasRole('approver'), canGrant=hasRole('analyst') || hasRole('requester');
      const links = [
        ['sources',isAdmin?'接入日志':'了解采集范围',isAdmin?'核对事件格式和来源。':'查看可见的采集器。'],
        ['incidents','核对风险',hasRole('analyst')?'按事件时间核对来源。':'查看有权读取的事件。'],
        ['resources',canGrant?'委托与取证':'查看资源',canGrant?'设置字段和有效期。':'按允许用途查看目录。'],
        ['approvals',canReview?'独立审批':'审批与执行',canReview?'先核实申请人和材料。':'申请人核对执行结果。']
      ];
      return `<section class="cp-card cp-road"><h2>调查与处置流程</h2>
        <ol>${links.map(([tab,label,descr],i)=>`<li><button type="button" data-tab="${tab}">
          <span aria-hidden="true">0${i+1}</span><span><b>${label}</b><small>${descr}</small></span>${glyph('right')}
        </button></li>`).join('')}</ol></section>`;
    }
    function item({kind,id},d) {
      const spec = groups.find(([code])=>code===kind);
      const incident = kind==='investigate';
      const row = (incident?d.incidents:d.approvals).find(r=>r.id===id);
      if(!spec || !row)return '';
      const label = incident?(Object.hasOwn(rules,row.rule)?rules[row.rule][0]:'风险事件'):
        (Object.hasOwn(actionLabel,row.action)?actionLabel[row.action]:'申请记录');
      const level=row.severity==='high'?'高风险':row.severity==='medium'?'中风险':'待核实';
      const detail=incident ? `${level} · ${(row.evidence||[]).length} 个来源引用` :
        kind==='receipt'?'只查原回执，不重复执行':kind==='blocked'?'检查授权、人员与材料':
        '授权 v'+(Number.isInteger(row.grant_revision)?row.grant_revision:'—');
      const stamp=incident?time(row.time):['receipt','blocked'].includes(kind)?'—':'到期 '+time(row.expires);
      const symbol={network_sensor_alert:'network',bulk_data_access:'sources',login_bulk_external_egress:'branches'};
      const icon=incident&&Object.hasOwn(symbol,row.rule)?symbol[row.rule]:spec[2];
      return `<button type="button" class="cp-work-item" data-severity="${incident?safe(row.severity):''}" data-kind="${kind}" data-work-id="${safe(id)}">
        <span class="cp-work-title"><span class="cp-work-icon">${glyph(icon)}</span>
          <span class="cp-work-copy"><b>${label}</b><code>${safe(id.slice(-8))}</code></span></span>
        <span class="cp-work-detail">${detail}</span><span class="cp-work-time">${stamp}</span>
        <span class="cp-work-label">${spec[1]}</span>${glyph('right')}</button>`;
    }
    const entries = w=>[...(w?.items||[]),...(w?.remainder||[])];
    function inbox(d,w) {
      const total=groups.reduce((sum,[key])=>sum+w.buckets[key],0);
      const empty=!total && !w.counts.sources && !w.counts.grants && !d.approvals.length && !d.incidents.length;
      if(empty)return '';
      const enabled=groups.filter(([key])=>w.buckets[key]>0);
      if(!enabled.some(([key])=>key===state.bucket))state.bucket='all';
      const records=entries(w).filter(row=>state.bucket==='all'||row.kind===state.bucket);
      const pages=Math.max(1,Math.ceil(records.length/6));
      state.page=Math.max(0,Math.min(state.page,pages-1));
      const offset=state.page*6;
      const visible=records.slice(offset,offset+6);
      const counts=[['all','全部'],...enabled].map(([key,label])=>
        `<button type="button" data-bucket="${key}" aria-pressed="${state.bucket===key}">${label}${key==='all'?'':` <b>${w.buckets[key]}</b>`}</button>`).join('');
      const range=offset ? (visible.length===1?`第 ${offset+1}`:`第 ${offset+1}–${offset+visible.length}`) : '展示 '+visible.length;
      const pager=pages===1?'':`<div class="cp-work-pages">
        <button type="button" data-work-page="prev" ${state.page===0?'disabled':''}>上一页</button>
        <span>${state.page+1} / ${pages}</span>
        <button type="button" data-work-page="next" ${state.page===pages-1?'disabled':''}>下一页</button>
      </div>`;
      const tip=total?'打开记录前会重新核对资格，审批和执行需要单独确认。':'没有符合当前身份和证据条件的待办。可以核对历史记录。';
      return `<section class="cp-card cp-inbox"><div class="cp-inbox-head"><h2>我的工作清单</h2>
        <small aria-live="polite">${range} / ${records.length} 项</small></div>
        ${total?`<div class="cp-inbox-groups" role="group" aria-label="筛选工作类别">${counts}</div>`:''}
        ${total?`<div class="cp-work-items">
          ${visible.map(row=>item(row,d)).join('')}</div>`:''}${pager}
        <p>${tip}</p>
      </section>`;
    }
    function browse(button) {
      const el=button.closest('.cp-inbox');
      if(!el || !state.data || state.tab!=='overview')return;
      const {bucket,workPage}=button.dataset;
      if(bucket){
        state.bucket=bucket;state.page=0;
      } else if(workPage==='next'||workPage==='prev'){
        state.page+=workPage==='next'?1:-1;
      } else return;
      const main=el.parentElement;
      el.outerHTML=inbox(state.data,state.data.worklist);
      const target=main.querySelector(bucket?'[data-bucket][aria-pressed=true]':'.cp-work-item');
      target?.focus({preventScroll:true});
      const panel=main.querySelector('.cp-inbox');
      if(panel?.getBoundingClientRect().top<0)panel.scrollIntoView({block:'start'});
    }
    // Draw only open items from this viewer's worklist. Keep snapshots and
    // selection inside the current panel so a refresh cannot reuse old details.
    function latestChain(d,w) {
      const cases=new Set(entries(w).filter(x=>x.kind==='investigate').map(x=>x.id));
      const row=d.incidents.filter(r=>cases.has(r.id) && r.rule==='login_bulk_external_egress' &&
        r.evidence_current===true && r.status==='open' && r.evidence?.length===3 && r.timing?.length===3 &&
        r.timing.every((t,i)=>Number.isFinite(t?.time) && (!i || t.time>r.timing[i-1].time) && r.evidence[i]?.source))
        .sort((a,b)=>b.time-a.time)[0];
      if(!row)return '';
      const [title,labels]=rules[row.rule];
      const measure=t=>Number.isInteger(t.rows)?t.rows.toLocaleString('zh-CN')+' 行':
        Number.isInteger(t.bytes)?t.bytes.toLocaleString('zh-CN')+' 字节':'';
      const span=secs=>{
        if(secs<1)return '小于 1 秒';
        const min=Math.floor(secs/60), rest=Math.floor(secs%60);
        if(!rest)return min+' 分钟';
        return (min?min+' 分 ':'')+rest+' 秒';
      };
      const severity=row.severity==='high'?'高风险':row.severity==='medium'?'中风险':'待核实';
      const stamps=row.timing.map(t=>t.time-row.timing[0].time);
      const duration=stamps.at(-1);
      const windowSize=Number.isFinite(row.window_seconds) && row.window_seconds>=duration ? row.window_seconds : null;
      const stages=['login','sources','network'];
      const how={collector_attested:'采集器标记',admin_time_bound_mapping:'时段内 IP 映射',unknown_subject:'主体待核',unattributed:'未归属'};
      const tick=(pos,i)=>`<circle class="cp-tone-${i}" cx="${pos}%" cy="50%" r="4" fill="currentColor" stroke="var(--cp-paper)" stroke-width="1.5"/>`;
      const interval=windowSize?`<div class="cp-span-caption"><span>事件跨度</span><span>规则窗口</span></div>
        <div class="cp-span-value"><strong>${span(duration)}</strong><b>${span(windowSize)}</b></div>
        <svg class="cp-span-plot" width="100%" height="16" aria-hidden="true">
          <line x1="0" x2="100%" y1="8" y2="8" stroke="var(--cp-line-strong)" stroke-width="2"/>
          <line x1="0" x2="${duration/windowSize*100}%" y1="8" y2="8" stroke="var(--cp-blue)" stroke-width="2"/>
          ${stamps.map((s,i)=>tick(s/windowSize*100,i)).join('')}
        </svg>`:`<div class="cp-span-value">事件跨度 <strong>${span(duration)}</strong></div>`;
      const sources=row.evidence.map((e,i)=>`
        <button class="cp-source-node cp-tone-${i}" type="button" data-evidence="${i}" aria-pressed="false" aria-controls="cp-inspector">
          <i>${glyph(stages[i])}</i>
          <svg class="cp-illustration" viewBox="0 0 96 82" aria-hidden="true" focusable="false">${illustrations[i]}</svg>
          ${i?`<span class="cp-elapsed">${span(stamps[i]-stamps[i-1])}</span>`:''}
          <span class="cp-node-label"><b>${safe(e.source)}</b><small>${labels[i]} <em>${measure(row.timing[i])}</em></small></span>
          <time>${time(row.timing[i].time)}</time>
        </button>`).join('');
      const detail=row.evidence.map((e,i)=>`
        <div data-fact="${i}" class="cp-observation cp-tone-${i}" hidden>
          <div><b>${safe(e.source)}</b><button type="button" data-evidence="all" aria-label="返回事件摘要">${glyph('close')}</button></div>
          <dl><dt>事件 ID</dt><dd>${safe(e.event_id)}</dd>
            <dt>事件时间</dt><dd>${time(row.timing[i].time)}</dd>
            <dt>主体依据</dt><dd>${Object.hasOwn(how,row.timing[i].attribution)?how[row.timing[i].attribution]:'未记录'}</dd>
            <dt>来源版本</dt><dd><code title="${safe(e.source_version)}">${safe(String(e.source_version||'未记录').slice(0,12))}${e.source_version?.length>12?'…':''}</code></dd>
          </dl>
        </div>`).join('');
      // Equal column widths aid scanning. Elapsed labels give the actual gaps.
      // The separate rule-window plot has a true time scale.
      return `<section class="cp-flow" data-mode="time" aria-label="最近的跨源事件">
        ${ceramicDefs}
        <header class="cp-flow-head">
          <div class="cp-case-title"><h2>${title}</h2><span class="cp-risk">${severity}</span></div>
          <div class="cp-switch" role="group" aria-label="证据视图">
            <button type="button" data-chain-mode="time" aria-pressed="true">${glyph('time')}时间轴</button>
            <button type="button" data-chain-mode="map" aria-pressed="false">${glyph('branches')}关系图</button>
          </div>
          <button class="cp-open" type="button" data-kind="investigate" data-work-id="${safe(row.id)}">核对证据 ${glyph('east')}</button>
        </header>
        <div class="cp-correlation">
          <div class="cp-links">
            <div class="cp-source-nodes" role="group" aria-label="选择日志源查看证据">${sources}</div>
            <div class="cp-map">
              <svg class="cp-edges" viewBox="0 0 200 300" preserveAspectRatio="none" aria-hidden="true">
                <path class="cp-tone-0" d="M0,50 C96,50 85,150 200,150"/>
                <path class="cp-tone-1" d="M0,150 H200"/>
                <path class="cp-tone-2" d="M0,250 C96,250 85,150 200,150"/>
              </svg>
              <div class="cp-actor">
                <i>${glyph('login')}</i><div><b title="${safe(row.actor)}">${safe(row.actor)}</b><small>关联主体</small></div>
              </div>
              <div class="cp-merge" aria-hidden="true">${glyph('right')}</div>
            </div>
          </div>
          <aside id="cp-inspector" aria-label="关联事件详情" aria-live="polite">
            <div data-fact="all">
              <div class="cp-incident-ref">跨源事件 <code>#${safe(row.id.slice(-8))}</code></div>
              <h3>${glyph('login')} ${safe(row.actor)}</h3>${interval}
            </div>${detail}
          </aside>
        </div>
        <div class="cp-flow-note">${glyph('binding')}<span>已关联 ${new Set(row.evidence.map(x=>x.source)).size} 个日志源。外部流量是否包含读取的数据，仍需核实。</span></div>
      </section>`;
    }
    function inspect(button){
      const panel=button.closest('.cp-flow');
      if(!panel || !state.data || state.tab!=='overview')return;
      const {evidence,chainMode}=button.dataset;
      if(chainMode){
        panel.dataset.mode=chainMode;
        for(const b of panel.querySelectorAll('[data-chain-mode]'))
          b.setAttribute('aria-pressed',String(b===button));
        return;
      }
      const previous=panel.querySelector('.cp-source-node[aria-pressed=true]');
      const selected=previous===button?'all':evidence;
      if(evidence==='all')previous?.focus({preventScroll:true});
      for(const b of panel.querySelectorAll('.cp-source-node'))
        b.setAttribute('aria-pressed',String(b.dataset.evidence===selected));
      for(const fact of panel.querySelectorAll('[data-fact]'))fact.hidden=fact.dataset.fact!==selected;
    }
    function overview(d) {
      const w=d.worklist;
      if(w?.schema!=='console-work/1'){
        return '<section class="cp-card"><h2>暂时无法读取工作清单</h2><p>请刷新状态并确认控制台与本机服务版本一致。已授权模块仍可从导航进入。</p></section>';
      }
      const queue=inbox(d,w);
      const notes={
        sources:`${d.sources.filter(s=>s.active===true).length} 个已启用`,
        incidents:`${d.incidents.filter(i=>i.evidence_current===true && i.status==='open' && i.severity==='high').length} 起高风险`,
        grants:'查看授权与用途',
        pending:`${w.buckets.review} 项待我复核`
      };
      const stats=metrics.map(([key,name,tab])=>`<div><button type="button" data-tab="${tab}">
        <i>${glyph(tab)}</i><strong>${w.counts[key]}</strong><span class="cp-metric-name">${name}</span>
        <span class="cp-metric-foot">${notes[key]}${glyph('right')}</span></button></div>`).join('');
      const demo=hasRole('admin') && queue ? '<button type="button" data-demo>再载入一组合成日志</button>':'';
      const explain=hasRole('admin')?'载入演练会新增三个日志源、三条事件和一条带时间的身份映射，仅在演练环境使用。':'载入合成数据需要管理员权限。';
      const access=`<section class="cp-scope-note"><div><h2>快照范围</h2>
        <p>每类先取最近 100 条，再按当前身份筛选。待审批是可见的有效申请，待我复核还要满足独立审批条件。</p>
        <p>${explain}</p></div>${demo}</section>`;
      return `${!queue?start():''}<div class="cp-stats" aria-label="当前快照统计">${stats}</div>
        ${latestChain(d,w)}<div class="cp-workbench">${queue}${workflow()}</div>${access}`;
    }
    return {navigation,heading,context,overview,browse,inspect,entries,launcher,glyph,brand,publicLabs:experiments.slice(0,6).map(labLink).join('')};
  };
})();
