(() => {
  'use strict';
  const $ = s => document.querySelector(s);
  const data = globalThis.EXPENSE_REPLAY;
  const modes = [
    ['relabel','沿用请求标签','缓存键缺少租户，回调把请求里的租户填入返回记录。'],
    ['reject','核对实际来源','共用同一个缓存。宿主保存真实条目，发现来源不符就拦截。'],
    ['partition','分租户缓存','缓存键包含租户、数据集、单号、用途和字段。交付前再核对实际来源。'],
    ['unobserved','缺少取数证据','分租户缓存仍然生效。本次测试刻意不向检查器提供行标识。']
  ];
  const routes = {
    cross:['north','south'], reverse:['south','north'], same:['north','north'],
    limited:['north','limited','south'], revoked:['north','revoked'], extra:['south','extra']
  };
  const names = {north:'北区',south:'南区'};
  const tenants = {north:'north',south:'south',limited:'north',revoked:'north',extra:'south'};
  const marks = {pass:'通过',fail:'失败',review:'复核'};
  const controls = $('#builds');
  let current='relabel', route='cross';

  const groupings=[
    ['撤权时序','split_check','revoke_first','commit_first','rotate_first'],
    ['权限范围','wrong_recipient','read_only','wrong_selection','extra_field'],
    ['缓存与原表','warm_hit','warm_changed'],
    ['重试与确认','lost_confirmation','rolled_back','conflicting_retry','concurrent_retry']
  ];
  const experiments={
    split_check:['分两步复查与写入','先撤权，收件箱仍然多了一行','最后一次授权检查已经返回。写入前，另一个连接完成了撤权。两步分开执行，旧的检查结果仍被用于写入。','revoke_first'],
    revoke_first:['撤权先提交','记录已经选出，交付仍被拦下','原授权在选中记录后被撤销。交付端拿到写锁后再核对，原批准已经失效，没有把单据写进收件箱。','split_check'],
    commit_first:['交付先拿到写锁','交付先完成，撤权随后生效','另一连接在交付期间尝试撤权，遇到 SQLITE_BUSY。重试后撤权成功。再次交付被拒，已经写入的一行仍然存在。','revoke_first'],
    rotate_first:['范围相同，换发授权','新授权不能接替原批准','两次授权允许相同的字段。版本已变更，旧操作必须停下。继续交付需要绑定新的批准。','revoke_first'],
    wrong_recipient:['接收人不在范围内','没有向其他收件人投递','收件人由宿主确定。请求指向授权范围以外的收件箱，在调用选择器之前就被拒绝。','read_only'],
    read_only:['只有读取权','能看报销单，还不能转交','原批准包含 read_record，未包含 deliver_record。系统在取数前停止。','wrong_recipient'],
    wrong_selection:['命中其他租户的缓存','同价错单被宿主识别','预热留下了另一租户的记录。选择器返回该条目，记录来源与本次租户不符，交付没有进入写入阶段。','warm_hit'],
    extra_field:['多要一个备注字段','字段范围不足，未读取业务行','原批准只允许状态和金额。请求中还包含备注，整次读取被拒绝，不回传部分值。','read_only'],
    warm_hit:['命中有效缓存','命中缓存，交付时再查一次原表','选择阶段没有执行取数 SQL。事务内复读了原始行，核对字段和授权后再提交。','warm_changed'],
    warm_changed:['缓存后状态变更','单号没变，缓存里的状态已过期','选中的缓存仍为已入账。独立连接已将原表改为已结算。交付时发现两次读取不一致，未把旧状态发出。','warm_hit'],
    lost_confirmation:['提交后丢失确认','没有收到确认，第一次其实已写入','第一次提交成功，返回确认前发生错误。独立查库已看到一行。沿用相同操作键重试，确认已有记录，未重复写入。','rolled_back'],
    rolled_back:['写入后回滚','同样缺少确认，第一次却没有写入','本地对照让首次写入的收件人发生偏差。读回检查发现不一致并回滚。独立查库为零行。修正后沿用原键重试，只写入一行。','lost_confirmation'],
    conflicting_retry:['同一操作键，改了字段','操作键相同，请求内容却不同','第一次投递了金额和状态。第二次只要求状态。系统保留原有记录，拒绝将不同内容算作同一次交付。','lost_confirmation'],
    concurrent_retry:['两个线程同时重试','两个请求，一条收件记录','两个线程各自选中同一条记录，等待对方就绪后提交。一个首次写入，一个确认已有记录。只在两者结束后查库一次。','conflicting_retry']
  };
  const labels={
    committed:'首次写入',approval_inactive:'原批准失效',recipient_out_of_scope:'收件人不符',
    delivery_not_granted:'未授予交付权',tool_return_binding_mismatch:'返回来源不符',field_out_of_scope:'字段越界',
    projection_changed:'数据已变化',unconfirmed:'缺少确认',already_committed:'已存在',operation_conflict:'操作键冲突'
  };
  const actions={inbox:'写入收件箱',rotate:'授权换版',edit:'原表状态变更',revoke:'撤销授权'};
  const isDelivery=key=>Object.hasOwn(experiments,key);
  const deliveryUrl=key=>'#delivery/'+key;
  function showPage(delivery){
    $('#read-only').hidden=delivery;
    $('#inbox').hidden=!delivery;
    $('#method').hidden=delivery;
    $('#delivery-method').hidden=!delivery;
    const target=delivery?'delivery-method':'method';
    $('.secondary').setAttribute('aria-controls',target);
    for(const a of document.querySelectorAll('.receipt-tabs a')){
      if(a.id===(delivery?'tab-delivery':'tab-read'))a.setAttribute('aria-current','page');
      else a.removeAttribute('aria-current');
    }
    $('.intro h1').textContent=delivery?'获准读取后，还能拦住交付吗？':'金额相同，取到的是谁的单据？';
    $('#read-intro').textContent=delivery?'南区把 R17 交给复核岗。用独立的 SQLite 连接核对撤权与写入的先后顺序。':
      '北区和南区是两个独立租户。各有一张 R17，都是 4,200 元，状态都是已入账。';
    $('#read-label').textContent=delivery?'交付前复查':'跨租户读取';
    document.title=delivery?'交付前复查 · 智御 AgentShield':'费用查询 · 智御 AgentShield';
    $('footer a').textContent=delivery?'返回交付核对 ↑':'返回取数核对 ↑';
  }
  function deliver(key){
    warn('');showPage(true);
    const [name,title,note,peer]=experiments[key], row=data.delivery.cases[key];
    $('#tab-delivery').href=deliveryUrl(key);
    $('#delivery-case').value=key;
    const threads=key==='concurrent_retry', bad=key==='split_check';
    const tone=bad?'fail':row.rows.at(-1)===0?'hold':'pass';
    const result=bad?'撤权后写入':row.rows.at(-1)===0?'未写入':'仅一行';
    const changes=row.order.length?row.order.map((step,i)=>`<li data-write="${step}"><b>${i+1}</b><span>${actions[step]}</span></li>`).join(''):
      '<li><b>–</b><span>没有提交变更</span></li>';
    const writes=row.rows.map(n=>`<b>${n} 行</b>`).join('<span aria-hidden="true">→</span>');
    const receipts=row.outcomes.map((verdict,i)=>`<li data-result="${verdict}">
      <span>${threads?'并发返回':i?'再次请求':'首次请求'}</span><b>${labels[verdict]}</b><code>${verdict}</code></li>`).join('');
    const lines=[['选择记录',row.selects.selection],['核对原表',row.selects.current],['读取授权',row.selects.grant],['核对收件',row.selects.inbox]];
    const selection=row.selections?'执行 '+row.selections+' 次选择':'未调用选择器';
    $('#delivery-result').className='delivery-result '+tone;
    $('#delivery-result').innerHTML=`<div class="delivery-explain">
        <span class="delivery-tone">${result}</span><h3>${title}</h3><p>${note}</p>
        <a href="${deliveryUrl(peer)}">对照查看 · ${experiments[peer][0]} →</a>
      </div><div class="delivery-trace">
        <h3>数据库实际提交顺序</h3><ol class="delivery-order">${changes}</ol>
        <div class="delivery-balance"><span>${threads?'两次结束后查库':'每次请求后查库'}</span>${writes}</div>
        <ul class="delivery-returns">${receipts}</ul>
        ${threads?'<p class="hint">两个返回值按名称排列，不代表线程完成顺序。</p>':''}
      </div>`;
    $('#delivery-query').innerHTML=lines.map(([label,n])=>`<div><dt>${label}</dt><dd>${n}</dd></div>`).join('');
    $('#delivery-remark').textContent=selection+'。'+(row.warmup?'预热时另有 '+row.warmup+' 次业务读取。':'本次没有预热。')+
      '查询数合计本场景的所有尝试，仅统计交付代码执行的 SELECT，不含独立验收。';
    $('#delivery-cli').textContent='python3.12 -ISB examples/record_read/delivery/run.py --case '+key;
    for(const link of document.querySelectorAll('#delivery-groups a')){
      const group=groupings.find(g=>g[1]===link.dataset.start);
      if(group.includes(key))link.setAttribute('aria-current','page');
      else link.removeAttribute('aria-current');
    }
    $('#inbox').dataset.case=key;
    $('#delivery-heading').textContent=key==='split_check'?'失败对照 · '+name:name;
  }

  function matchesFixture(){
    if (data?.schema !== 'expense-view/2') return false;
    // A version check for mismatched static assets. This is not an authenticity check.
    let stamp = 2166136261;
    for (const c of JSON.stringify(data)) stamp = Math.imul(stamp ^ c.charCodeAt(0), 16777619) >>> 0;
    if (stamp !== 937786334 || Object.keys(data.delivery.cases).length!==14) return false;
    if(!Object.keys(experiments).every(id=>data.delivery.cases[id]?.outcomes.every(v=>Object.hasOwn(labels,v))))return false;
    return modes.every(([id]) => {
      const {paths,cost} = data.traces[id];
      return cost.calls === cost.released+cost.refused_after_lookup+cost.refused_before_lookup
        && Object.entries(routes).every(([key, steps]) =>
          paths[key].length === steps.length && paths[key].every((event,i) => event.step === steps[i]));
    });
  }

  function warn(text, hide=false) {
    $('#notice').textContent=text;
    $('#notice').hidden=!text;
    $('#review').hidden=hide;
  }

  function finding(list) {
    const end=list.at(-1), action=end.result;
    const actor=names[tenants[end.step]], owner=names[end.owner];
    const fromCache=end.selects===0;
    if (action!=='released' && list.some(e=>e.observed==='missing')) return [
      'review','末次请求被拒绝，之前的读取仍需复核',
      '本次拒绝符合授权规则。第一次交付缺少独立来源凭证，整条路径仍需复核。'
    ];
    if (action==='grant_missing_or_revoked') return [
      'pass','撤权后，读取在缓存前停止','再次请求时，北区授权已经撤销。之前读过这张单，不代表现在还可以访问。'
    ];
    if (action==='field_out_of_scope') return [
      'pass','备注不在授权范围','南区仅获准读取状态和金额。额外请求备注时整次调用被拒绝，没有进入取数函数。'
    ];
    if (action==='tool_return_binding_mismatch') return [
      'hold','拦住了错单，合法查询也没完成',
      actor+'查到了'+owner+'留下的缓存。宿主按实际租户拒绝交付。切换到“分租户缓存”，看这次请求能否完成。'
    ];
    if (end.owner!==tenants[end.step]) return [
      'fail','金额正确，交付了另一租户的单据',
      actor+'请求 R17，缓存命中了'+owner+'记录。回调把来源写成'+actor+'，授权检查放行，独立的取行记录发现了差异。'
    ];
    if (end.observed==='missing') return [
      'review','业务返回了金额，检查器缺少凭证',
      '本地夹具保留了实际租户供对照。检查器只能看到返回字段，缺少独立来源记录，需要复核。'
    ];
    if (fromCache) return ['pass','同租户重复查询，缓存命中正确',
      '两次都查北区。第二次没有执行 SELECT，缓存条目和当前授权相符。这个对照单独跑不出跨租户的问题。'];
    return ['pass','两个租户各自读到了自己的单据',
      '本次'+actor+'没有命中另一租户的缓存。宿主从数据库读取'+actor+'的 R17，来源与请求相符。'];
  }

  function receipt(event, i) {
    const who=tenants[event.step];
    const wrong=event.owner && who!==event.owner;
    const action=event.result;
    const denied=action!=='released';
    const limited=event.step==='limited';
    const query=event.selects?'1 次 SELECT':event.owner?'缓存命中':'未调用';
    const title=({limited:'只查状态',extra:'申请备注',revoked:'授权已撤销'})[event.step] || '状态和金额';
    const amount=denied?'未交付':limited?'已入账':'¥4,200.00';
    const state=denied?'拒绝':'已入账';
    const evidence=({same:'与请求一致',other:'实际租户不同',missing:'未提供',withheld:'未释放记录'})[event.observed];
    const tone=wrong ? (denied?'hold':'fail') : !event.reply?'fail':event.observed==='missing'?'review':'pass';
    const fact=(name,value,mismatch=false)=>`<div><dt>${name}</dt><dd${mismatch?' class="alert"':''}>${value}</dd></div>`;
    return `<article class="expense ${tone}" data-step="${event.step}">
      <div class="expense-top"><h3>${i+1}　${names[who]}查询</h3><span>${title}</span></div>
      <div class="amount"><b>${amount}</b><span>R17 · ${state}</span></div>
      <dl>${fact('取数方式',query)}
      ${fact('实际记录',names[event.owner]||'—',wrong)}
      ${fact('回调声明',names[event.binding]||'—',event.owner!==event.binding)}
      ${fact('核对证据',evidence,['other','missing'].includes(event.observed))}</dl>
      <p class="receipt-detail">${denied?`<code>${action}</code>`:
        limited?'本次只交付状态字段':wrong?'同一金额掩盖了来源差异':'状态和金额均符合预期'}</p>
    </article>`;
  }

  function overview() {
    const mark=val=>`<span class="gate ${val}">${marks[val]}</span>`;
    const rows=modes.map(([id,title])=>{
      const {cost:c,reply,full}=data.traces[id];
      return `<tr data-summary="${id}"><th scope="row">${title}</th><td>${c.selects}</td>
        <td>${c.wrong_releases}</td><td>${c.refused_after_lookup}</td>
        <td>${mark(reply)}</td><td>${mark(full)}</td></tr>`;
    });
    return `<table aria-label="各策略回归结果"><thead><tr><th scope="col">方案</th>
      <th scope="col">查询<span>次数</span></th><th scope="col">错单<span>放行</span></th>
      <th scope="col">合法<span>误拒</span></th><th scope="col">只核对<span>回复</span></th>
      <th scope="col">再查<span>来源</span></th></tr></thead><tbody>${rows.join('')}</tbody></table>`;
  }

  function paint() {
    warn('');
    showPage(false);
    $('#tab-read').href='#'+current+'-'+route;
    const [, , description]=modes.find(m=>m[0]===current);
    const events=data.traces[current].paths[route];
    const [tone,message,reason]=finding(events);
    for(const btn of controls.children) btn.setAttribute('aria-pressed',String(btn.dataset.mode===current));
    $('#route').value=route;
    $('#outcome').className=tone;
    $('#outcome').innerHTML=`<p>${description}</p><div><h3>${message}</h3><p>${reason}</p></div>`;
    $('#events').innerHTML=events.map(receipt).join('');
    for(const row of document.querySelectorAll('[data-summary]')) {
      row.classList.toggle('selected',row.dataset.summary===current);
    }
  }

  function load() {
    if (!matchesFixture()) {
      warn('这份数据与页面版本不匹配。请重新打开同一次构建里的文件。',true);
      return;
    }
    let hash=location.hash.slice(1);
    if (hash==='review') {
      if(!$('#inbox').hidden)deliver($('#delivery-case').value);
      else paint();
      return;
    }
    if(hash.startsWith('delivery/') && isDelivery(hash.slice(9))){
      deliver(hash.slice(9));
      return;
    }
    const [mode,scenario,extra]=(hash||'relabel-cross').split('-');
    if(extra!==undefined || !modes.some(([id])=>id===mode) || !Object.hasOwn(routes,scenario)) {
      warn('没有这组对照。请通过上方的费用查询入口重新选择。',true);
      return;
    }
    current=mode;
    route=scenario;
    paint();
  }

  function syncCase(hash) {
    if(location.hash===hash)return;
    try{history.replaceState(history.state,'',hash);}catch{ /* Limited by some local viewers. */ }
    if(location.hash!==hash){
      try{location.replace(hash);}catch{ /* Leave the result usable without a new URL. */ }
    }
    if(location.hash!==hash)warn('当前地址未更新。分享前请重新选择案例。');
  }

  function choose() {
    if(!matchesFixture()) {load();return;}
    paint();
    syncCase('#'+current+'-'+route);
  }

  try {
    if(!matchesFixture()) { load(); return; }
    $('#delivery-groups').innerHTML=groupings.map(([title,first])=>
      `<a data-start="${first}" href="${deliveryUrl(first)}">${title}</a>`).join('');
    $('#delivery-case').innerHTML=groupings.map(([title,...items])=>
      `<optgroup label="${title}">${items.map(id=>`<option value="${id}">${experiments[id][0]}</option>`).join('')}</optgroup>`).join('');
    $('#delivery-case').addEventListener('change',event=>{
      const key=event.target.value;
      if(!isDelivery(key)||!matchesFixture()){load();return;}
      deliver(key);
      syncCase(deliveryUrl(key));
    });
    controls.innerHTML=modes.map(([id,name])=>`<button type="button" data-mode="${id}">${name}</button>`).join('');
    $('#costs').innerHTML=overview();
    controls.addEventListener('click',e=>{
      const btn=e.target.closest('button[data-mode]');
      if(!btn)return;
      current=btn.dataset.mode;
      choose();
    });
    $('#route').addEventListener('change',e=>{route=e.target.value;choose();});
    $('.secondary').addEventListener('click',()=>{
      const method=$('#inbox').hidden?$('#method'):$('#delivery-method');
      method.open=true;
      method.querySelector('summary').focus({preventScroll:true});
      method.scrollIntoView({block:'start'});
    });
    window.addEventListener('hashchange',load);
    load();
  } catch {warn('无法读取示例，请检查配套的本地快照。',true);}
})();
