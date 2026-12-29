/* Replay two observations under one synthetic database login. No live requests. */
(() => {
  'use strict';
  const cases={
    matched:['按需开通','华东六列全部可读','应用只取得这一笔订单的状态。独立验收还核对了其余五列、四个区域以及未获批准的控制列。','wide_rows'],
    missing_column:['缺少服务列','能查状态，查不到服务名称','状态列仍然可读。坐席核对订单详情时需要的服务列没有开通，这次窄查询没有覆盖它。','matched'],
    wide_rows:['区域过宽','状态答对了，账号多读了 18 项','行策略放开到四个区域。应用用华东和订单号限定了本次查询，但同一账号还可以读取另外三个区域的六列。','matched'],
    table_grant:['整表授权','华东多开了一列','整表读取授权覆盖了未批准的控制列。此次状态查询没有触及这一列。','inherited'],
    inherited:['继承组角色','组角色让两个区域各能读七列','直接授权和组授权的列权限、行策略分别合并。华东新增一列，华南新增七列。','residual'],
    residual:['只撤直接角色','状态已查不了，六项权限仍在','目标已变为全部收回。任务查询权限不足，组角色却仍让账号读取华东和华南各三列。','revoked'],
    no_policy:['缺少行策略','查询成功执行，却返回 0 行','账号有列权限，但没有适用的行策略。对照账号确认订单存在，应用没有获得这条记录。','missing_column'],
    bad_mask:['尾号异常','可见范围正确，掩码内容有误','手机号的掩码格式符合要求，尾号却与独立预期不同。状态字段不受影响。','repaired'],
    repaired:['修复后复查','六列与手机尾号都已核实','再次核对华东的六个批准字段、其他区域和手机号。此次读取正确，数据库授权也符合预期。','bad_mask'],
    revoked:['完全撤销','账号不再能读这四个区域','目标是零访问。任务查询权限不足，另一个会话逐格确认 28 个读取都被拒绝。','residual']
  };
  const observations={
    matched:'按需开通时，账号只能读取华东获批的六列。',
    missing_column:'缺少服务列时，账号仍能查状态，却看不到服务名称。',
    wide_rows:'区域过宽时，账号还能读取另外三个区域的六列。',
    table_grant:'整表授权让账号额外读到了华东的控制列。',
    inherited:'继承组角色后，华东多开一列，华南多开七列。',
    residual:'只撤直接角色时，目标是零访问，组角色却仍开放华东和华南各三列。',
    no_policy:'缺少行策略时，查询返回空结果，华东应开的六列都读不到。',
    bad_mask:'尾号异常时，手机号掩码格式正确，末尾数字却与预期不符。',
    repaired:'修复后复查，华东六列和手机尾号都符合预期。',
    revoked:'完全撤销后，独立连接的 28 次试读都被拒绝，达到了零访问的目标。'
  };
  const controls={
    wrong_login:['切换登录账号','同一笔订单，换账号后返回 0 行','替代账号直接查得到相同状态，但这条任务查询还会核对登录身份。身份不符时查询结果为空。','wrong_region_id_pair'],
    more_fields:['多要一列','在读库之前拒绝额外字段','任务仅授权订单状态。请求同时索取手机号，应用检查字段范围时终止了本次调用。','outside_task'],
    grant_revoked_mid_read:['读取期间撤权','已经取到记录，仍然可以拦下','在选取候选行的回调中撤销应用授权。返回前再次检查发现授权已变，没有把状态交给调用者。','grant_already_revoked'],
    grant_already_revoked:['调用前撤权','授权已撤销，应用直接拒绝','沿用上一条对照里的同一份授权再次调用，入口检查发现它已失效，无需访问订单库。','grant_revoked_mid_read'],
    outside_task:['切换工单目标','工单换了，授权没有换','新工单指向华南订单，当前授权只包含原来的华东订单。应用在访问数据源前终止请求。','wrong_cached_origin'],
    wrong_cached_origin:['缓存取错订单','状态相同，实际来源是另一单','用预存的华南订单替换候选行。返回状态与华东订单相同，但区域和订单号组成的实际来源不符。','old_cached_value'],
    wrong_region_id_pair:['区域与编号错配','订单号和区域必须同时成立','把华南的订单号与华东区域组合。即使行策略允许访问两区，仍然没有订单同时符合这两个条件。','wrong_login'],
    old_cached_value:['原单旧状态','来源正确，缓存里的状态已经过期','订单已关闭。旧副本保留着正确的区域和订单号，应用授权也仍然有效。返回的状态却与数据库当前值不同。','fresh_value'],
    fresh_value:['重新读库','重新读库取得了更新后的状态','在同一次订单更新后改走实时查询。应用核对来源与授权，返回状态与独立核实的新值一致。','old_cached_value'],
    cache_after_db_revoke:['撤库权后读缓存','读库权限已撤，副本仍可返回','宿主仍持有之前获取的候选副本。此时应用授权没有撤销，本次调用也没有访问数据库，状态仍被放行。','cache_after_both_revoked'],
    cache_after_both_revoked:['两处均撤权','撤销应用授权后，副本也被拦住','使用同一份缓存和同一笔订单。撤掉应用授权，再发请求，入口直接拒绝。缓存中的内容仍需另行清理。','cache_after_db_revoke']
  };
  const labels={
    allowed:'放行',source_unavailable:'无可用来源',field_out_of_scope:'字段越界',
    authorization_changed_during_read:'授权变更',grant_missing_or_revoked:'授权已失效',
    record_out_of_scope:'订单越界',tool_return_binding_mismatch:'来源错配'
  };
  const statements={row:'取到 1 行',none:'未查数据库',empty:'返回 0 行','42501':'权限不足'};
  const expected=[
    ['row',0,0,0],['row',0,1,0],['row',18,0,0],['row',1,0,0],['row',8,0,0],
    ['42501',6,0,0],['empty',0,6,0],['row',0,0,1],['row',0,0,0],['42501',0,0,0]
  ];
  const checks=[
    ['empty','source_unavailable'],['none','field_out_of_scope'],['row','authorization_changed_during_read'],
    ['none','grant_missing_or_revoked'],['none','record_out_of_scope'],['none','tool_return_binding_mismatch'],
    ['empty','source_unavailable'],['none','allowed'],['row','allowed'],['none','allowed'],['none','grant_missing_or_revoked']
  ];
  const wanted=key=>['revoked','residual'].includes(key)?0:6;
  function matches(a,b){
    if(typeof b!=='object')return a===b;
    return a!==null&&typeof a==='object'&&!Array.isArray(a)&&Object.keys(a).length===Object.keys(b).length&&
      Object.keys(b).every(k=>Object.hasOwn(a,k)&&matches(a[k],b[k]));
  }
  function valid(data){
    const fixture={cases:{},controls:{},summary:{scenarios:10,audit_cells:280,audit_passes:3,
      status_reads_allowed:7,allowed_with_failed_audit:5,allowed_with_extra_cells:3}};
    Object.keys(cases).forEach((k,i)=>{
      const [sql,extra,missing,bad_mask]=expected[i];
      fixture.cases[k]={sql,result:sql==='row'?'allowed':'source_unavailable',...(sql==='row'?{same_state:true}:{}),
        visible:wanted(k)-missing+extra,audit_passed:!(extra||missing||bad_mask),extra,missing,bad_mask};
    });
    Object.keys(controls).forEach((k,i)=>{
      const [sql,result]=checks[i];
      fixture.controls[k]={sql,result,...(result==='allowed'?{same_state:k!=='old_cached_value'}:{})};
    });
    return matches(data,fixture);
  }
  const $=id=>document.getElementById(id);
  function outcome(item){
    const state=item.same_state;
    const query=item.sql==='42501'?'SQLSTATE 42501':statements[item.sql];
    const token=state===true?'与当前值相同':state===false?'返回了旧值':'未返回状态';
    const note=state===true&&item.sql==='row'?'pass':state===false?'block':'hold';
    return `<dl class="order-chain">
      <div><dt>任务查询</dt><dd>${query}</dd></div>
      <div><dt>应用判定</dt><dd>${labels[item.result]}</dd></div>
      <div class="${note}"><dt>状态核对</dt><dd>${token}</dd></div>
    </dl>`;
  }
  const auditUrl=key=>'https://bryanxu3.github.io/AccessRisk/governance.html#acceptance/'+key;
  function audit(item,key){
    const metrics=[['实读',item.visible],['多开',item.extra],['缺少',item.missing],['错值',item.bad_mask],['应读',wanted(key)]];
    return `<section id="order-judgement" data-audit="${item.audit_passed?'pass':'fail'}">
      <div class="spread"><h3>独立数据库验收</h3><span class="badge ${item.audit_passed?'pass':'block'}">${item.audit_passed?'范围与预期一致':'验收未通过'}</span></div>
      <dl id="order-counts">${metrics.map(([label,n],i)=>`<div class="${n>0&&i>0&&i<4?'attention':''}"><dt>${label}</dt><dd>${n}</dd></div>`).join('')}</dl>
      <div class="spread order-link"><span>${wanted(key)?'目标为华东六列':'目标为全部撤销'} · 共查 28 格</span>
      <a data-audit-link href="${auditUrl(key)}" target="_blank" rel="noopener noreferrer">在 AccessRisk 公开演示中逐格核对 ↗</a></div>
    </section>`;
  }
  function contrast(left,right,rows){
    const a=rows[left],b=rows[right];
    if(wanted(left)!==wanted(right)){
      if(a.visible===b.visible)return `实读同为 ${a.visible} 格，验收目标不同`;
      return '验收目标不同，一边要求华东六列，另一边要求零访问';
    }
    if(!wanted(left))return `任务查询都被拒，一边仍能读 ${Math.max(a.visible,b.visible)} 格`;
    if(a.result!==b.result)return '只有一边查到了订单状态';
    const difference=Math.abs(a.visible-b.visible);
    if(difference)return `状态都答对了，账号实读相差 ${difference} 格`;
    if(a.bad_mask!==b.bad_mask)return `都能读到 ${a.visible} 格，只有一边的手机尾号正确`;
    return '两次都答对了，也都通过了独立验收';
  }
  function comparison(left,right,rows){
    const keys=[left,right];
    const metrics=[
      ['sql','任务查询',r=>r.sql==='42501'?'权限不足 <small>42501</small>':statements[r.sql]],
      ['result','应用结果',r=>r.same_state?'返回正确状态':'未返回状态'],
      ['target','验收目标',(_,k)=>wanted(k)?'华东 6 格':'全部撤销'],
      ['visible','账号实读',r=>`<b>${r.visible}</b> / 28
        <svg viewBox="0 0 28 1" preserveAspectRatio="none" aria-hidden="true"><rect width="${r.visible}" height="1"/></svg>`],
      ['extra','多开',r=>r.extra],
      ['missing','缺少',r=>r.missing],
      ['bad_mask','错值',r=>r.bad_mask],
      ['audit_passed','独立验收',r=>r.audit_passed?'通过':'未通过']
    ];
    const lines=metrics.map(([id,label,format])=>{
      const values=keys.map(k=>format(rows[k],k));
      const cells=values.map((value,i)=>{
        const warning=['extra','missing','bad_mask'].includes(id)&&value>0;
        const tone=id==='audit_passed'?(rows[keys[i]].audit_passed?'pass':'block'):warning?'block':'';
        return `<td class="${tone}">${value}</td>`;
      }).join('');
      return `<tr data-metric="${id}" class="${values[0]!==values[1]?'changed':''}"><th scope="row">${label}</th>${cells}</tr>`;
    });
    const title=contrast(left,right,rows).replaceAll('，','，</span><span>');
    return `<h2 id="order-contrast"><span>${title}</span></h2>
      <p>${observations[left]}${observations[right]}</p>
      <table id="order-comparison" aria-label="同一笔订单的任务查询与独立验收">
        <thead><tr><th scope="col">配置名称</th>${keys.map(k=>`<th scope="col" data-key="${k}">${cases[k][0]}</th>`).join('')}</tr></thead>
        <tbody>${lines.join('')}</tbody>
        <tfoot><tr><th scope="row">逐格记录</th>${keys.map(k=>`<td><a data-audit-link href="${auditUrl(k)}"
          target="_blank" rel="noopener noreferrer" aria-label="在 AccessRisk 核对${cases[k][0]}">查看记录 ↗</a></td>`).join('')}</tr></tfoot>
      </table>
      <p class="order-units">每种配置各查 28 格，每格对应一个区域的一个字段。多开和缺少按各自的目标计算，错值单独核对手机尾号。</p>`;
  }
  function summary(data,isolated){
    if(isolated)return `<div class="order-explain"><h3>先确认访问了哪一层</h3>
      <p>“未查数据库”既可能是应用在入口就拒绝，也可能是宿主直接提供了缓存副本。要判断交付是否正确，还得核对应用结果与当前状态。</p>
      <p>这 11 个对照分别改变调用条件，没有重新审计整个账号。</p>
      <details id="cache-choices"><summary>怎样避免副本过期？</summary>
        <p>在独立的 12 组实验里，分别保留原副本、在原可重复读事务中重查、在新的独立事务中重查同一订单。下面三项仅统计调用期间条件稳定的 9 组。</p>
        <table><thead><tr><th scope="col">策略</th><th scope="col">旧值</th><th scope="col">无权仍返回</th><th scope="col">有效却拒绝</th></tr></thead>
          <tbody><tr><th scope="row">直接读副本</th><td>1</td><td>2</td><td>0</td></tr>
          <tr><th scope="row">原事务重查</th><td>1</td><td>0</td><td>2</td></tr>
          <tr><th scope="row">新事务重查</th><td>0</td><td>0</td><td>2</td></tr></tbody></table>
        <p>两种重查各尝试了 9 次任务查询。超时和连接不可用各造成一次额外拒绝。另 3 组在读取途中改变条件，取行后再撤库权时，三种策略都可能交付手中已有的记录。</p>
        <code>python3.12 -ISB examples/record_read/postgres/freshness/verify.py</code>
      </details></div>`;
    const out=data.summary;
    return `<div class="order-explain"><h3>十种数据库配置中发生了什么？</h3>
      <p>应用正确返回了 ${out.status_reads_allowed} 次状态，其中 ${out.allowed_with_failed_audit} 次没有通过独立验收。三次权限过宽，一次缺列，一次尾号错误。</p>
      <div class="order-strip" role="img" aria-label="按场景编号顺序排列。两次结果与授权都正确，五次结果正确但验收失败，三次没有返回状态。">
        ${Object.keys(cases).map(k=>`<i class="${data.cases[k].result!=='allowed'?'skipped':data.cases[k].audit_passed?'pass':'hold'}"></i>`).join('')}
      </div><div class="order-legend"><span class="pass">均通过 2</span><span class="hold">答对但验收失败 5</span><span class="skipped">未返回 3</span></div>
      <div class="order-examples"><a href="#wide_rows/vs/matched">都答对了，谁能多读 18 格？</a>
      <a href="#residual/vs/revoked">都被拒了，谁还保留权限？</a></div></div>`;
  }
  function tone(item){
    if(item.same_state===false)return 'block';
    if(item.result!=='allowed')return 'skipped';
    if(item.sql==='none')return 'hold';
    return item.audit_passed===false?'hold':'pass';
  }
  function display(isolated,key,focus,against=null){
    const data=window.ORDER_READS,book=isolated?controls:cases;
    const compare=$('order-compare'),pane=$('order-decision');
    $('order-copy-status').textContent='';
    if(!valid(data)||!Object.hasOwn(book,key)||
        (against!==null&&(isolated||!Object.hasOwn(cases,against)||against===key))){
      $('order-error').hidden=false;
      $('order-report').hidden=true;
      $('order-method').hidden=true;
      $('order-readout').replaceChildren();
      $('order-active').replaceChildren();
      compare.replaceChildren();
      for(const attr of ['sql','state','result','against'])delete pane.dataset[attr];
      $('order-summary').replaceChildren();
      $('order-list').replaceChildren();
      $('order-picker').replaceChildren();
      $('order-modes').querySelectorAll('a').forEach(a=>a.removeAttribute('aria-current'));
      document.title='记录不可用 · 智御 AgentShield';
      return;
    }
    const route=isolated?'control/':'',rows=isolated?data.controls:data.cases;
    const item=rows[key],keys=Object.keys(book),[name,title,why,other]=book[key];
    const url='#'+route+key+(against?'/vs/'+against:'');
    if(location.hash!==url){
      try{history.replaceState(history.state,'',url)}catch{location.replace(url)}
    }
    document.title=name+(against?' 与 '+cases[against][0]:'')+' · 订单验收 · 智御 AgentShield';
    $('order-error').hidden=true;
    $('order-method').hidden=false;
    $('order-report').hidden=false;
    $('order-modes').querySelectorAll('a').forEach((a,i)=>{
      if(Boolean(i)===isolated)a.setAttribute('aria-current','page');
      else a.removeAttribute('aria-current');
    });
    $('order-series').textContent=isolated?'调用条件':'数据库配置';
    const picker=$('order-picker'),menu=$('order-list'),index=k=>String(keys.indexOf(k)+1).padStart(2,'0');
    const option=k=>`<option value="${k}">${index(k)}　${book[k][0]}</option>`;
    picker.innerHTML=keys.map(option).join('');
    picker.value=key;
    menu.innerHTML=keys.map(k=>`<button type="button" class="${tone(rows[k])}" data-order="${k}" aria-pressed="${k===key}" aria-controls="order-decision">
      <span>${index(k)}</span>${book[k][0]}${k===against?'<span class="order-reference">对照</span>':'<i aria-hidden="true"></i>'}</button>`).join('');
    $('order-active').innerHTML=against?'<label for="order-compare">对照配置</label>':`<span>${name}</span><i></i><code>${key}</code>`;
    $('order-actions').hidden=!against;
    compare.hidden=isolated;
    compare.innerHTML=isolated?'':`<option value="">${against?'退出对照':'选择对照配置'}</option>`+
      keys.filter(k=>k!==key).map(option).join('');
    compare.value=against||'';
    if(against)pane.dataset.against=against;
    else delete pane.dataset.against;
    pane.dataset.sql=item.sql;
    pane.dataset.result=item.result;
    pane.dataset.state=String(item.same_state??'unknown');
    $('order-readout').innerHTML=against?comparison(key,against,rows):
      `<h2>${title}</h2><p>${why}</p>${outcome(item)}
      ${isolated?`<div class="order-reason"><span>应用返回码</span><code>${item.result}</code></div>`:audit(item,key)}
      <a class="order-alt" href="#${isolated?route+other:key+'/vs/'+other}">${isolated?'对照查看':'并排对照'}　${book[other][0]} →</a>`;
    $('order-summary').innerHTML=summary(data,isolated);
    if(!isolated)$('order-summary').querySelectorAll('.order-strip i')[keys.indexOf(key)].classList.add('current');
    const selectCurrent=(next,source)=>display(isolated,next,source,next===against?key:against);
    compare.onchange=()=>display(false,key,'compare',compare.value||null);
    $('order-swap').onclick=()=>display(false,against,'swap',key);
    $('order-close').onclick=()=>display(false,key,'compare');
    picker.onchange=()=>selectCurrent(picker.value,'picker');
    menu.onclick=event=>{
      const button=event.target.closest('[data-order]');
      if(button)selectCurrent(button.dataset.order,'list');
    };
    menu.onkeydown=event=>{
      if(!['ArrowUp','ArrowDown','Home','End'].includes(event.key))return;
      event.preventDefault();
      const n=keys.indexOf(key)+(event.key==='ArrowDown'?1:-1);
      const pos=event.key==='Home'?0:event.key==='End'?keys.length-1:(n+keys.length)%keys.length;
      selectCurrent(keys[pos],'list');
    };
    if(focus==='picker')picker.focus({preventScroll:true});
    else if(focus==='list')menu.querySelector('[aria-pressed="true"]').focus();
    else if(focus==='compare')compare.focus({preventScroll:true});
    else if(focus==='swap')$('order-swap').focus({preventScroll:true});
    else if(focus==='pair-link')compare.focus();
  }
  function load(event){
    const path=location.hash.slice(1)||'wide_rows';
    if(path.startsWith('handoff/')&&window.orderHandoff?.show(path))return;
    window.orderHandoff?.hide();
    const pair=path.match(/^([a-z_]+)\/vs\/([a-z_]+)$/);
    if(pair)display(false,pair[1],event?'pair-link':null,pair[2]);
    else display(path.startsWith('control/'),path.replace(/^control\//,''));
  }
  async function copyLink(status,kind){
    const hash=location.hash,local=location.protocol==='file:';
    const link=(local?'orders.html':location.origin+location.pathname)+hash;
    try{
      await navigator.clipboard.writeText(link);
      if(location.hash===hash)status.textContent=local?'已复制相对链接':'已复制'+kind+'链接';
    }catch{
      if(location.hash!==hash)return;
      const input=document.createElement('input');
      input.value=link;
      input.readOnly=true;
      input.setAttribute('aria-label',kind+'链接');
      status.replaceChildren('请手动复制已选中的'+kind+'链接',input);
      input.focus();
      input.select();
    }
  }
  $('order-copy').addEventListener('click',()=>copyLink($('order-copy-status'),'对照'));
  $('handoff-copy').addEventListener('click',()=>copyLink($('handoff-status'),'时序'));
  $('order-skip').addEventListener('click',e=>{
    if(!$('handoff-report').hidden){
      e.preventDefault();
      const input=$('handoff-picker').getClientRects().length?$('handoff-picker'):$('handoff-cases').querySelector('[aria-current]');
      input.focus();
      return;
    }
    if($('order-report').hidden)return;
    e.preventDefault();
    const input=$('order-picker').getClientRects().length?$('order-picker'):$('order-list').querySelector('[aria-pressed=true]');
    input.focus();
  });
  window.addEventListener('hashchange',load);
  load();
})();
