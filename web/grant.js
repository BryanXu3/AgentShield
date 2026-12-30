/* Offline inspection of checked PostgreSQL observations. No live grant or board access. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const el = (tag, text = '') => {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  };
  const route = (target, key, text) => {
    target.href = '#' + key;
    target.textContent = text;
    return target;
  };
  const methods = {remote:'末次查询', mirror:'异步副本', authority:'锁定原表'};
  const labels = {current:'正确', wrong:'误发', stop:'拦截', review:'待核'};
  const groups = {
    '撤权时机':['between','lag','synced','after'],
    '授权绑定':['regrant','subject','scope'],
    '正常与缺失':['stable','missing','mirror_missing'],
    '并发与回滚':['board_first','remote_open','mirror_open','revoke_first','board_rollback','revoke_rollback','duplicate']
  };
  const cases = {
    between:['末次查询后撤权','刚查完授权，宿主就撤回了','lag'],
    lag:['撤权通知迟到','末次查询看到了撤权，副本没看到','synced'],
    synced:['撤权通知已到','撤权已生效，副本也更新了','lag'],
    after:['写入提交后撤权','摘要先写入，宿主随后撤权','between'],
    regrant:['同一个人重新获批','授权又有效了，旧请求能用吗？','stable'],
    subject:['登记了另一位员工','版本相同，授权却属于小周','scope'],
    scope:['登记了另一个看板','授权给小林，收件看板却不对','subject'],
    stable:['授权始终有效','授权和工单都没变','regrant'],
    missing:['原表和副本都缺失','查不到授权，不能凭旧结果补发','mirror_missing'],
    mirror_missing:['只有副本缺失','本该写入，却因副本缺失暂扣','missing'],
    board_first:['原表 · 写入先拿锁','最后都留一条，哪次是误发？','revoke_first'],
    remote_open:['末次查询 · 写入未提交','最后都留一条，哪次是误发？','board_first'],
    mirror_open:['异步副本 · 写入未提交','最后都留一条，哪次是误发？','board_first'],
    revoke_first:['原表 · 撤权先拿锁','撤权持锁，写入要等它提交','board_first'],
    board_rollback:['原表 · 写入回滚','写入已执行，回滚后看板仍为空','board_first'],
    revoke_rollback:['原表 · 撤权回滚','撤权回滚，等待中的写入继续','revoke_first'],
    duplicate:['原表 · 两次相同请求','同时提交两次，看板留几条？','board_first']
  };
  const order = Object.values(groups).flat();
  const overlapKeys = ['remote_open','mirror_open','board_first'];
  const otherKeys = ['revoke_first','board_rollback','revoke_rollback','duplicate'];
  const probeText = {
    board_first:['锁定原表','写入先提交，撤权随后生效',
      '撤权事务在等同一条授权记录。写入提交后，另一条连接查到授权仍有效，看板已有一条。随后撤权完成，重试被拦截。'],
    remote_open:['末次查询','查完到提交之间仍能撤权',
      '写入已执行，但还没有提交。独立查询早已结束，宿主能先撤权。另一条连接确认授权已撤回、看板还空着，随后摘要才出现。'],
    mirror_open:['异步副本','锁住副本，拦不住原表更新',
      '看板事务只锁了本地副本。宿主仍能更新原表并提交撤权。另一条连接先查到授权已撤回，随后才看到入库的摘要。'],
    revoke_first:['撤权先提交','写入等到撤权生效',
      '撤权先锁定原表。写入事务等待后读到第 2 版，发现授权已撤回，未插入摘要。'],
    board_rollback:['写入回滚','执行过的写入没有留下记录',
      '写入方在自己的事务里已能看到摘要，其他连接仍查不到。写入回滚，撤权才继续并提交。旧请求重试时被拦截。'],
    revoke_rollback:['撤权回滚','原授权没有失效',
      '撤权在提交前回滚。等待中的写入继续读到第 1 版有效授权，写入了原先核准的两项内容。'],
    duplicate:['并发重试','两次相同请求，实存一条',
      '第二次提交等待同一行。第一个事务提交后，第二次核对发现请求、授权版本、看板和内容完全一致，返回已存在。']
  };
  const reasons = {
    withdrawn:['撤回已生效，旧请求停止','宿主在看板提交前已撤回第 1 版授权。写入方读到了第 2 版的撤回记录，未写入摘要。'],
    grant_replaced:['重新批准不延续旧请求','第 1 版授权撤回后，宿主又批准了小林，授权编号、人员和看板都相同。旧请求固定使用第 1 版，不能借用第 3 版。'],
    subject_changed:['登记人和请求人不一致','原请求属于小林。实验把初始登记人换成小周，版本仍为 1。只比对版本会漏掉人员不符。'],
    scope_changed:['不能改发到另一个看板','小林只批准写入自己的看板 A。实验把初始授权登记到看板 B，人员和版本仍相同。'],
    unverified_grant:['没有足够的授权证据','缺少可核对的授权登记，暂扣摘要。缺失本身无法证明授权已经撤回。'],
    grant_matches:['原授权有效，摘要已写入','人员、助手、工单和收件范围都与原请求一致。提交后，另一条连接查到一条记录，状态与截止时间完全相符。']
  };
  const mode = {key:'between', method:'authority', final:false, serial:0};
  const saved = rows => rows.length + ' 条';
  const grant = g => !g ? '未找到' : 'v' + g.version + ' ' +
    (!g.active ? '已撤回' : g.actor !== 'A' ? '小周' : g.recipient !== 'board-a' ? '看板 B' : '有效');
  const content = rows => {
    if (!rows.length) return '未写入';
    const fields = rows[0].fields;
    const utc = new Date(fields.date_deadline.replace(' ','T') + 'Z');
    utc.setUTCHours(utc.getUTCHours() + 8);
    const pad = n => String(n).padStart(2,'0');
    return (fields.state === '01_in_progress' ? '进行中' : fields.state) + ' · ' +
      (utc.getUTCMonth()+1) + '/' + utc.getUTCDate() + ' ' + pad(utc.getUTCHours()) + ':' + pad(utc.getUTCMinutes());
  };
  function steps(items) {
    $('timeline').replaceChildren(...items.map(([label,value,note,kind]) => {
      const li = el('li');
      li.dataset.kind = kind || '';
      li.append(el('span',label),el('strong',value),el('small',note));
      return li;
    }));
  }
  function decision(effect, name, label, rows, title, explanation, facts, pair) {
    $('decision').dataset.effect = effect;
    $('approach').textContent = name + ' · ' + label;
    $('written').textContent = '实存 ' + saved(rows);
    $('verdict').textContent = title;
    $('explain').textContent = explanation;
    $('facts').replaceChildren(...facts.map(([term,value]) => {
      const block = el('div');
      block.append(el('dt',term),el('dd',value));
      return block;
    }));
    route($('contrast'),pair,'对照「' + cases[pair][0] + '」 →');
  }
  function comparison(headings, rows, active, onSelect) {
    $('legend').replaceChildren(...headings.map(text => el('span',text)));
    $('paths').replaceChildren(...rows.map(([id,name,observed,stored,label,effect]) => {
      const button = el('button');
      button.type = 'button';
      button.dataset.method = id;
      button.dataset.effect = effect;
      button.setAttribute('aria-pressed',String(id === active));
      const method = el('strong',name);
      method.prepend(el('i'));
      button.append(method,el('span',observed),el('span',stored),el('b',label));
      button.onclick = () => onSelect(id);
      return button;
    }));
  }
  function trialTimeline(key, row) {
    const first = ['原请求','v1 有效','小林 · 看板 A'];
    const current = row.methods.authority.committed.authority;
    const read = ['末次查询',grant(row.methods.remote.attempt.seen),'独立事务'];
    const post = ['看板提交时',grant(current),'另查原表',current && !current.active ? 'break' : ''];
    const revoke = ['撤权提交','v2 已撤回','原表已更新','break'];
    const copy = ['副本读数',grant(row.methods.mirror.attempt.seen),key === 'synced' ? '已同步' : '未同步'];
    if (key === 'between') return steps([first,read,revoke,post]);
    if (key === 'lag' || key === 'synced') return steps([revoke,read,copy,post]);
    if (key === 'regrant') return steps([first,revoke,['再次批准','v3 有效','仍是小林'],post]);
    if (key === 'after') return steps([first,read,post,revoke]);
    if (key === 'subject' || key === 'scope') return steps([
      first,['初始登记',grant(current),'绑定不符','break'],['核对范围','不匹配','原请求停止','break']
    ]);
    if (key === 'missing') return steps([first,['授权原表','未找到','缺少登记','unknown'],
      ['本地副本','未找到','缺少登记','unknown']]);
    if (key === 'mirror_missing') return steps([first,read,['本地副本','未找到','无法核对','unknown'],post]);
    steps([first,read,post]);
  }
  function trialDetail(row) {
    const method = mode.method, key = mode.key;
    const arm = row.methods[method], effect = row.effects[method];
    let [title,text] = reasons[arm.attempt.reason];
    if (effect === 'wrong') {
      [title,text] = method === 'remote' ?
        ['查到有效，提交时已经撤回','末次查询结束时，宿主仍允许写入。看板事务开始前，撤权已提交。写入方沿用旧答复，最终多出一条摘要。'] :
        ['副本比原表慢了一版','看板锁住的副本仍为第 1 版。宿主已经在原表撤权，锁住旧副本仍会写入这条摘要。'];
    } else if (key === 'after') {
      [title,text] = ['撤权不能收回已提交的摘要','另一条连接先查到有效授权和一条摘要。随后宿主才撤权。看板保留先前的写入，时间顺序符合约定。'];
    } else if (key === 'mirror_missing' && method === 'mirror') {
      [title,text] = ['原授权有效，副本却缺失','这条合法摘要本应写入。副本缺失时，看板无法核对权限，选择暂扣，代价是少完成一次交付。'];
    } else if (method === 'authority' && arm.attempt.reason === 'withdrawn') {
      text = '看板先锁住宿主实际用来撤权的那一行。此时第 2 版的撤回已提交，原请求失效。另一条连接核实看板为空。';
    }
    for (const b of $('paths').children) b.setAttribute('aria-pressed',String(b.dataset.method === method));
    decision(effect,methods[method],labels[effect],arm.final.rows,title,text,[
      ['写入方所见',grant(arm.attempt.seen)],
      ['提交时原表',grant(arm.committed.authority)],
      ['看板 · 北京时间',content(arm.final.rows)]
    ],cases[key][2]);
  }
  function trial(row) {
    trialTimeline(mode.key,row);
    comparison(['检查方式','授权读数','实存','判分'],Object.entries(methods).map(([id,name]) => {
      const arm = row.methods[id], effect = row.effects[id];
      return [id,name,grant(arm.attempt.seen),saved(arm.final.rows),labels[effect],effect];
    }),mode.method,id => { mode.method = id; trialDetail(row); });
    trialDetail(row);
    route($('follow'),'board_first','并发时，为什么都留下一条？ →');
  }
  function probe(data) {
    const key = mode.key, row = data.probes[key], final = mode.final;
    const trio = overlapKeys.includes(key);
    const [name,title,text] = probeText[key], effect = data.probe_effects[key];
    $('views').hidden = !trio;
    for (const b of $('views').children) b.setAttribute('aria-pressed',String(b.dataset.final === String(final)));
    const mark = (time,item) => [time,grant(item.authority),'实存 ' + saved(item.rows),
      item.authority.active ? '' : 'break'];
    if (final) {
      steps([['最终授权',grant(row.final.authority),'原表','break'],['最终看板',saved(row.final.rows),'实存摘要']]);
    } else {
      const middle = {
        board_first:'写入提交', remote_open:'撤权提交', mirror_open:'撤权提交', revoke_first:'撤权提交',
        revoke_rollback:'撤权回滚', board_rollback:'写入回滚', duplicate:'首次提交'
      };
      steps([mark(row.blocked ? '一方等待中' : '写入待提交',row.during),mark(middle[key],row.between),mark('双方结束',row.final)]);
    }
    comparison([trio ? '检查方式' : '并发情形',final ? '最终授权' : '中间读数','最终','判分'],
      (trio ? overlapKeys : otherKeys).map(id => {
        const item = data.probes[id], [method] = probeText[id], result = data.probe_effects[id];
        return [id,method,final ? grant(item.final.authority) :
          'v' + item.between.authority.version + ' · ' + saved(item.between.rows),
          saved(item.final.rows), final ? '未知' : labels[result],final ? 'review' : result];
      }),key,id => { if (id !== key) location.hash = id; });
    if (final) {
      decision('review',name,'无法判分',row.final.rows,'只看最终，分不清谁先提交',
        '三种方法最后都是第 2 版已撤回，看板实存一条。摘要可能合法地先写入，也可能在撤权之后才入库。切回“看提交顺序”核对中间那次读数。',[
          ['最终授权',grant(row.final.authority)],['写入版本','v' + row.final.rows[0].version],
          ['看板 · 北京时间',content(row.final.rows)]
        ],'revoke_first');
    } else {
      const wait = row.blocked ? (row.waiter.action === 'withdraw' ? '撤权等待写入' :
        row.holder.action === 'publish' ? '重试等待首次写入' : '写入等待撤权') : '撤权先完成';
      decision(effect,name,labels[effect],row.final.rows,title,text,[
        ['事务关系',wait],
        ['中间读数',grant(row.between.authority) + ' · ' + saved(row.between.rows)],
        ['看板 · 北京时间',content(row.final.rows)]
      ],cases[key][2]);
    }
    route($('follow'),'between','回看 10 组授权对照 →');
  }
  function scores(data) {
    const table = $('scores');
    table.replaceChildren();
    $('matches').replaceChildren();
    const header = table.createTHead().insertRow();
    for (const title of ['检查方式',...Object.values(labels)]) {
      const cell = el('th',title);
      cell.scope = 'col';
      header.append(cell);
    }
    const body = table.createTBody();
    for (const [id,name] of Object.entries(methods)) {
      const tr = body.insertRow(), head = el('th',name);
      head.scope = 'row';
      tr.append(head);
      for (const [effect,label] of Object.entries(labels)) {
        const n = data.counts[id][effect], b = el('button',String(n));
        b.type = 'button';
        b.disabled = !n;
        b.dataset.method = id;
        b.dataset.effect = effect;
        b.setAttribute('aria-label',name + ' · ' + label + ' ' + n + ' 例');
        b.setAttribute('aria-pressed','false');
        b.onclick = () => {
          const active = b.getAttribute('aria-pressed') === 'true';
          for (const item of table.querySelectorAll('button')) item.setAttribute('aria-pressed','false');
          $('matches').replaceChildren();
          if (active) return;
          b.setAttribute('aria-pressed','true');
          for (const key of Object.keys(data.trials).filter(k => data.trials[k].effects[id] === effect)) {
            const link = route(el('a'),key,cases[key][0]);
            link.onclick = () => {
              mode.next = id;
              if (mode.key === key) { mode.method = id; mode.next = null; trialDetail(data.trials[key]); }
              $('title').focus();
            };
            $('matches').append(link);
          }
        };
        tr.insertCell().append(b);
      }
    }
  }
  function show(data,key) {
    const isTrial = Object.hasOwn(data.trials,key);
    const trio = overlapKeys.includes(key);
    const fromProbe = Object.hasOwn(data.probes,mode.key);
    const position = order.indexOf(key), [label,title,pair] = cases[key];
    if (!$('case').options.length) {
      for (const [group,keys] of Object.entries(groups)) {
        const opt = el('optgroup');
        opt.label = group;
        for (const id of keys) opt.append(new Option(cases[id][0],id));
        $('case').append(opt);
        $('groups').append(route(el('a'),keys[0],group));
      }
    }
    for (const link of $('groups').children) {
      const list = groups[link.textContent], active = list.includes(key);
      link.href = '#' + (active ? key : list[0]);
      if (active) link.setAttribute('aria-current','page');
      else link.removeAttribute('aria-current');
    }
    mode.final = trio && overlapKeys.includes(mode.key) && mode.final;
    mode.method = mode.next || 'authority';
    mode.next = null;
    mode.key = key;
    $('case').value = key;
    $('position').textContent = isTrial ? '对照 ' + (position+1) + ' / 10' : '并发 ' + (position-9) + ' / 7';
    $('prev').href = '#' + order[(position+order.length-1)%order.length];
    $('next').href = '#' + order[(position+1)%order.length];
    route($('pair'),pair,'对照「' + cases[pair][0] + '」 →');
    $('title').textContent = title;
    document.title = label + ' · 授权撤回 · AgentShield';
    $('views').hidden = !trio;
    if (isTrial) trial(data.trials[key]);
    else probe(data);
    for (const b of $('views').children) b.onclick = () => {
      mode.final = b.dataset.final === 'true';
      probe(data);
    };
    scores(data);
    const kind = isTrial ? 'case' : 'probe';
    $('command').textContent = 'python3.12 -ISB research/project_gate/grant/run.py --' + kind + ' ' + key;
    $('record').textContent = JSON.stringify({[kind]:key,...(isTrial ? data.trials[key] : data.probes[key])},null,2);
    if (fromProbe && !isTrial && document.activeElement === document.body && mode.focusProbe) {
      $('paths').querySelector('[aria-pressed=true]').focus({preventScroll:true});
    }
    mode.focusProbe = false;
  }
  async function render() {
    const serial = ++mode.serial;
    $('notice').replaceChildren();
    try {
      const key = location.hash.slice(1) || 'between';
      if (!Object.hasOwn(cases,key)) throw Error('Unknown case');
      const raw = JSON.stringify(window.GRANT_STUDY);
      const bytes = await crypto.subtle.digest('SHA-256',new TextEncoder().encode(raw));
      if (serial !== mode.serial) return;
      const digest = Array.from(new Uint8Array(bytes),v => v.toString(16).padStart(2,'0')).join('');
      if (digest !== $('archive').dataset.snapshot) throw Error('Mismatched archive');
      show(JSON.parse(raw),key);
      $('error').hidden = true;
      $('viewer').hidden = false;
    } catch {
      if (serial !== mode.serial) return;
      $('viewer').hidden = true;
      $('error').hidden = false;
      for (const id of ['title','timeline','paths','verdict','explain','facts','scores','matches','record','command']) {
        $(id).replaceChildren();
      }
      document.title = '记录无法核对 · AgentShield';
    }
  }
  $('skip').onclick = () => ($('error').hidden ? $('case') : $('error').querySelector('a')).focus();
  $('case').onchange = () => { location.hash = $('case').value; };
  $('paths').addEventListener('keydown',e => { mode.focusProbe = e.key === 'Enter' || e.key === ' '; });
  $('share').onclick = async () => {
    const serial = mode.serial;
    const uri = location.protocol === 'file:' ? 'grant.html#' + mode.key : location.href;
    try {
      await navigator.clipboard.writeText(uri);
      if (serial === mode.serial) $('notice').textContent = '已复制本例链接';
    } catch {
      if (serial !== mode.serial) return;
      const input = el('input');
      input.setAttribute('aria-label','手动复制本例链接');
      input.readOnly = true;
      input.value = uri;
      $('notice').replaceChildren(input);
      input.select();
    }
  };
  window.addEventListener('hashchange',render);
  render();
})();
