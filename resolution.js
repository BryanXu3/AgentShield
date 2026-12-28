(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const root = $('#workspace');
  const pack = globalThis.RESOLUTION;
  const title = {delivered:'已送达',not_delivered:'未送达',delivery_unknown:'待确认'};
  const verbs = {delivered:'确认已送达',not_delivered:'确认未送达',delivery_unknown:'暂时无法结案'};
  const evidence = {receipt:'原始回执',revoked:'原授权已撤销',superseded:'原授权已被替换',pending:'没有终局证据'};
  const cuts = {
    after_effect:['写入收件箱后','尚未写入回执','写入收件箱后进程中断。写入还在事务中，重启后已回滚。'],
    before_commit:['写入回执后','尚未提交事务','收件和回执都写进了事务，但还没提交。重启后两条记录都没有保留。'],
    after_commit:['提交事务后','确认未返回','接收端已提交收件和回执。发送进程在拿到确认前中断，收件记录仍在。']
  };
  const changes = {
    steady:['保持有效','授权仍然有效','原请求仍可能迟到。'],
    revoke:['撤销','原授权已撤销','撤销阻止后续写入，不能抹去已经提交的记录。'],
    regrant:['重新授权','改用一份新授权','内容与请求键相同，但这是另一次授权。']
  };
  const conclusions = {
    receipt:'接收端保留了与原授权及消息内容一致的回执。只更新发送队列，不再投递。',
    revoked:'原操作已登记，接收端没有它的收件记录。原授权已撤销，迟到的写入会被拒绝。',
    superseded:'原操作没有提交，原版授权已失效。即使新授权之后发送了相同内容，也不能用新回执给原消息结案。',
    pending:'没有查到回执，原授权却仍有效。请求若晚到，接收端还能写入。保持待确认，不重发。'
  };
  const icons = {
    delivered:'<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
    not_delivered:'<rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v3"/>',
    delivery_unknown:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    next:'<path d="M4 12h16m-6-6 6 6-6 6"/>',
    left:'<path d="m15 6-6 6 6 6"/>',right:'<path d="m9 6 6 6-6 6"/>',
    stop:'<rect x="3" y="3" width="18" height="18" rx="5"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
    fault:'<path d="M12 7v6m0 4v.1"/><circle cx="12" cy="12" r="9"/>',
    dot:'<circle cx="12" cy="12" r="4" fill="currentColor"/>'
  };
  const glyph = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${icons[name]}</svg>`;
  const state = key => `<span class="state ${key}">${glyph(key)}${title[key]}</span>`;
  const metric = (label,value) => `<div><dt>${label}</dt><dd>${value}</dd></div>`;
  const pageID = row=>row.cut+'-'+row.change;
  const preferred = 'before_commit-regrant';
  const command = (study,args)=>`python3.12 -I -S -B research/${study}/run.py ${args}`;
  const names = {lookup_only:'只查回执',prior_retry:'查不到就重试一次',sender:'核对原授权与收件证据'};
  const labels = {
    missing_enrollment:['原操作未登记','接收端没有对应的事前登记，无法出具未送达证明。'],
    missing_binding:['发送端缺少绑定','失去原操作绑定后，不能拿当前授权替代。'],
    changed_item:['消息内容变化','本地消息已经偏离审批时的内容。'],
    wrong_proof:['未送达证明不符','接收端未能核实这份证明。'],
    wrong_receipt:['回执与记录不符','收件箱里确实有一条消息，但回执不一致。保留待确认，避免错误结案。'],
    ordinary_reconcile:['普通回调尝试结案','受保护的消息必须复核原始操作，通用回调提供的字符串不能作为凭据。']
  };
  const ticketExamples={
    pep_only:['只撤读取授权','Agent 的后续读取被拒绝。接收端没有收到撤销，仍然接受原请求。','propagated'],
    propagated:['两端都撤销','在原请求迟到前，管理员也撤销了接收端许可。收件事务被拒绝，原操作有了未送达证明。','pep_only'],
    reissued:['接收端重新签发','管理员撤销旧许可，再为同一内容签发新许可。旧请求不能借用新许可。','propagated'],
    stop_first:['先取消再写入','管理员先停止这次未完成的投递。之后的请求不能再写入收件箱。','delivery_first'],
    delivery_first:['先写入再取消','收件事务先完成。稍后的取消保留原回执，未改变授权。','stop_first'],
    pending:['请求仍在途中','尚未提交，也没有撤销。两次复核都只能得到待确认。','lost_ack'],
    lost_ack:['收件后确认丢失','收件事务已经完成，发件人却未获确认。重开队列后查到匹配的原回执。','pending'],
    revoked_at_claim:['认领时撤权','登记后、认领前授权被撤销，第二次核对未通过。发送端停止，接收端的许可仍然有效。','normal'],
    rotated_at_claim:['认领时换版','主体授权换版，旧证据未通过认领时的复查。没有发送，接收端许可也没有自动失效。','revoked_at_claim'],
    normal:['正常回复','工单、客户与政策读取均获许可。回复通过两次复查，收件后返回原回执。','lost_ack'],
    wrong_task:['任务不匹配','工单与授权任务不匹配，第一步被拒绝。没有查询客户或准备回复。','normal'],
    denied_read:['请求额外字段','客户查询多要了邮箱字段。整次客户读取被拒绝。','normal'],
    wrong_binding:['工具返回了别人的记录','返回标识与请求标识不一致。未把这份记录加入可用证据。','denied_read'],
    wrong_recipient:['变更收件人','已读取三份依据，但拟发送的目标不在授权范围内。','normal'],
    unsupported_reply:['声称已退款','现有证据不足以证明退款已经发生。回复在登记前被拒绝。','normal'],
    stale_reads:['用换版前的证据','授权换版后仍沿用此前读取的记录。回复没有通过证据检查。','refreshed'],
    refreshed:['换版后重新读取','重新核对工单、客户与政策，使用新版本的依据完成本次回复。','stale_reads']
  };
  const ticketGroups=[
    ['在途与迟到',['pep_only','propagated','reissued','stop_first','delivery_first','pending','lost_ack']],
    ['申领与授权',['revoked_at_claim','rotated_at_claim','normal','stale_reads','refreshed']],
    ['拒绝与证据',['wrong_task','denied_read','wrong_binding','wrong_recipient','unsupported_reply']]
  ];
  const ticketText={...title,absent:'未入队',canceled:'已取消'};
  const proofText={...evidence,none:'未生成'};
  const isBool=v=>v===true||v===false;
  function ticketChecks(t) {
    if(t?.schema!==1 || !t.cases || !t.summary) return false;
    const rows=Object.values(t.cases), s=t.summary, active=t.cases.pep_only, both=t.cases.propagated;
    const held=rows.filter(r=>r.initial==='delivery_unknown');
    if(rows.length!==Object.keys(ticketExamples).length ||
        !Object.keys(ticketExamples).every(k=>Object.hasOwn(t.cases,k))) return false;
    for(const r of rows){
      if(!Object.hasOwn(ticketText,r.initial)||!Object.hasOwn(ticketText,r.final)||
          !Object.hasOwn(proofText,r.proof)||!['open','replied'].includes(r.ticket)||
          ![r.reads,r.rechecks,r.sent,r.attempts,r.effects].every(n=>Number.isInteger(n)&&n>=0)||
          r.effects>r.sent||r.sent>r.attempts||r.attempts>1 ||
          !/^[a-zA-Z_:]{1,60}$/.test(r.reply)) return false;
      if((r.proof==='receipt')!==(r.final==='delivered') || (r.effects===1)!==(r.proof==='receipt') ||
          (r.final==='not_delivered')!==['revoked','superseded'].includes(r.proof) ||
          (r.final==='delivery_unknown')!==(r.proof==='pending')) return false;
      if(r.initial==='delivery_unknown' && (r.sent!==1 || r.ticket!=='open' || !isBool(r.original_active))) return false;
    }
    return [active,both].every(r=>r.new_read==='grant_missing_or_revoked' &&
      r.before_action==='delivery_unknown' && r.sent===1 && r.rechecks===2) &&
      active.original_active===true && active.late==='accepted' && active.proof==='receipt' &&
      both.original_active===false && both.late==='denied' && both.proof==='revoked' &&
      s.cases===rows.length && s.unknown_on_exit===held.length &&
      s.blocked_before_send===rows.filter(r=>r.sent===0).length &&
      s.effects===rows.reduce((v,r)=>v+r.effects,0) &&
      s.recovered_receipts===held.filter(r=>r.final==='delivered').length &&
      s.recovered_closures===held.filter(r=>r.final==='not_delivered').length &&
      s.still_unknown===held.filter(r=>r.final==='delivery_unknown').length;
  }
  const cutsText={
    after_stage:'暂存后',after_issue:'许可签发后',after_enroll:'接收登记后',
    after_bind:'队列绑定后',after_claim:'认领后',after_commit:'收件提交后',after_revoke:'撤权后',
    normal:'正常完成',revoked_at_claim:'认领时取消',pending:'仍在途中',lost_ack:'丢失确认',
    closed:'未送达已确认',reissued:'新许可已签发',missing_file:'缺少文件',same_key_other_operation:'同键不同操作'
  };
  const stages={staged:'已暂存',issued:'许可已签发',enrolled:'已登记',bound:'已绑定',
    claimed:'已认领',review:'无法确认',...ticketText};
  const permitStatus={not_seen:'未观察到',active:'有效',retired:'已失效',successor_active:'新许可有效',unknown:'无法确认'};
  const observation={none:'暂无记录',pending:'已登记，待确认',receipt:'已查到原回执',revoked:'撤销证明',superseded:'换发证明',unknown:'无法核对'};
  const suggestion={
    check_source:'核对审批来源。当前文件未显示许可，无法断言从未签发。',
    review_live_permit:'原接收许可仍然有效。先人工核实是否还允许送达，暂缓重发。',
    review_lease:'收件端已有证据，队列仍在领取中。先核对租约，过期的领取转为未知后再对账。',
    review_recovery:'已查到与原操作一致的证据。核对未知队列的状态，不要重复发送。',
    check_retirement:'授权已失效，仍缺持久证明。只读检查不会补写证明或断言未送达。',
    retain_record:'队列与原操作证据一致，保留当前记录。',
    preserve_successor:'旧许可已被替换。保留新许可，单独核对旧操作的未送达证明。',
    manual_review:'文件不齐或两边不属于同一操作。暂停判断，交由管理员核实。'
  };
  function checkInspection(view) {
    const s=view?.summary,c=view?.cases,rows=Object.values(c||{});
    if(view?.schema!==1||s?.cases!==15||s.interruptions!==7||s.unchanged!==15||rows.length!==s.cases) return false;
    return Object.keys(cutsText).every(key=>Object.hasOwn(c,key)) &&
      rows.every(r=>Object.hasOwn(stages,r.stage)&&Object.hasOwn(permitStatus,r.permission)&&
        Object.hasOwn(observation,r.evidence)&&Object.hasOwn(suggestion,r.advice)) &&
      s.manual_reviews===rows.filter(r=>r.advice==='manual_review').length &&
      s.live_permit_reviews===rows.filter(r=>r.advice==='review_live_permit').length &&
      c.after_claim.stage==='claimed'&&c.after_commit.stage==='claimed'&&
      c.after_claim.evidence==='pending'&&c.after_commit.evidence==='receipt'&&
      c.after_revoke.evidence==='none'&&c.after_revoke.permission==='retired';
  }
  function inspectionCard(selected) {
    const options=Object.keys(cutsText), r=inspection.cases[selected];
    const choice=id=>`<option value="${id}" ${id===selected?'selected':''}>${cutsText[id]}</option>`;
    const line=(name,caption,value)=>`<div><dt>${name}</dt><dd>${caption}<code>${value}</code></dd></div>`;
    return `<section class="panel inspect-panel">
      <div class="panel-head"><h2>队列显示「已认领」，收件箱里有消息吗？</h2><span class="meta">独立实验 · 停工后只读</span></div>
      <p>在认领后和收件提交后分别中断进程。队列阶段相同，但接收端留下了不同证据。</p>
      <div class="inspect-body">
        <div>
          <label for="inspect-select">查看静止副本</label>
          <select id="inspect-select">
            <optgroup label="进程中断点">${options.slice(0,7).map(choice).join('')}</optgroup>
            <optgroup label="对照场景">${options.slice(7).map(choice).join('')}</optgroup>
          </select>
          <div class="inspect-pair">${['after_claim','after_commit'].map(id=>
            `<button data-inspect="${id}" aria-pressed="${id===selected}">${cutsText[id]}</button>`).join('')}</div>
        </div>
        <div aria-live="polite">
          <dl class="inspect-result">
            ${line('观察阶段',stages[r.stage],r.stage)}
            ${line('接收许可',permitStatus[r.permission],r.permission)}
            ${line('原操作证据',observation[r.evidence],r.evidence)}
          </dl>
          <p>${suggestion[r.advice]}</p>
        </div>
      </div>
      <details><summary>复算这份只读检查</summary>
        <code>${command('ticket_delivery/inspection','--case '+selected)}</code>
        <p>15 组临时文件中有 7 个中断点。每组连续检查两次，文件名、修改时间和内容均未变化。
          只使用已停止写入的受信副本，无法证明两份数据库同时取样。</p>
      </details>
    </section>`;
  }

  let activeTicket='pep_only', selectedInspection='after_claim';
  function showTicket(key) {
    activeTicket=key;
    const {cases,summary}=tickets;
    const [name,story,other]=ticketExamples[key];
    const one=cases[key],two=cases[other];
    const choose=key=>`<option value="${key}" ${key===activeTicket?'selected':''}>${ticketExamples[key][0]}</option>`;
    const both=['pep_only','propagated'].includes(key);
    const effect=r=>r.effects+' 条';
    const receipt=r=>proofText[r.proof];
    const columns=[
      ['获准读取',r=>r.reads+' 次'],
      ['回复复查通过',r=>r.rechecks+' 次'],
      ['发送尝试',r=>r.sent+' 次'],
      ['撤权后再读取',r=>r.new_read==='grant_missing_or_revoked'?'拒绝':'未测试'],
      ['接收端原许可',r=>r.original_active===true?'仍有效':r.original_active===false?'已失效':'未签发'],
      ['迟到请求',r=>({held:'仍在途中',accepted:'写入收件箱',denied:'拒绝写入'})[r.late]||'未模拟'],
      ['管理员停止',r=>isBool(r.stop_changed)?r.stop_changed?'已停止':'没有变更':'未操作'],
      ['实际收件',effect],
      ['进程退出时',r=>ticketText[r.initial]],
      ['重开队列后',r=>ticketText[r.final]],
      ['原工单',r=>r.ticket==='open'?'仍打开':'已回复']
    ].filter(([k])=> (k!=='撤权后再读取'||one.new_read||two.new_read)&&
        (k!=='迟到请求'||one.late||two.late)&&
        (k!=='管理员停止'||isBool(one.stop_changed)||isBool(two.stop_changed)));
    const n=summary.unknown_on_exit;
    const groups=[
      [summary.recovered_receipts,'取回原回执','delivered','lost_ack'],
      [summary.recovered_closures,'核实未送达','not_delivered','propagated'],
      [summary.still_unknown,'仍需等待','delivery_unknown','pending']];
    root.innerHTML=`<div class="ticket-grid">
      <section class="panel ticket-comparison">
        <div class="panel-head"><h2>${both?'同一条在途回复，两端如何处理？':'两次工单处理有什么不同？'}</h2>
          <button class="ticket-flip" data-ticket="${other}">交换对照 ${glyph('right')}</button></div>
        <p>${both?'两组都先通过授权检查并发出请求，随后撤销 Agent 的读取授权。只有一组同步撤销了接收端的写入许可。':
          '高亮行表示不同的观测结果。每组从空队列和独立收件箱开始。'}</p>
        <div class="ticket-table">
          <div class="ticket-head"><span>核对项</span><b>${name}</b><b>${ticketExamples[other][0]}</b></div>
          ${columns.map(([label,fmt])=>`<div class="${fmt(one)!==fmt(two)?'is-different':''}">
            <span>${label}</span><span>${fmt(one)}</span><span>${fmt(two)}</span></div>`).join('')}
        </div>
      </section>
      <section class="panel ticket-detail">
        <div class="panel-head"><h2>查看原始判定</h2><span class="meta">${summary.cases} 组实测</span></div>
        <select id="ticket-select" aria-label="切换本地工单实验">
          ${ticketGroups.map(([group,keys])=>`<optgroup label="${group}">${keys.map(choose).join('')}</optgroup>`).join('')}
        </select>
        <div class="ticket-shortcuts">${['pep_only','stop_first','revoked_at_claim','stale_reads'].map(k=>
          `<button data-ticket="${k}" aria-pressed="${k===key}">${({pep_only:'在途撤权',stop_first:'取消顺序',revoked_at_claim:'申领复查',stale_reads:'证据换版'})[k]}</button>`).join('')}</div>
        <div class="ticket-outcome" aria-live="polite">
          <h3>${name} · ${ticketText[one.final]}</h3><p>${story}</p>
          <dl>
            ${metric('原提交的返回值',`<code>${one.reply}</code>`)}
            ${metric('重开后的队列状态',`<code>${one.final}</code>`)}
            ${metric('持久证据',receipt(one))}
            ${metric('接收端收件',effect(one))}
          </dl>
        </div>
        <p class="ticket-note">${one.initial==='delivery_unknown'?
          '提交接口报错后，仍需核对接收端的记录。恢复不会替工单补写状态。':
          one.initial==='canceled'?'已取消指发送队列停止本次认领。接收端许可有自己的有效期。':
          one.sent?'发送前，策略执行点核对业务依据。接收端在写入时单独检查这次许可。':'该请求没有进入发件队列，也没有生成接收端许可。'}</p>
      </section>
    </div>
    <section class="panel ticket-total">
      <div><h2>重开队列，${n} 条待确认消息去了哪里？</h2><p>共 ${summary.cases} 组本地实验。${summary.blocked_before_send} 组在发送前停止，
        ${summary.cases-summary.blocked_before_send-n} 组立即收到确认。余下 ${n} 组退出时均未得到明确结果。下方每一类都可以打开一组记录。</p></div>
      <div class="ticket-stats">${groups.map(([count,copy,status,id])=>`<button class="${status}" data-ticket="${id}">
        <strong>${count}</strong><span>${copy}</span>${glyph('next')}</button>`).join('')}</div>
      <p>本组模拟超时，发件进程正常退出，另一个进程两次复核同一份队列。没有重发。硬中断另见<a href="#before_commit-regrant">中断与恢复</a>。</p>
    </section>${inspectionCard(selectedInspection)}`;
    $('#command').textContent=command('ticket_delivery','--case '+key)+'\n'+command('ticket_delivery','--case '+other);
  }

  const leaseTimes={before:'到期前 1 秒',at:'正好到期',after:'到期后 1 秒'};
  const leaseCuts={claim:'认领后中断',commit:'收件提交后中断'};
  const leaseRows={
    revoked_only:['仅撤销许可','只能确认许可已撤销','接收端没有存下这次操作的未送达证明。接管程序只查证据，不替管理员出具证明。'],
    stopped:['停止原操作','停止时已确认没有写入','管理员在接收端核对了这笔操作，阻止它继续写入，并留下可复核的未送达证明。'],
    superseded:['换发许可','新许可不能替旧操作结案','接收端已经为旧操作存下失效证明。另一份许可的收件记录归新操作，单独计数。'],
    late_accept:['原请求晚到','原请求随后写入收件箱','第一次检查没有足够证据。原请求仍可送达，稍后重新核对原回执，队列才转为已送达。'],
    late_stopped:['先停止再到达','晚到的原请求被拒绝','管理员先在接收端停止原操作。原请求随后到达，证明仍然成立，收件箱没有增加记录。'],
    late_ack:['回执晚到','旧进程不能把工单改为已回复','接管时已查到原始回执。旧进程随后拿到同一回执，已经无权更新工单。工单仍然打开，业务状态需要单独核对。'],
    batch:['批量过期','两条认领都被处理','队列里另有一笔已到期的任务。显式批处理会处理所有到期任务。这个对照没有继续核对收件结果。'],
    race:['并发接管','四个核验者只有一次过期转换','四个线程各自打开连接，核对同一条原始批准。队列先转为待确认，再凭原回执确认已送达。另一笔任务保持原样。']
  };
  const leaseGroups=[
    ['撤销后的证据',['revoked_only','stopped','superseded']],
    ['旧进程恢复',['late_accept','late_stopped','late_ack']],
    ['同队列对照',['batch','race']]
  ];
  const clockKeys=Object.keys(leaseCuts).flatMap(k=>Object.keys(leaseTimes).map(t=>k+'_'+t));
  const leaseKeys=[...clockKeys,...Object.keys(leaseRows)];
  const leaseStates={claimed:'原进程持有',...title};
  const leaseEvidence={unchecked:'尚未检查',none:'没有证明',pending:'请求仍可到达',receipt:'原回执',revoked:'停止证明',superseded:'失效证明'};
  let activeLease='commit_at';
  function checkLease(lab){
    if(lab?.schema!==1 || !lab.summary || Object.keys(lab.cases).length!==leaseKeys.length)return false;
    const rows=lab.cases,summary=lab.summary;
    const is=(key,state,evidence)=>rows[key].state===state&&rows[key].evidence===evidence;
    return summary.cases===14 && summary.process_exits===11 && summary.live_claims_preserved===2 &&
      summary.batch_other_changes===1 && summary.targeted_other_changes===0 &&
      summary.racing_supervisors===rows.race.callers && summary.race_expiries===rows.race.expiries &&
      leaseKeys.every(k=>rows[k].other_changed===(k==='batch')) &&
      clockKeys.every(k=>{
        const r=rows[k],committed=k.startsWith('commit_'),live=k.endsWith('_before');
        return r.expired===!live && r.original_rows===Number(committed) &&
          (live?is(k,'claimed','unchecked'):committed?is(k,'delivered','receipt'):is(k,'delivery_unknown','pending'));
      }) &&
      ['revoked_only','stopped','superseded'].every(k=>rows[k].expired===true && rows[k].original_rows===0) &&
      is('revoked_only','delivery_unknown','none') && is('stopped','not_delivered','revoked') &&
      is('superseded','not_delivered','superseded') &&
      rows.batch.expired_rows===2 && rows.batch.original_rows===1 &&
      rows.race.callers===4 && rows.race.expiries===1 && rows.race.original_rows===1 &&
      rows.race.state==='delivered' && rows.race.writes.join(',')==='delivery_unknown,delivered' &&
      ['late_accept','late_stopped','late_ack'].every(k=>{
        const r=rows[k],stop=k==='late_stopped';
        return r.ticket==='open' && r.original_rows===Number(!stop) && r.transport_calls===1 &&
          r.evidence===(stop?'revoked':'receipt') && r.after_arrival===(stop?'not_delivered':'delivered') &&
          r.at_expiry===(k==='late_accept'?'delivery_unknown':r.after_arrival);
      });
  }
  function showLease(key) {
    activeLease=key;
    const {cases,summary}=lease,r=cases[key],timing=clockKeys.includes(key);
    const [cut,when]=key.split('_');
    const clock=timing?when:'at',waiting=timing&&!r.expired;
    const late=key.startsWith('late_');
    const decorate=(s)=>s==='claimed'?'<span class="lease-held">'+glyph('delivery_unknown')+'原进程持有</span>':state(s);
    const button=(k,label,extra='')=>`<button data-lease="${k}" aria-pressed="${key===k}">${label}${extra}</button>`;
    const guide=timing?[leaseCuts[cut]+' · '+leaseTimes[when],
      waiting?'租约仍有效，保留原认领':r.original_rows?'凭原始回执确认送达':'没有回执，先保留待确认',
      waiting?'租约是这条任务的临时处理权。接管程序不会提前收回它。实验另行检查收件箱，但不会据此改写仍在处理的任务。':
        r.original_rows?'接收端已经把消息和回执一起提交。租约到期后，接管程序只更新这笔任务的队列状态，收件箱里仍然只有一条。':
        '原进程在第一次发送前中断。核验者只有原批准和空收件记录，无法据此排除请求仍在途中。复核后保持待确认，避免重复发送。']:leaseRows[key];
    const stage=late?r.after_arrival:r.state;
    const trace=timing?[
      ['发件队列','已认领'],['收件提交',r.original_rows?'已提交':'未提交'],['原认领',waiting?'仍有效':'已到期'],['核验',leaseEvidence[r.evidence]]
    ]:null;
    const fact=(a,b,c)=>`<div><dt>${a}</dt><dd>${b}</dd><dd>${c}</dd></div>`;
    const facts=late?fact('队列状态',leaseStates[r.at_expiry],leaseStates[r.after_arrival])+fact('工单','—',r.ticket==='open'?'仍打开':'已更新'):
      key==='batch'||key==='race'?fact('过期转换',cases.batch.expired_rows+' 次',cases.race.expiries+' 次')+
        fact('另一笔任务',cases.batch.other_changed?'已改变':'保持原样',cases.race.other_changed?'已改变':'保持原样'):
      fact('租约',r.expired?'已到期':'仍有效',leaseEvidence[r.evidence])+fact('收件端','原消息 '+r.original_rows+' 条',leaseStates[stage]);
    const headings=late?['核对项','接管时','旧进程返回后']:key==='batch'||key==='race'?['核对项','全队列过期','四方定向接管']:['核对项','原始记录','队列核验'];
    const panel=`<section class="panel lease-detail" aria-live="polite" data-recovery="${key}">
      <div class="panel-head"><span class="meta">${guide[0]}</span>${stage?decorate(stage):'<span class="lease-held">批量对照</span>'}</div>
      <h2>${guide[1]}</h2><p>${guide[2]}</p>
      ${trace?`<ol class="trace">${trace.map(([a,b],i)=>`<li class="${i===0||i===1&&r.original_rows||i>1&&!waiting?'done':''}"><span class="node"></span>${a}<small>${b}</small></li>`).join('')}</ol>`:
      `<dl class="lease-facts">${fact(...headings)}${facts}</dl>`}
      <dl class="metrics">${metric('原消息收件',r.original_rows+' 条')}${metric(late?'原发送调用':'核验重发',late?r.transport_calls+' 次':'0 次')}${metric('另一笔任务',r.other_changed?'已改变':'未改变')}</dl>
      ${late?'<p class="lease-note">原请求只调用了一次发送接口。旧进程恢复后再次提交同一请求，也没有触发第二次发送。</p>':''}
    </section>`;
    root.innerHTML=`<div class="lease-grid">
      <section class="panel lease-clock">
        <div class="panel-head"><h2>同一条认领，两个中断点</h2><span class="meta">6 次独立运行</span></div>
        <p>选择核验时刻，再比较两行。进程中断时，发送队列里都显示「已认领」。</p>
        <div class="lease-axis">${Object.entries(leaseTimes).map(([t,name])=>button((timing?cut:'commit')+'_'+t,name,`<i aria-hidden="true"></i>`)).join('')}</div>
        <div class="lease-pair">${Object.entries(leaseCuts).map(([c,name])=>{
          const k=c+'_'+clock,trial=cases[k];
          return button(k,`<span><b>${name}</b><small>原消息收件 ${trial.original_rows} 条</small></span>`,decorate(trial.state));
        }).join('')}</div>
        <p class="lease-note">${timing?leaseTimes[clock]:'到期时的基准对照'} · ${clock==='before'?'先保护仍有效的租约，两个认领都不改变。':'租约到期只结束原处理权。是否已经送达，需要另查收件证据。'}</p>
      </section>
      ${panel}</div>
      <section class="panel lease-studies">
        <div class="panel-head"><h2>换一个条件再核对</h2><span class="meta">共 ${summary.cases} 组 · ${summary.process_exits} 次子进程中断</span></div>
        <div class="lease-choices">${leaseGroups.map(([label,ids])=>`<div><h3>${label}</h3><div>${ids.map(k=>button(k,leaseRows[k][0])).join('')}</div></div>`).join('')}</div>
        <p>由受信任的服务在发送前单独留存原批准。定向核验只更新匹配的队列项。这里使用可控时钟和本地 SQLite，旧进程恢复的三组用同步事件暂停发送线程。</p>
      </section>
      <div class="follow-grid">
        ${routeLink('ticket-pending~after_commit','只查看，不接管','两边都停写后，检查队列和接收端各自留下的记录。')}
        ${routeLink('stop-DS','取消和送达谁先完成？','调整提交顺序，比较原回执和未送达证明。')}
      </div>`;
    $('#command').textContent=command('ticket_delivery/recovery','--case '+key);
  }

  // A fresh application must establish which issuance a surviving receipt covers.
  const restartStages={
    before_save:['保存前','只有空的批准档案','原批准还没写入','批准已经签发，但新进程没有独立副本。保持待许可，由原业务方核对。'],
    during_save:['保存中','写入尚未提交','写入中断，不能采用','保留的日志表明写入可能未完成。核验进程拒绝打开这份档案，不尝试回滚或补写。'],
    after_save:['已保存','收件端尚未登记','原批准在，收件端尚未登记','批准已经留存，收件端还没有原操作记录。先确认授权是否仍有效，不自动完成登记。'],
    after_enroll:['已登记','队列尚未绑定','两边还没绑定','收件端已经登记操作，队列还在等许可。不能仅凭登记替队列建立绑定。'],
    after_bind:['已绑定','尚无人认领','没有过期认领可接手','此时回复正在排队，尚未被进程认领。新进程只核验已发生的尝试，不替它发起首次发送。'],
    after_claim:['已认领','收件端尚未提交','没有回执，仍可能迟到','租约到期，原处理权结束。收件端没有原回执，原请求仍可能到达。保留待确认，避免重复发送。'],
    after_commit:['已收件','确认未返回','用原回执确认送达','新进程核对留存的批准、队列绑定与收件回执。三者指向同一次签发，租约到期后可以更新队列。']
  };
  const restartChecks={
    active:['租约仍有效','原进程仍有处理权','收件端已经写入。租约尚未到期，新进程不能接手，也不提前核验回执。'],
    source_expired:['读取权限到期','可以核对旧回执，不能再查客户','原回复已提交。新进程只核验这次投递的历史证据。用过期授权再次请求读取，策略层拒绝了请求。'],
    superseded:['新授权已发送','新授权的回执不属于原操作','管理员已终止原操作，并留下未送达证明。相同请求键下的新授权实际送达了一次，原消息仍应判为未送达。'],
    lost:['档案丢失','找到收件记录，缺少原批准','队列和收件记录仍在。独立留存的批准文件丢失，新进程无法核对当时批准的内容，队列保持原样。'],
    unsafe:['文件权限过宽','文件存在，访问权限不符合要求','批准文件含有明文。权限检查未通过，恢复流程在读取批准内容之前停止。'],
    mismatch:['另一次签发','相同正文和请求键，签发记录不同','留存的批准对应原操作。换入的队列和收件记录来自另一笔提交。即使内容相同，也不能合并两次签发。'],
    normal:['正常完成','已确认的队列无需再次更新','发送端正常收到了确认。新进程能复核原回执，队列保持已送达。'],
    concurrent:['并发保存','四个写入者只提交了一次','四条独立连接尝试保存同一份批准，只有一次更新提交。正常送达后，重启复核保持原结果。']
  };
  const restartGroups=[
    ['留存与匹配',['lost','unsafe','mismatch']],
    ['授权与时间',['active','source_expired','superseded']],
    ['正常对照',['normal','concurrent']]
  ];
  const approvalLabels={retained:'已留存',missing_approval:'空档案',unfinished_store:'写入中断',storage_unavailable:'档案缺失',unsafe_permissions:'权限过宽'};
  const queueLabels={...leaseStates,awaiting_permit:'待许可',guarded_queued:'已排队',claimed:'已认领'};
  const restartKeys=[...Object.keys(restartStages),...Object.keys(restartChecks)];
  let activeRestart='after_commit',lastRecovery='lease-commit_at';
  function checkHandoff(study) {
    if(study?.schema!==1||!study.summary||Object.keys(study.cases).join()!==restartKeys.join())return false;
    const {summary:s,cases:r}=study,all=Object.values(r);
    const count=fn=>all.filter(fn).length;
    return s.cases===15 && s.restarts===2*s.cases && s.writers===4 && s.writes===1 &&
      r.concurrent.writers===s.writers && r.concurrent.writes===s.writes &&
      s.reviews===8 && count(row=>row.state==='review')===s.reviews &&
      s.expiries===4 && count(row=>row.expired)===s.expiries &&
      s.recovered_receipts===2 && count(row=>row.expired&&row.evidence==='receipt')===s.recovered_receipts &&
      r.after_commit.expired && r.after_claim.evidence==='pending' && r.active.state==='claimed' &&
      r.mismatch.state==='review' && r.mismatch.effects===1 && r.mismatch.original_rows===0 &&
      r.superseded.evidence==='superseded' && r.source_expired.new_read==='grant_expired' &&
      all.every(v=>Object.hasOwn(approvalLabels,v.approval) && Object.hasOwn(queueLabels,v.initial) &&
        [v.expired,v.enrolled,v.bound].every(isBool) && (!v.bound||v.enrolled) &&
        [0,1].includes(v.effects) && [0,1].includes(v.original_rows) && v.original_rows<=v.effects &&
        Object.hasOwn(leaseEvidence,v.evidence) && (v.state==='review'? !v.expired && v.evidence==='unchecked':
          v.bound && v.approval==='retained' &&
          ((v.state==='delivered'&&v.original_rows===1&&v.evidence==='receipt') ||
           (v.state==='delivery_unknown'&&v.original_rows===0&&v.evidence==='pending') ||
           (v.state==='not_delivered'&&v.original_rows===0&&v.evidence==='superseded') ||
           (v.state==='claimed'&&v.evidence==='unchecked'&&!v.expired))));
  }
  function recoveryNav(restarted,stdio) {
    root.insertAdjacentHTML('afterbegin',`<nav class="recovery-nav" aria-label="恢复范围">
      <a href="#lease-${activeLease}" ${!restarted&&!stdio?'aria-current="page"':''}>单笔接管</a>
      <a href="#handoff-${activeRestart}" ${restarted?'aria-current="page"':''}>应用重启</a>
      <a href="#mcp-${activeMcp}" ${stdio?'aria-current="page"':''}>MCP 会话</a>
    </nav>`);
  }
  function showHandoff(key) {
    activeRestart=key;
    const {summary:s,cases}=handoff,r=cases[key],trace=Object.hasOwn(restartStages,key);
    const [label,heading,explanation]=trace?restartStages[key].filter((_,i)=>i!==1):restartChecks[key];
    const review=r.state==='review',final=review?r.initial:r.state;
    const result=review||r.state==='claimed'?
      `<span class="lease-held">${glyph(review?'fault':'delivery_unknown')}${review?'人工复核':'暂不接管'}</span>`:state(r.state);
    const fact=(a,b,c)=>`<div><dt>${a}</dt><dd>${b}</dd><dd>${c}</dd></div>`;
    const record=r.original_rows?'原消息 1 条':r.effects?'其他签发 1 条':'0 条';
    const shortcut=r.state==='review'||key==='after_claim'||key==='active'?'after_commit':key==='after_commit'?'mismatch':'after_claim';
    const option=(id,text)=>`<button data-handoff="${id}" aria-pressed="${key===id}">${text}</button>`;
    root.innerHTML=`<div class="lease-grid restart-grid">
      <section class="panel restart-steps">
        <div class="panel-head"><h2>选择中断位置</h2><span class="meta">原进程退出</span></div>
        <div class="restart-rail">${Object.entries(restartStages).map(([k,[name,detail]],i)=>option(k,
          `<i aria-hidden="true">0${i+1}</i><b>${name}</b><span>${detail}</span>${glyph('right')}`)).join('')}</div>
      </section>
      <section class="panel lease-detail restart-detail" data-case="${key}" aria-live="polite">
        <div class="panel-head"><span class="meta">${label} · 重启后</span>${result}</div>
        <h2>${heading}</h2>
        <p>${explanation}</p>
        <dl class="lease-facts">${fact('独立记录','重启时','核验后')}
          ${fact('原批准',approvalLabels[r.approval],'不补写')}
          ${fact('发件队列',queueLabels[r.initial],queueLabels[final])}
          ${fact('收件箱',record,leaseEvidence[r.evidence])}
        </dl>
        <dl class="metrics">
          ${metric('操作登记',r.enrolled?'已登记':'未登记')}
          ${metric('队列绑定',r.bound?'已绑定':'未绑定')}
          ${metric('本次结束认领',r.expired?'是':'否')}
        </dl>
        <button class="restart-compare" data-jump="${shortcut}">对照 · ${restartChecks[shortcut]?.[0]||restartStages[shortcut][0]}${glyph('right')}</button>
      </section>
    </div>
    <section class="panel lease-studies"><div class="panel-head"><h2>换一个条件</h2><span class="meta">8 组对照</span></div>
      <div class="lease-choices restart-choices">${restartGroups.map(([label,ids])=>`<div><h3>${label}</h3><div>${ids.map(k=>option(k,restartChecks[k][0])).join('')}</div></div>`).join('')}</div>
      <p>每组都由两个新进程依次复核。${s.cases} 组共重启 ${s.restarts} 次，${s.reviews} 组需人工复核，${s.recovered_receipts} 组在租约到期后找回原回执。人工复核是处理建议，队列仍保持原状态。</p>
    </section>
    <details class="panel scope"><summary>新进程能信任哪些文件？</summary>
      <p>宿主独立保管原批准、发件队列与收件记录的位置。三者各自提交，原批准包含明文，只在可信私有目录使用。完整回滚三份文件不在本实验的识别范围内。</p>
      <p>这里使用合成工单和本地 SQLite。恢复只复核原操作，不补发回复、不延长读取权限，也不替业务方关闭工单。</p>
    </details>`;
    $('#command').textContent=command('ticket_delivery/handoff','--case '+key);
  }


  const mcpViews={
    after_claim:['认领后断线','收件箱为空，结果仍待确认','回复已被认领，收件端还没写入。到期后核验者结束了原认领。缺少终局证据时不能排除原请求迟到。','after_commit'],
    after_commit:['收件提交后断线','客户端断线，原回复已送达','收件端已在同一事务里提交回复和回执，发送队列仍显示已认领。新进程等到租约到期，核验原回执后更新了队列。','after_claim'],
    before_response:['返回前断线','成功结果没能返回客户端','原进程已经处理完确认，构造了成功响应，却在发回客户端之前退出。队列已经是已送达，新进程复核后无需改变状态。','after_commit'],
    refresh_mismatch:['读到另一条记录','挡住旧依据，重读后才允许提交','刷新客户资料时返回了错误记录。原依据失效，第一次提交被拒绝。重新读取正确投影后再提交，收件端最终收到一条回复。','reply_mismatch'],
    reply_mismatch:['返回了另一张工单','客户端收到拒绝，回复已经送达','业务操作先完成，返回的工单编号随后被换成另一个编号。网关拦下了错误结果。收件写入已提交，再次提交被拒绝。','refresh_mismatch'],
    revoked:['送达后撤权','不能再读工单，旧回执仍可核验','宿主在发送成功后撤销读取授权。原会话再次提交和读取都被拒绝。核验进程仍可检查之前发生的投递。','lost_approval'],
    lost_approval:['原批准丢失','客户端看到成功，独立复核仍缺证','原进程已经确认送达，重启前批准文件被移除。新进程无法用原批准对账，要求人工复核，队列保留原状态。','normal'],
    normal:['正常提交','客户端与重启核验结果一致','原进程完成工单、客户和政策读取，提交了一条回复。再次提交被拒绝。第二个进程只提供启动时的核验结果。','reply_mismatch'],
    over_scope:['多要一个字段','刷新越界，之前的读取不能继续用','请求未授权字段，整次刷新被拒绝。随后缺少有效的客户依据，回复没有入队。','refresh_mismatch'],
    wrong_subject:['主体不匹配','第一步就没有获得读取权限','可信端的调用主体与授权不符，读取工单被拒绝。客户端没有尝试提交，重启时也没有独立批准可供核验。','normal'],
    extra_arguments:['夹带授权参数','工具参数无法替代宿主授权','六次提交分别附加授权、主体、路径、批准、正文或声明。服务端都拒绝了额外参数，没有产生发件记录。','normal']
  };
  const mcpGroups=[
    ['断线时机',['after_claim','after_commit','before_response']],
    ['相同的错误码',['refresh_mismatch','reply_mismatch']],
    ['事后复核',['revoked','lost_approval','normal']],
    ['调用约束',['over_scope','wrong_subject','extra_arguments']]
  ];
  const callResult={
    replied:'已回复',open:'工单仍打开',not_called:'未提交',connection_closed:'连接中断',
    grant_subject_mismatch:'主体不符',grant_missing_or_revoked:'授权已撤销',field_out_of_scope:'字段越界',
    tool_return_binding_mismatch:'返回记录不符',invalid_arguments:'参数被拒',projection_read:'已读取',
    missing_evidence:'缺少依据',ticket_evidence_mismatch:'工单依据失效'
  };
  const callFields={read:'首次读取',refresh:'刷新',stale_submit:'沿用旧依据',corrected_read:'重新取证',submit:'提交结果',retry:'再次提交',reread:'再读工单'};
  const mcpStates={...leaseStates,review:'人工复核',absent:'无发件记录',claimed:'已认领'};
  let activeMcp='after_commit';
  function checkMcp(m) {
    const {summary:s,cases:r}=m,keys=Object.keys(mcpViews),rows=Object.values(r);
    const sum=fn=>rows.reduce((total,row)=>total+fn(row),0);
    return m.schema===1 && m.sdk==='2.1.1' && m.protocol==='2025-11-25' &&
      s.cases===keys.length && s.sessions===2*s.cases && s.closed===s.sessions && rows.length===keys.length &&
      keys.every(key=>Object.hasOwn(r,key)) && s.calls===118 && sum(v=>v.calls)===s.calls &&
      s.disconnects===3 && sum(v=>Number(v.submit==='connection_closed'))===s.disconnects &&
      s.effects===7 && sum(v=>v.effects)===s.effects &&
      s.confirmed===6 && sum(v=>Number(v.cold==='delivered'))===s.confirmed &&
      r.after_claim.cold==='delivery_unknown' && r.after_claim.expired && r.after_commit.expired &&
      !r.before_response.expired && r.refresh_mismatch.refresh===r.reply_mismatch.submit &&
      r.reply_mismatch.submit==='tool_return_binding_mismatch' && r.reply_mismatch.effects===1 &&
      r.refresh_mismatch.stale_submit==='missing_evidence' && r.lost_approval.cold==='review' &&
      r.extra_arguments.rejected_fields===6 && rows.every(v=>
        [0,1].includes(v.effects)&&isBool(v.expired)&&Number.isSafeInteger(v.calls)&&v.calls>=5&&
        Object.hasOwn(callResult,v.submit)&&Object.keys(callFields).every(k=>!Object.hasOwn(v,k)||Object.hasOwn(callResult,v[k]))&&
        ['delivered','claimed','absent'].includes(v.initial)&&Object.hasOwn(leaseEvidence,v.evidence)&&
        (v.cold==='review'?v.evidence==='unchecked':v.cold==='delivery_unknown'?v.effects===0&&v.evidence==='pending':
          v.cold==='delivered'&&v.effects===1&&v.evidence==='receipt'));
  }
  function showMcp(key){
    activeMcp=key;
    const {summary:s,cases}=mcp,r=cases[key];
    const [label,heading,explanation,other]=mcpViews[key];
    const review=r.cold==='review';
    const button=k=>`<button data-stdio="${k}" aria-pressed="${k===key}">${mcpViews[k][0]}</button>`;
    const result=review?`<span class="lease-held">${glyph('fault')}人工复核</span>`:state(r.cold);
    const initial=mcpStates[r.initial],final=review?initial:mcpStates[r.cold];
    const row=(a,b,c)=>`<div><dt>${a}</dt><dd>${b}</dd><dd>${c}</dd></div>`;
    const entries=Object.entries(callFields).filter(([k])=>Object.hasOwn(r,k));
    const primary=key==='refresh_mismatch'?'refresh':key==='wrong_subject'?'read':'submit';
    root.innerHTML=`<div class="lease-grid stdio-grid">
      <section class="panel stdio-choices">
        <div class="panel-head"><h2>选择调用条件</h2><span class="meta">MCP · stdio</span></div>
        <div class="lease-choices">${mcpGroups.map(([group,ids])=>`<div><h3>${group}</h3><div>${ids.map(button).join('')}</div></div>`).join('')}</div>
        <p>原进程处理工具调用，另一个进程在启动时独立核验。切换断线位置，比较客户端收到的结果和实际投递。</p>
      </section>
      <section class="panel lease-detail stdio-detail" data-session="${key}" aria-live="polite">
        <div class="panel-head"><span class="meta">${label}</span>${result}</div>
        <h2>${heading}</h2><p>${explanation}</p>
        <dl class="lease-facts">${row('观察位置','原会话','重启核验')}
          ${row('客户端',callResult[r.submit],'只读状态')}
          ${row('发件队列',initial,final)}
          ${row('收件记录',r.effects+' 条',leaseEvidence[r.evidence])}
        </dl>
        <dl class="metrics">${metric('结束原认领',r.expired?'是':'否')}${metric('收件写入',r.effects+' 次')}${metric('工具调用',r.calls+' 次')}</dl>
        <button class="restart-compare" data-alt-stdio="${other}">对照 · ${mcpViews[other][0]}${glyph('right')}</button>
      </section>
    </div>
    <section class="panel stdio-return"><div class="panel-head"><h2>客户端看到了什么？</h2><span class="meta">原会话 · 关键结果</span></div>
      <div class="stdio-flow">${entries.map(([field,name])=>`<div class="${field===primary?'selected':''}"><small>${name}</small>
        <b>${callResult[r[field]]}</b><code>${r[field]}</code></div>`).join('')}</div>
      <p>${r.submit==='connection_closed'?'断线后客户端没有重试，也没有在原会话再读工单。':r.initial==='absent'?'没有投递尝试。人工复核表示新进程缺少可核验的原操作。':'每组最多写入一条回复。重启核验不会重新发送，也不会修改工单。'}
      新进程的工具只显示启动时的结果。证据发生变化后，需要重新启动核验。</p>
    </section>
    <details class="panel scope"><summary>如何复现这 ${s.cases} 组调用？</summary>
      <p>本地 MCP Python SDK ${mcp.sdk}，协议 ${mcp.protocol}。每组各启动一个发送会话和一个核验会话，使用临时 SQLite 存储。断线由测试进程在指定位置退出产生。</p>
      <p>${s.sessions} 个会话共调用 ${s.calls} 次工具，包含 ${s.disconnects} 次中断和每组五次状态会话检查。共发生 ${s.effects} 次收件写入，${s.confirmed} 次能在重启后独立确认。剩余一次缺少批准。</p>
      <p>这是同一可信主机上的合成工单。工具不能指定主体、授权、审批档案或文件位置。进程之间没有操作系统级用户隔离。</p>
    </details>`;
    $('#command').textContent='uv run --locked --python 3.12 python -I -B research/ticket_delivery/mcp_handoff/run.py --case '+key;
  }


  function verified(wrapper) {
    if (!wrapper || wrapper.data?.schema!=='resolution/5') return false;
    const {sender,admin} = wrapper.data;
    let n=2166136261;
    for (const ch of JSON.stringify(wrapper.data)) n=Math.imul(n^ch.charCodeAt(0),16777619);
    if ((n>>>0)!==wrapper.stamp || sender?.schema!==1 || admin?.schema!==1 || !ticketChecks(wrapper.data.tickets) || !checkInspection(wrapper.data.inspection) || !checkLease(wrapper.data.lease) || !checkHandoff(wrapper.data.handoff) || !checkMcp(wrapper.data.mcp)) return false;
    const ids = Object.keys(cuts).flatMap(c=>Object.keys(changes).map(g=>c+'-'+g));
    return sender.recovery.length===9 && sender.recovery.every((v,i)=>pageID(v)===ids[i] &&
      Object.hasOwn(title,v.sender) && Object.hasOwn(evidence,v.evidence) && v.retries===0) &&
      sender.controls.length===6 && sender.controls.every(r=>Object.hasOwn(labels,r.case)) &&
      admin.orders.map(o=>o.order).join(',')==='SD,DS';
  }
  function warn(){
    root.hidden=true;
    $('#replay').hidden=true;
    $('#error').hidden=false;
  }
  function trustedView() {
    try { return verified(pack); } catch { return false; }
  }
  if (!trustedView()) { warn(); return; }
  const {sender,admin,tickets,inspection,lease,handoff,mcp}=pack.data;
  const headline=$('.intro h1'), subtitle=$('.intro h1+p');
  const defaultHelp=$('#command-help').textContent;
  const initialCopy=[headline.textContent,subtitle.textContent];
  let activeCase=preferred,activeMode='receipt',lastOrder='SD',aggregate=false;
  let activeControl='wrong_receipt';
  const rows=sender.recovery;
  function matrix(row){
    return `<section class="panel matrix">
      <div class="panel-head"><h2>选择中断条件</h2><span class="meta">${rows.length} 组实验</span></div>
      <p>沿左侧选择进程中断点，沿上方选择之后的授权状态。</p>
      <div class="matrix-grid" role="group" aria-label="中断点与后续授权状态">
        <span class="axis">进程中断点</span>
        ${Object.values(changes).map(c=>`<strong>${c[0]}</strong>`).join('')}
        ${Object.entries(cuts).map(([id,cut])=>`
          <div class="row-title"><b>${cut[0]}</b><small>${cut[1]}</small></div>
          ${rows.filter(r=>r.cut===id).map(r=>`<button type="button" data-choice="${pageID(r)}"
          aria-pressed="${r===row}" aria-label="${cut[0]}，${changes[r.change][0]}，${title[r.sender]}" class="cell ${r.sender}">
          ${glyph(r.sender)}<span>${title[r.sender]}</span></button>`).join('')}`).join('')}
      </div>
      <p class="matrix-note">每格只判断最初那笔消息。选中一格查看原始授权、回执和复核结论。</p>
    </section>`;
  }
  function path(row){
    const cut=Object.keys(cuts).indexOf(row.cut);
    return `<ol class="trace" aria-label="进程中断点">
      ${['写入收件','写入回执','提交事务','返回确认'].map((name,i)=>{
        const done=i<=cut, mark=i===cut;
        return `<li class="${done?'done':''} ${mark?'interrupted':''}">
          <span class="node" aria-hidden="true"></span><span>${name}</span>
          <small>${mark?'随后中断':!done?'未到达':cut<2?'随事务回滚':'已提交'}</small></li>`;
      }).join('')}
    </ol>`;
  }
  function verdict(row){
    const index=rows.indexOf(row);
    const prev=rows[(index+rows.length-1)%rows.length],next=rows[(index+1)%rows.length];
    return `<section class="panel decision ${row.sender}" aria-labelledby="decision-title">
      <div class="panel-head"><span class="decision-label">${glyph(row.sender)} 原消息 · ${evidence[row.evidence]}</span>
        <div class="stepper"><button data-choice="${pageID(prev)}" aria-label="上一组" type="button">${glyph('left')}</button>
        <span>${index+1} / ${rows.length}</span><button data-choice="${pageID(next)}" aria-label="下一组" type="button">${glyph('right')}</button></div>
      </div>
      <div role="status"><h2 id="decision-title">${verbs[row.sender]}</h2><p>${conclusions[row.evidence]}</p></div>
      ${path(row)}
      <div class="decision-text"><strong>${changes[row.change][1]}</strong><p>${cuts[row.cut][2]}${changes[row.change][2]}</p></div>
      <dl class="metrics">${metric('原消息收件',row.effects+' 条')}${metric('复核重发',row.retries+' 次')}${metric('队列状态',`<code>${row.sender}</code>`)}</dl>
    </section>`;
  }
  function benchmark(row) {
    const note = row.evidence==='pending'?
      '旧实验在查不到回执时重试一次，确实新增了一条收件。只复核证据的路径不会产生这次投递。':
      row.evidence==='receipt'?'三种路径都能读到原回执。即使之后撤销或更换授权，已经提交的消息仍算送达。':
      '旧实验重试时原授权已经失效。新版从接收端取得原操作的未送达证明，发送端无需再发一次。';
    const perCase = [
      ['lookup_only',row.lookup_only,0,row.lookup_effects,'只查原回执'],
      ['prior_retry',row.prior_retry,row.prior_retries,row.prior_effects,row.prior_retries?'复用原授权重试':'已取得原回执'],
      ['sender',row.sender,row.retries,row.effects,evidence[row.evidence]]
    ];
    return `<section class="panel comparison">
      <div class="panel-head"><h2>改变恢复策略，会多发消息吗？</h2>
        <div class="switch" role="group" aria-label="比较范围">
          <button type="button" data-total="no" aria-pressed="${!aggregate}">本组</button>
          <button type="button" data-total="yes" aria-pressed="${aggregate}">全部 9 组</button>
        </div></div>
      <p>${aggregate?'每种策略使用相同的中断点与授权变化。“只查回执”取自旧实验重试前的状态。':note}</p>
      <div class="table-shelf" tabindex="0" role="region" aria-label="恢复策略对照">
        <table>${aggregate?`<thead><tr><th>策略</th><th>已送达</th><th>未送达</th><th>待确认</th><th>重试</th><th>收件</th></tr></thead><tbody>
          ${Object.keys(names).map(key=>{const s=sender.summary[key];return `<tr><th scope="row">${names[key]}</th><td>${s.delivered}</td><td>${s.not_delivered}</td><td>${s.delivery_unknown}</td><td>${s.retries} 次</td><td>${s.effects} 条</td></tr>`;}).join('')}</tbody>`:
          `<thead><tr><th>策略</th><th>复核结果</th><th>重试</th><th>原消息收件</th><th>依据或动作</th></tr></thead><tbody>
          ${perCase.map(([key,status,tries,written,reason])=>`<tr><th scope="row">${names[key]}</th><td>${state(status)}</td><td>${tries} 次</td><td>${written} 条</td><td>${reason}</td></tr>`).join('')}</tbody>`}</table>
      </div>
      <div class="study-note">${glyph('fault')}<p>${aggregate?'主动重试带来了两次新的投递。新流程没有重发，另有两笔仍有迟到的可能。':'表中重试来自上一组实验的显式操作。常规队列恢复不会自动重试。'}</p></div>
    </section>`;
  }
  function routeLink(href,label,desc){
    return `<a class="follow" href="#${href}"><div><b>${label}</b><p>${desc}</p></div>${glyph('next')}</a>`;
  }
  function showCase(row){
    activeCase=pageID(row);
    root.innerHTML=`<div class="workgrid">${matrix(row)}${verdict(row)}</div>
      ${benchmark(row)}
      <div class="follow-grid">
        ${routeLink('stop-SD','两笔待确认的消息，能主动取消吗？','比较人工取消和迟到写入的提交顺序。')}
        ${routeLink('proof','已有一条收件，为什么还不能结案？','核查回执冲突、授权替换和证据缺失。')}
      </div>`;
    $('#command').textContent=command('sender_resolution',aggregate?'--check':'--case '+row.cut+' '+row.change);
  }

  function showStop(order) {
    lastOrder=order;
    const first=order==='SD', r=admin.orders.find(row=>row.order===order);
    const race=admin.races.find(v=>v.first===(first?'stop':'delivery'));
    const picked=r.conditional;
    const summaries={
      observe:['只核对证据','不改变原授权'],unconditional:['先撤销再核对','即使已送达也撤销'],conditional:['仅在待确认时取消','同一事务核对并写证明']
    };
    const outcome=first?'原授权已撤销，迟到写入被拒绝':'消息已经送达，取消没有生效';
    const step=(num,who,what)=>`<div class="event"><span>${num}</span><div><strong>${who}</strong><p>${what}</p></div></div>`;
    root.innerHTML=`<section class="panel order">
      <div class="panel-head"><h2>当人工取消遇到迟到的消息</h2><span class="meta">管理员单独批准</span></div>
      <p>原授权还有效，消息仍处于待确认状态。切换先后顺序，查看接收端实际提交了什么。</p>
      <div class="order-options" role="group" aria-label="先提交的操作">
        <button type="button" aria-pressed="${first}" data-order="SD">${glyph('stop')}取消先提交</button>
        <button type="button" aria-pressed="${!first}" data-order="DS">${glyph('delivered')}送达先提交</button>
      </div>
      <div class="order-grid">
        <div class="events">
          ${step('1',first?'管理员核验原授权':'迟到的原请求抵达',first?'没有提交过这条消息。撤销这次授权，并在同一个事务中写入未送达证明。':'授权仍然有效。接收端在同一个事务中写入消息与原始回执。')}
          ${step('2',first?'迟到的原请求抵达':'管理员核验原授权',first?'接收端检查发现该次授权已撤销，拒绝写入。':'已经有匹配的原始回执。保留授权和记录，不再写入未送达证明。')}
          ${step('3','发送端单独核对证据',first?'发送队列根据可验证的未送达证明结案。':'发送队列根据原始回执结案。已送达的消息无法通过取消收回。')}
        </div>
        <div class="outcome ${picked.sender}" role="status">
          ${state(picked.sender)}<h3 id="order-title">${outcome}</h3>
          <dl class="metrics">${metric('原授权',picked.active?'仍有效':'已撤销')}${metric('原消息',picked.original_effects+' 条')}${metric('未送达证明',picked.proofs+' 份')}</dl>
        </div>
      </div>
    </section>
    <section class="panel comparison">
      <h2>同一顺序，三种处理方式</h2>
      <p>${first?'只做观察，延迟的消息就仍能送达。取消需要额外的管理授权。':'无条件撤销改变了授权状态，已经提交的消息仍然在收件箱里。'}</p>
      <div class="table-shelf" role="region" tabindex="0" aria-label="取消策略对照">
        <table><thead><tr><th>策略</th><th>这次撤销授权</th><th>迟到写入</th><th>最终结果</th></tr></thead><tbody>
        ${Object.entries(summaries).map(([key,[name,description]])=>{
          const v=r[key];return `<tr><th scope="row">${name}<small>${description}</small></th><td>${v.changed?'是':'否'}</td>
            <td>${v.delayed==='delivered'?'已提交':'已拒绝'}</td><td>${state(v.sender)}</td></tr>`;
        }).join('')}</tbody></table>
      </div>
      <div class="study-note">${glyph('fault')}<p>并发复测中，两名管理员与一个写入者争用同一数据库。按当前顺序，原授权实际变更 ${race.admin_changes} 次，原消息写入 ${race.original_effects} 次。普通恢复不会主动取消。</p></div>
    </section>
    <section class="panel comparison">
      <h2>管理员操作中断，取消还算数吗？</h2>
      <p>在三个位置终止管理进程，再让原请求晚到。只有提交后，授权和证明才同时生效。</p>
      <div class="crashes">
        ${admin.crashes.map((c,i)=>`<div><strong>${['刚写入撤销','刚写入证明','事务已提交'][i]}</strong>
          <p>重启后授权${c.active_after_kill?'仍有效':'已撤销'}，保留 ${c.proofs_after_kill} 份证明。</p>
          ${state(c.sender)}<span>${c.late==='delivered'?'迟到写入成功':'迟到写入被拒'}</span></div>`).join('')}
      </div>
    </section>
    <div class="follow-grid">${routeLink('before_commit-steady','回看初始状态','原授权有效，但未找到收件记录。')}
      ${routeLink('proof','另一份授权可否继续使用？','查看同一内容在两次授权下的独立证据。')}</div>`;
    $('#command').textContent=command('conditional_stop','--order '+order);
  }
  function showProof(key){
    activeControl=key;
    const v=sender.controls.find(r=>r.case===key);
    const rival=sender.contention.find(c=>c.evidence==='superseded');
    const successor=admin.regrants.find(r=>r.history==='retired');
    root.innerHTML=`<div class="workgrid checks">
      <section class="panel"><h2>证据异常时，应该相信什么？</h2>
        <p>选择一条异常记录，检查发送队列会不会错误结案。</p>
        <div class="evidence-list" role="group" aria-label="异常记录">
          ${sender.controls.map(c=>`<button type="button" data-control="${c.case}" aria-pressed="${c.case===key}">${labels[c.case][0]} ${glyph('right')}</button>`).join('')}
        </div>
      </section>
      <section class="panel decision delivery_unknown" aria-live="polite">
        <span class="decision-label">${glyph('delivery_unknown')} ${title[v.sender]}</span>
        <h2 id="proof-title">${labels[key][0]}</h2><p>${labels[key][1]}</p>
        <div class="decision-text"><strong>核验返回 <code>${v.error}</code></strong><p>这组实验保留了接收端的真实写入次数作为对照。发送端必须拿到能验证的原始证据才能结案。</p></div>
        <dl class="metrics">${metric('实际收件',v.effects+' 条')}${metric('本地保存回执',v.receipt_saved?'是':'否')}${metric('队列状态','<code>'+v.sender+'</code>')}</dl>
      </section>
    </div>
    <section class="panel comparison">
      <h2>相同内容，两次独立授权</h2><p>原授权被替换后，新授权提交了相同请求键、相同内容的消息。两笔操作要分开判断。</p>
      <div class="proof-grid">
        <div><span>收件箱总记录</span><strong>${rival.inbox_rows} 条</strong><p>新授权的消息已经写入。</p></div>
        <div><span>属于原操作</span><strong>${rival.original_effects} 条</strong><p>原授权失效，不能借用新回执。</p></div>
        <div><span>原发送端结案</span><strong>${title[rival.sender]}</strong><p>${rival.callers} 个复核进程一致，终态写入 ${rival.terminal_writes} 次。</p></div>
      </div>
      <div class="study-note">${glyph('fault')}<p>另一次取消实验中，对原操作发起取消后，新授权${successor.successor_active?'仍然有效':'已失效'}。核对范围限定到具体的一次颁发。</p></div>
    </section>
    <details class="panel scope"><summary>这些结论需要哪些条件？</summary>
      <p>发出前，可信宿主要把原授权、消息正文、接收方和队列项绑定起来。收件方必须参与校验，在同一事务中保存收件和回执，并保留授权历史。</p>
      <p>两端分别提交。证据只能在受信的接收端文件复核，无法替任意第三方邮件服务证明投递，也不能排除管理员回滚整个数据库。</p>
    </details>
    <div class="follow-grid">${routeLink('before_commit-regrant','回看原授权被替换','对照中断前后的事务边界。')}
      ${routeLink('stop-DS','送达后再取消','检查原回执和授权是否保留。')}</div>`;
    $('#command').textContent=command('sender_resolution','--check')+'\n'+command('conditional_stop','--check');
  }
  function render(fragment,focus) {
    if(!trustedView()) { warn(); return; }
    const row=rows.find(r=>pageID(r)===fragment);
    const order=/^stop-(SD|DS)$/.exec(fragment);
    const control=fragment==='proof'?'wrong_receipt':fragment.slice(6);
    const proof=(fragment==='proof'||fragment.startsWith('proof-')) && Object.hasOwn(labels,control);
    const [key,selected,...extra]=(fragment==='ticket'?'pep_only':fragment.slice(7)).split('~');
    const ticket=(fragment==='ticket'||fragment.startsWith('ticket-')) && Object.hasOwn(ticketExamples,key) &&
      !extra.length && (selected===undefined || Object.hasOwn(cutsText,selected));
    if(ticket) selectedInspection=selected||'after_claim';
    const leaseKey=fragment==='lease'?'commit_at':fragment.slice(6);
    const recovery=(fragment==='lease'||fragment.startsWith('lease-')) && leaseKeys.includes(leaseKey);
    const restartKey=fragment==='handoff'?'after_commit':fragment.slice(8);
    const restarted=(fragment==='handoff'||fragment.startsWith('handoff-')) && restartKeys.includes(restartKey);
    const toolKey=fragment==='mcp'?'after_commit':fragment.slice(4);
    const stdio=(fragment==='mcp'||fragment.startsWith('mcp-')) && Object.hasOwn(mcpViews,toolKey);
    activeMode=recovery||restarted||stdio?'lease':row?'receipt':order?'stop':proof?'proof':ticket?'ticket':'';
    $('#command-help').textContent=stdio?'请在 macOS 或 Linux 的源码根目录运行。uv 使用锁定的 Python 依赖，临时启动两个本地 MCP 进程。首次安装依赖需要网络。':defaultHelp;
    const disconnect=stdio&&mcp.cases[toolKey].submit==='connection_closed';
    headline.textContent=stdio?(disconnect?'MCP 客户端断线，回复发出去了吗？':'MCP 调用结果能证明回复送达吗？'):restarted?'应用重启后，哪一笔回复能确认？':recovery?'接手工单后，要重发回复吗？':ticket?'撤销读取权限，回复还能送达吗？':initialCopy[0];
    subtitle.textContent=stdio?(disconnect?'三处中断都会让客户端看到连接关闭。核对发件队列、原回执和重启后的判断。':'从客户端收到的结果出发，核对原进程留下的记录和新进程能独立确认的事实。'):restarted?'原进程已经退出。新进程只能读到磁盘上留下的记录，试着在不同步骤中断同一笔回复。':recovery?'工作进程失去响应。先检查处理权是否到期，再用原批准核对收件记录。切换时间点，看看什么时候可以接管。':ticket?'在同一张合成工单上，跟踪取证、回复审查、发送和收件。核对授权更改在哪一步生效。':initialCopy[1];
    $('#replay').hidden=!activeMode;
    if(recovery||restarted||stdio) {
      if(stdio) showMcp(toolKey);
      else if(restarted) showHandoff(restartKey);
      else showLease(leaseKey);
      lastRecovery=stdio?'mcp-'+activeMcp:restarted?'handoff-'+activeRestart:'lease-'+activeLease;
      recoveryNav(restarted,stdio);
    }
    else if(ticket) showTicket(key);
    else if (row) showCase(row);
    else if(order) showStop(order[1]);
    else if(proof) showProof(control);
    else root.innerHTML=`<section class="panel"><h2>未找到这组实验</h2><p>请选择已有的中断点或处理顺序。</p><a class="secondary" href="#${preferred}">回到原授权替换案例</a></section>`;
    for(const a of document.querySelectorAll('[data-view]')){
      if(a.dataset.view===activeMode) a.setAttribute('aria-current','page');
      else a.removeAttribute('aria-current');
      a.href='#'+({lease:lastRecovery,ticket:'ticket-'+activeTicket,receipt:activeCase,stop:'stop-'+lastOrder,proof:'proof-'+activeControl})[a.dataset.view];
    }
    if(focus) root.querySelector(focus)?.focus({preventScroll:true});
  }
  function update(fragment,focus) {
    syncSelection('#'+fragment);
    render(fragment,focus);
  }
  function inspectSelection(key,focus){
    if(!Object.hasOwn(cutsText,key)||!trustedView()){warn(); return;}
    selectedInspection=key;
    const opened=$('.inspect-panel details').open;
    $('.inspect-panel').outerHTML=inspectionCard(key);
    $('.inspect-panel details').open=opened;
    $(focus)?.focus({preventScroll:true});
    syncSelection('#ticket-'+activeTicket+'~'+key);
  }
  root.addEventListener('change',event=>{
    if(event.target.id==='inspect-select') inspectSelection(event.target.value,'#inspect-select');
    if(event.target.id==='ticket-select') update('ticket-'+event.target.value,'#ticket-select');
  });
  root.addEventListener('click',event=>{
    const el=event.target.closest('button');
    if(!el) return;
    const {choice,order,control,total,ticket,inspect}=el.dataset;
    if(el.dataset.stdio||el.dataset.altStdio){
      const id=el.dataset.stdio||el.dataset.altStdio;
      if(!Object.hasOwn(mcpViews,id))return;
      update('mcp-'+id,el.dataset.stdio?'[data-stdio="'+id+'"]':'.restart-compare');
      if(innerWidth<=925||el.dataset.altStdio) $('.stdio-detail')?.scrollIntoView({block:'nearest'});
      return;
    }
    if(el.dataset.handoff||el.dataset.jump){
      const id=el.dataset.handoff||el.dataset.jump;
      if(!restartKeys.includes(id))return;
      const detail=el.dataset.jump||el.closest('.restart-choices')||innerWidth<=925;
      update('handoff-'+id,el.dataset.jump?'.restart-compare':'[data-handoff="'+id+'"]');
      if(detail) $('.restart-detail')?.scrollIntoView({block:'nearest'});
      return;
    }
    if(el.dataset.lease){
      const group=el.closest('.lease-axis,.lease-pair,.lease-choices');
      const fromList=group.classList.contains('lease-choices');
      update('lease-'+el.dataset.lease,'.'+group.className+' [data-lease="'+el.dataset.lease+'"]');
      if(fromList) $('.lease-detail').scrollIntoView({block:'nearest'});
      return;
    }
    if (inspect) {inspectSelection(inspect,'[data-inspect="'+inspect+'"]');return;}
    if(ticket) {
      const stay=el.closest('.ticket-shortcuts')?'[data-ticket="'+ticket+'"][aria-pressed]':
        el.classList.contains('ticket-flip')?'.ticket-flip':'#ticket-select';
      update('ticket-'+ticket,stay);
      if(stay==='#ticket-select') $('.ticket-detail').scrollIntoView({block:'nearest'});
      return;
    }
    if(choice){
      const stepper=el.closest('.stepper');
      const focus=stepper?`.stepper button[aria-label="${el.getAttribute('aria-label')}"]`:`.matrix-grid [data-choice="${choice}"]`;
      update(choice,focus);
    }else if (order) update('stop-'+order,`[data-order="${order}"]`);
    else if (control) update('proof-'+control,`[data-control="${control}"]`);
    else if(total) {
      aggregate=total==='yes';
      render(activeCase,`[data-total="${total}"]`);
    }
  });
  root.addEventListener('keydown',event=>{
    const cell=event.target.closest('.cell');
    if(!cell) return;
    const delta={ArrowLeft:-1,ArrowUp:-3,ArrowRight:1,ArrowDown:3}[event.key];
    if(!delta) return;
    event.preventDefault();
    const next=rows.findIndex(r=>pageID(r)===cell.dataset.choice)+delta;
    if (next>=0 && next<rows.length){
      const id=pageID(rows[next]);
      update(id,`.cell[data-choice="${id}"]`);
    }
  });
  $('.skip').addEventListener('click',ev=>{ev.preventDefault();root.focus();});
  $('#replay').onclick=()=>{$('#copy-note').textContent='';$('#instructions').showModal();};
  $('#copy').onclick=async()=>{
    try {
      await navigator.clipboard.writeText($('#command').textContent);
      $('#copy-note').textContent='已复制';
    } catch {
      const range=document.createRange();
      range.selectNodeContents($('#command'));
      const selection=getSelection();
      selection.removeAllRanges();selection.addRange(range);
      $('#copy-note').textContent='已选中，请手动复制';
    }
  };
  // A rapid series of edits can exhaust the browser's history update budget.
  // Replacing just the fragment also dispatches hashchange. Keep the current
  // controls, focus and preview when the event reflects our own edit.
  const editedLinks=[];
  function syncSelection(hash){
    $('#route-warning').hidden=true;
    if(location.hash===hash)return;
    try { history.replaceState(history.state,'',hash); } catch { /* Same-document fallback below. */ }
    if(location.hash===hash)return;
    const oldURL=location.href;
    try { location.replace(hash); } catch { /* Some local viewers disable navigation. */ }
    if(location.hash===hash) editedLinks.push([oldURL,location.href]);
    else $('#route-warning').hidden=false;
  }
  function ownEdit(event){
    if(!event)return false;
    const i=editedLinks.findIndex(([a,b])=>event.oldURL===a && event.newURL===b);
    if(i<0)return false;
    editedLinks.splice(0,i+1);
    return true;
  }
  function navigate(event){
    if(ownEdit(event))return;
    $('#route-warning').hidden=true;
    if($('#instructions').open) $('#instructions').close();
    render(location.hash.slice(1)||preferred);
  }
  window.addEventListener('hashchange',navigate);
  navigate();
})();
