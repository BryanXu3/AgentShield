/* Static PostgreSQL handoff replay. Reject incomplete and inconsistent schedules. */
window.orderHandoff = (() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const methods={direct:'直接入队',refresh:'新事务重查',current:'核对现值和有效标记',versioned:'再核对两项版本'};
  const labels={read:'初读',check:'重查点',update:'更新',restore:'改回',revoke:'撤权',regrant:'重授',queue:'入队点',lock:'占锁',bypass:'撤权'};
  // The four symbols follow methods above. See the independent truth table in verify.py.
  const plans={
    steady:['全程不变','read check queue','====','四种方法都能入队','订单和授权都没有变化。四次独立试验中，每次都能读回一条与当前状态一致的队列记录。','late_update'],
    early_update:['重查前更新','read update check queue','!=--','重查能换成新值，原快照已过期','订单在重查之前更新。重查替换了候选值，后两种方法坚持核对初读快照，因而放弃这次写入。','late_update'],
    late_update:['重查后更新','read check update queue','!!--','刚刚重查过，入队的仍是旧状态','把同一次更新移到重查之后。直接入队和新事务重查都写入了旧值。两种在写入事务中核对状态的方法都停止了写入。','early_update'],
    restored:['改完又改回','read check update restore queue','===-','状态回到原值，修订号已从 1 变成 3','两次更新各推进一次修订号。入队时再比状态，已经看不出中途变更。要求沿用初读版本时，这份快照会被拦下。','regrant'],
    early_revoke:['重查前撤权','read revoke check queue','=x--','新事务已读不到，初读副本仍在','重查时，独立会话用原账号试读也收到权限不足。直接写入仍然成功，队列写入账号与订单读取账号承担不同职责。','late_revoke'],
    late_revoke:['重查后撤权','read check revoke queue','==--','重查成功以后，读权仍可能被撤销','独立会话在入队点用原登录账号试读，收到 42501。两个已拿到状态的普通写入路径都留下了记录。','queue_first'],
    regrant:['撤权后重授','read check revoke regrant queue','===-','权限恢复了，旧快照还能入队吗？','初读和入队时都能读到同一个状态。中间撤销角色再重新授予，授权代次从 1 变成 3。只有核对两项版本的方法拦下了原快照。','restored'],
    queue_first:['入队后撤权','read check queue revoke','====','队列先提交，撤权不会追回已写入的行','两种加锁方法在写入前都让协作撤权方试了一次。对方取锁失败，收到 55P03。入队后再撤权成功，已提交的行仍在。','late_revoke'],
    busy:['版本行被占用','read check lock queue','==??','没拿到锁，无法判断是否应当接纳','另一事务占住版本行。两种加锁方法都收到 55P03，本轮实查队列为空。权限仍有效，取锁失败不能算作权限拒绝。','queue_first'],
    untracked:['撤权未同步','read check bypass queue','====','真实读权已撤，四种方法却都写入了','管理员直接撤掉数据库角色，跳过了版本行。独立试读得到 42501，但有效标记和授权代次都没变。这时连双版本检查也会误收。','late_revoke']
  };
  const keys=Object.keys(plans), modes=Object.keys(methods);
  const intro=[$('order-title').textContent,$('order-lead').textContent];
  const index=key=>String(keys.indexOf(key)+1).padStart(2,'0');
  const boundary=key=>key==='busy'||key==='untracked';
  const href=key=>'#handoff/'+key;
  const picker=$('handoff-picker'), menu=$('handoff-cases');
  function expected(key){
    const [,path,results]=plans[key];
    const point={revision:1,epoch:1,active:true,access:'row',same_value:true};
    const timeline=path.split(' ').map(step=>{
      if(['update','restore'].includes(step)){
        point.revision++;
        point.same_value=step==='restore';
      }
      if(['revoke','regrant'].includes(step)){
        point.epoch++;
        point.active=step==='regrant';
        point.access=point.active?'row':'42501';
      }
      if(step==='bypass')point.access='42501';
      return {step,...point};
    });
    const runs={};
    modes.forEach((m,i)=>{
      const symbol=results[i], rows=Number('=!'.includes(symbol));
      const result=({'=':'queued','!':'queued','-':'withheld',x:'source_unavailable','?':'unresolved'})[symbol];
      runs[m]={result,rows};
      if(rows)runs[m].same_value=symbol==='=';
      if(m==='refresh')runs[m].recheck=symbol==='x'?'source_unavailable':'row';
      if(symbol==='?')runs[m].queue_wait='55P03';
      if(key==='queue_first'&&i>=2)runs[m].change_wait='55P03';
    });
    return {timeline,runs};
  }
  function same(a,b){
    if(typeof b!=='object')return a===b;
    return !!a&&typeof a==='object'&&Array.isArray(a)===Array.isArray(b)&&
      Object.keys(a).length===Object.keys(b).length&&Object.keys(b).every(k=>Object.hasOwn(a,k)&&same(a[k],b[k]));
  }
  function evidence(){
    try{
      const data=JSON.parse($('handoff-evidence').textContent);
      const cases=Object.fromEntries(keys.map(k=>[k,expected(k)]));
      if(same(data,{postgres:'17.12',cases}))return data.cases;
    }catch{ /* Incomplete evidence is displayed as unavailable. */ }
    return null;
  }
  function verdict(item,m){
    const run=item.runs[m], point=step=>item.timeline.find(s=>s.step===step);
    const queue=point('queue'), read=point(m==='refresh'?'check':'read');
    if(run.result==='unresolved')return ['hold','未判定','取锁失败 · 55P03'];
    if(run.result==='source_unavailable')return ['skipped','未写入','重查无可用来源'];
    if(run.result==='withheld'){
      const why=!queue.active?'授权标记失效':!queue.same_value?'订单状态不同':
        queue.epoch!==read.epoch?'授权代次不同':'订单修订号不同';
      return ['skipped','已拦下',why];
    }
    if(!run.same_value)return ['block','旧状态','已写入过期状态'];
    if(queue.access!=='row')return ['block','已失权','原账号已读不到'];
    if(queue.revision!==read.revision||queue.epoch!==read.epoch)
      return ['hold','旧版本',queue.epoch!==read.epoch?'沿用了上次授权':'沿用了上次修订'];
    return ['pass','入队有效',run.change_wait?'撤权方先遇到 55P03':read.revision>1?'更新后重查成功':'入队时仍符合条件'];
  }
  function outcomes(item){
    const rows=modes.map(m=>{
      const [tone,title,why]=verdict(item,m), run=item.runs[m];
      return `<tr data-method="${m}" data-result="${run.result}"><th scope="row">${methods[m]}</th>
        <td>${run.rows} 行</td><td><span class="badge ${tone}">${title}</span><small>${why}</small></td></tr>`;
    });
    return `<table><thead><tr><th>方法</th><th>已入队</th><th>入队时核对</th></tr></thead><tbody>${rows.join('')}</tbody></table>`;
  }
  function totals(data){
    const rows=modes.map(m=>{
      const all=keys.filter(k=>!boundary(k)), count=label=>all.filter(k=>verdict(data[k],m)[1]===label).length;
      const values=[all.reduce((n,k)=>n+data[k].runs[m].rows,0),...['旧状态','已失权','旧版本'].map(count)];
      return `<tr><th scope="row">${methods[m]}</th>${values.map(n=>`<td>${n}</td>`).join('')}</tr>`;
    });
    return `<table><thead><tr><th>方法</th><th>入队</th><th>旧状态</th><th>已失权</th><th>旧版本</th></tr></thead><tbody>${rows.join('')}</tbody></table>`;
  }
  function selectPoint(item,step){
    const at=item.timeline.find(p=>p.step===step);
    for(const button of $('handoff-steps').children)button.setAttribute('aria-pressed',String(button.dataset.step===step));
    $('handoff-facts').innerHTML=`<dl>
      <div><dt>状态与初读</dt><dd>${at.same_value?'相同':'不同'}</dd></div>
      <div><dt>订单修订号</dt><dd>${at.revision}</dd></div>
      <div><dt>代次与有效标记</dt><dd>${at.epoch} · ${at.active?'有效':'失效'}</dd></div>
      <div><dt>原账号试读</dt><dd class="${at.access==='row'?'pass':'block'}">${at.access==='row'?'读到 1 行':'拒绝 42501'}</dd></div>
    </dl>`;
  }
  function show(path){
    const [,key,step='queue',...extra]=path.split('/');
    const data=evidence();
    if(!data||extra.length||!Object.hasOwn(data,key)||!data[key].timeline.some(p=>p.step===step))return false;
    const item=data[key], [name,,,title,why,next]=plans[key];
    document.title=name+' · 订单入队 · 智御 AgentShield';
    $('order-title').textContent='读完订单，入队前又变了怎么办？';
    $('order-lead').textContent='客服读到一笔订单的状态。实验只观察结果能否写进内部队列，没有向用户发送消息。';
    $('order-report').hidden=$('order-method').hidden=$('order-error').hidden=true;
    $('order-modes').querySelectorAll('a').forEach(a=>a.removeAttribute('aria-current'));
    $('handoff-report').hidden=false;
    $('handoff-open').setAttribute('aria-current','page');
    $('handoff-status').replaceChildren();
    menu.querySelectorAll('a').forEach(a=>{
      if(a.hash===href(key))a.setAttribute('aria-current','page');
      else a.removeAttribute('aria-current');
    });
    picker.value=key;
    $('handoff-active').textContent=(boundary(key)?'边界对照':'约定时序')+'　'+index(key)+' / '+keys.length;
    $('handoff-title').textContent=title;
    $('handoff-why').textContent=why;
    $('handoff-steps').innerHTML=item.timeline.map(({step},i)=>
      `<button type="button" data-step="${step}" aria-controls="handoff-facts"><span>0${i+1}</span>${labels[step]}</button>`).join('');
    selectPoint(item,step);
    $('handoff-steps').onclick=event=>{
      const button=event.target.closest('button[data-step]');
      if(!button)return;
      const active=button.dataset.step;
      const fragment=href(key)+(active==='queue'?'':'/'+active);
      try{history.replaceState(history.state,'',fragment)}catch{location.replace(fragment)}
      selectPoint(item,active);
      $('handoff-status').replaceChildren();
    };
    $('handoff-outcomes').innerHTML=outcomes(item);
    $('handoff-note').textContent='只有第二种方法在重查点重新读取。后两种在入队事务中锁住版本行，最后一种还要求修订号和授权代次都未变。';
    $('handoff-next').href=href(next);
    $('handoff-next').textContent='对照查看　'+plans[next][0]+' →';
    $('handoff-totals').innerHTML=totals(data);
    $('handoff-raw').querySelector('pre').textContent=JSON.stringify({[key]:item},null,2);
    return true;
  }
  function hide(){
    $('handoff-report').hidden=true;
    $('handoff-open').removeAttribute('aria-current');
    [$('order-title').textContent,$('order-lead').textContent]=intro;
  }
  picker.innerHTML=keys.map(k=>`<option value="${k}">${index(k)}　${plans[k][0]}</option>`).join('');
  picker.onchange=()=>{location.hash=href(picker.value);};
  menu.innerHTML=keys.map(k=>`<a href="${href(k)}"><span>${index(k)}</span>${plans[k][0]}</a>`).join('');
  return {show,hide};
})();
