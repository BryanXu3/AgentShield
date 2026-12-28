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

  function matchesFixture(){
    if (data?.schema !== 'expense-view/1') return false;
    // A version check for mismatched static assets. This is not an authenticity check.
    let stamp = 2166136261;
    for (const c of JSON.stringify(data)) stamp = Math.imul(stamp ^ c.charCodeAt(0), 16777619) >>> 0;
    if (stamp !== 1146713113) return false;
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
      paint();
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

  function choose() {
    if(!matchesFixture()) {load();return;}
    paint();
    try {history.replaceState(null,'', '#'+current+'-'+route);}
    catch {warn('当前地址未更新。分享前请重新选择案例。');}
  }

  try {
    if(!matchesFixture()) { load(); return; }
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
      const method=$('#method');
      method.open=true;
      method.querySelector('summary').focus({preventScroll:true});
      method.scrollIntoView({block:'start'});
    });
    window.addEventListener('hashchange',load);
    load();
  } catch {warn('无法读取示例，请检查配套的本地快照。',true);}
})();
