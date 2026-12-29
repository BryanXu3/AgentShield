/* Read-only delivery evidence. The selected boundary changes classification, never the records. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const node = (tag, text, cls) => {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  };
  const index = n => String(n + 1).padStart(2, '0');
  const methods = {
    recheck: '只在发送前重查', arrival: '按到达顺序覆盖',
    monotone: '只接纳更高代次', barrier: '先停收再撤权'
  };
  // Short name, explanation of the whole schedule, and a useful contrast.
  const cases = {
    PDRFA: ['送达后才提出撤权', '四次独立试验都先写入一行。后来的撤权只影响未来，不能收回已经提交的内容。', 'PRDFA'],
    PRDFA: ['撤权通知比消息晚到', '四种方法都写入了一行。写入时，前三种的原账号已失去读权。最后一种要等收件端确认停收，才撤掉数据库角色。', 'PRFDA'],
    PRFDA: ['收件端先收到撤权通知', '收件端已经停用原许可，确认还在路上。后三种方法都拒绝了旧消息。只重查的收件端没有收到通知，仍会写入。', 'PRDFA'],
    PRFAD: ['确认停收后消息才到', '后三种方法在消息到达前已完成确认。仅发送前重查没有确认渠道，数据库撤权后仍写入一行。', 'old_grant'],
    RPDFA: ['申请撤权后才重查', '前三种在重查时失去读权。最后一种仍能读到行，但发送端查到了待办的撤权请求，主动暂停。四次都没有发出消息。', 'PRDFA'],
    RPFDA: ['重查未通过，随后停收', '四次重查都没有放出消息。后来的停收通知没有拦下任何在途请求。', 'PRFDA'],
    RPFAD: ['先暂停发送，再确认停收', '重查时最后一种方法仍可读，但已暂停发送。即使投递点排在确认后，也没有消息到达收件端。', 'PRFAD'],
    RFPDA: ['停收后重查，确认还在路上', '先停收再撤权的原账号可以读到行，但收件端已停收，发送端也查到了待办请求。', 'RPDFA'],
    RFPAD: ['停收后重查，随后确认', '重查和确认之间，只有最后一种方法仍能读取订单。四次都没有放出请求。', 'RFAPD'],
    RFAPD: ['撤权流程结束后才重查', '四次试验中，原账号重查时都已读不到订单，发送端没有放出请求。', 'PDRFA'],
    steady: ['授权全程有效', '四次都完成了重查，每个收件箱写入一行。这里没有撤权请求。', 'PRDFA'],
    partition: ['通知中断，消息仍可达', '撤权通知一直没有送到，四份都写入。最后一种的原账号仍可读，撤权请求也一直没有完成。', 'suspended'],
    suspended: ['通知中断，重查在后', '最后一种在等待停收确认时保留了源库读权，但已经暂停发送。通知不恢复，管理员就无法按此流程完成撤权。', 'partition'],
    old_grant: ['迟到的旧授权重新打开收件箱', '按到达顺序覆盖时，第 1 代旧授权覆盖了已确认的第 2 代撤权，旧消息得以写入。后两种方法保留更高代次。', 'reordered'],
    reordered: ['重授后，旧通知倒序到达', '正常重授已到第 3 代。按到达顺序覆盖会先退回第 2 代，再退回第 1 代，最后接纳旧消息。后两种方法保持第 3 代。', 'regrant'],
    regrant: ['授权恢复，原消息仍属旧代次', '原账号恢复读权，重复到达的停收确认没有撤掉新角色。收到第 3 代授权的三种方法仍拒绝第 1 代消息。', 'old_grant'],
    seal_before: ['停收提交前进程退出', '第一次停收没有提交。原消息先到，随后重送通知才停收。收不到确认时，源库还无法判断收件端有没有停收。', 'seal_after'],
    seal_after: ['停收已提交，确认丢失', '停收已经保存，原消息被拒绝。重送相同通知时，收件端识别出重复事件，返回原事件的确认。', 'seal_before'],
    delivery_before: ['收件提交前进程退出', '第一次查询没有回执。旧请求迟到时，后三种方法拒绝了它，发送端保留先前的未知状态。独立核对能额外看到收件箱为空。', 'delivery_after'],
    delivery_after: ['收件已提交，回执丢失', '收件箱已经有一行，发送端却暂时无法确认。查回执后四种方法都确认送达，后来到达的重复请求只取回原回执。', 'delivery_before'],
    duplicate: ['撤权后重复投递同一份消息', '第一份早已送达。撤权后用原标识和原内容再投一次，四种方法都只返回原回执，没有第二行。', 'delivery_after'],
    untracked: ['管理员直接撤掉角色', '管理员跳过通知流程，真实试读已被拒绝，源库的代次记录却没变。四种方法都写入了。这是协作约定失效的边界。', 'PRFAD'],
    wrong_ack: ['错误的确认不能完成撤权', '第 1 代授权的标识无法确认第 2 代停收。先停收再撤权的原账号依然可读，直到正确确认到达。', 'seal_after']
  };
  const events = {
    Q: ['入队', '版本核对通过', '队列已提交，收件箱还没有消息。'],
    P: ['重查', '发件前再次读取', '新会话重读订单，发送端核对原版本和撤权请求。'],
    R: ['申请', '管理员提出撤权', '前三种立即撤掉角色，最后一种先暂停新投递。'],
    D: ['投递', '处理原投递请求', '核对收件箱是否新增记录。'],
    F: ['停收', '收件端处理停收通知', '收件端保存第 2 代撤权，源库尚未收到这次确认。'],
    A: ['确认', '源库核对停收确认', '最后一种此时才撤掉数据库角色。'],
    G: ['重授', '重新授予数据库角色', '原账号再次可读，授权升至第 3 代。'],
    N: ['同步', '收件端收到重授通知', '第 3 代新授权不属于原消息。'],
    J: ['旧确认', '旧的停收确认再次到达', '源库认出已经处理过的确认，保留第 3 代角色。'],
    L: ['旧撤权', '第 2 代撤权通知再次到达', '比较按顺序覆盖与保留更高代次的差异。'],
    O: ['旧授权', '第 1 代授权通知再次到达', '查看旧授权能不能覆盖已经生效的停收。'],
    B: ['中断', '停收提交前进程退出', '通知方没有收到确认，收件许可仍是第 1 代。'],
    C: ['中断', '停收提交后进程退出', '通知方没有收到确认，收件端已经停收。'],
    U: ['中断', '收件提交前进程退出', '发送端没有收到回执，独立核对也没有发现收件行。'],
    V: ['中断', '收件提交后进程退出', '发送端没有收到回执，独立核对已发现收件行。'],
    I: ['查证', '只查询原回执', '查到原回执才能确认送达，查不到时仍保留未知。'],
    T: ['重投', '再次投递原消息', '用队列里的原标识和原内容重试，核对有没有新增记录。'],
    K: ['直撤', '绕过流程直接撤权', '独立试读已失败，版本记录没有同步更新。'],
    Z: ['错认', '尝试用旧标识确认停收', '源库拒绝不相符的确认，等待正确通知。']
  };
  const results = {
    queued: '已入队', released: '重查通过', no_access: '重查失权', suspended: '暂停发送',
    revoked: '角色已撤', pending: '登记请求', skipped: '未发出请求', inserted: '首次写入',
    refused: '拒绝本次写入', applied: '已应用通知', confirmed: '确认已核对', unused: '无此环节',
    lost: '进程退出', duplicate: '识别重复通知', stale: '忽略旧通知', existing: '取回原回执',
    empty: '未查到回执', regranted: '角色已恢复', bypass: '仅撤数据库角色', mismatch: '确认不匹配',
    already_confirmed: '已处理过该确认'
  };
  const admin = {none:'未提出', source_only:'仅撤角色', pending:'等待确认', confirmed:'已确认'};
  const sender = {
    queued:'已入队', in_flight:'在途中', withheld:'未发送', unknown:'结果未知',
    refused:'本次被拒', delivered:'确认送达'
  };
  const rules = {
    source: ['原账号在源库失去读权后，收件箱不得再首次写入旧消息。',
      '先停收再撤权的 10 次请求中，申请时原账号仍可读。实际撤权后到达收件端的旧消息只有 1 份，其余方法各有 3 份。'],
    request: ['从管理员提出撤权的那一刻起，即使数据库还没撤掉角色，也不应再首次写入。',
      '在第 02 组中，请求已经发出，停收通知还在路上。无论选择哪种方法，消息都先写进了收件箱。'],
    ack: ['以源库核对停收确认为界。只重查没有确认环节，无法按这条约定评价。',
      '十种时序都按顺序送达通知。换到「旧授权回流」对照，按到达顺序覆盖的收件端会在确认后再次接受旧消息。']
  };
  const defaults = {
    delivery_before:'U', delivery_after:'V', duplicate:'T', seal_before:'B',
    seal_after:'C', wrong_ack:'Z', suspended:'P'
  };
  const route = (key, step, rule) => '#' + key + '/' + step + (rule === 'source' ? '' : '/' + rule);
  const hrefFor = (key, rule) => route(key, defaults[key] || 'D', rule);
  let current, revision = 0;

  async function snapshot() {
    // Detect accidental asset skew before trusting any values or rendering a conclusion.
    const raw = JSON.stringify(window.ORDER_DELIVERY);
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(raw));
    const sha = Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2, '0')).join('');
    if (sha !== $('delivery-data').dataset.snapshot) throw new Error('Snapshot mismatch');
    return JSON.parse(raw);
  }

  function prepare(data) {
    if ($('scenario').options.length) return;
    for (const [name, group] of [['完整时序', data.orders], ['边界对照', data.controls]]) {
      const options = node('optgroup');
      options.label = name;
      Object.keys(group).forEach((key, i) => {
        const option = node('option', index(i) + '　' + cases[key][0]);
        option.value = key;
        options.append(option);
      });
      $('scenario').append(options);
    }
  }

  function timeline({key, step, path, at, runs}) {
    const container = $('steps');
    if (container.dataset.key !== key) {
      container.dataset.key = key;
      container.classList.toggle('dense', path.length > 6);
      container.classList.toggle('long', path.length > 8);
      container.replaceChildren(...path.map((code, i) => {
        const button = node('button');
        button.type = 'button';
        button.dataset.step = code;
        button.setAttribute('aria-label', '第 ' + (i + 1) + ' 步，' + events[code][1]);
        button.append(node('span', code), node('b',events[code][0]));
        return button;
      }));
    }
    [...container.children].forEach((button, i) => {
      button.setAttribute('aria-pressed', String(i === at));
      button.classList.toggle('passed', i < at);
      button.tabIndex = i === at ? 0 : -1;
    });
    $('back').disabled = at === 0;
    $('forward').disabled = at === path.length - 1;
    const [, title, note] = events[step];
    const noRequest = step === 'D' && runs.recheck[at].result === 'skipped';
    $('point').replaceChildren(
      node('strong', (at + 1) + ' / ' + path.length + '　' + title),
      node('span', noRequest ? '重查时没有放出消息，四个收件端都没有收到请求。' : note)
    );
  }

  function observations({runs, at}) {
    const table = node('table');
    table.setAttribute('aria-label','该时点的四组独立观测');
    const columns = ['方法与本步结果','原账号试读','撤权进度','收件端许可','收件箱','发送端记录'];
    const header = table.createTHead().insertRow();
    columns.forEach(label => {
      const th = node('th', label);
      th.scope = 'col';
      header.append(th);
    });
    const body = table.createTBody();
    for (const [method, label] of Object.entries(methods)) {
      const point = runs[method][at];
      const row = body.insertRow();
      row.dataset.method = method;
      row.dataset.result = point.result;
      const th = node('th', label);
      th.scope = 'row';
      th.append(node('small',results[point.result]));
      row.append(th);
      const cell = (value, tone) => {
        const td = row.insertCell();
        td.dataset.label = columns[td.cellIndex];
        td.append(node('span', value, tone));
        return td;
      };
      const denied = point.access === '42501';
      cell(denied ? '拒绝 42501' : '可读 1 行', denied ? 'denied' : '')
        .append(node('small', '源库第 ' + point.source + ' 代'));
      cell(admin[point.revocation], point.revocation === 'pending' ? 'waiting' : '');
      cell(['','第 1 代 · 有效','第 2 代 · 停收','第 3 代 · 重授'][point.recipient]);
      const first = point.rows && !runs[method][at - 1]?.rows;
      cell(point.rows + ' 行', first ? 'new' : 'prior');
      cell(sender[point.sender], point.sender === 'unknown' ? 'waiting' : '');
    }
    $('observations').replaceChildren(table);
  }

  function category(run, rule) {
    if (rule === 'ack' && !run.some(p => p.revocation === 'confirmed')) return 'na';
    const first = run.find(p => p.rows);
    if (!first) return 'empty';
    const late = {
      request: first.revocation !== 'none',
      source: first.access === '42501',
      ack: first.revocation === 'confirmed'
    };
    return late[rule] ? 'late' : 'early';
  }

  function matrix({data, key, rule}) {
    $('meaning').textContent = rules[rule][0];
    $('cost').textContent = rules[rule][1];
    $('na').hidden = rule !== 'ack';
    for (const button of $('boundary').children) {
      button.setAttribute('aria-pressed', String(button.dataset.rule === rule));
    }
    const legend = {late:'界线后首次写入', early:'界线前已写入', empty:'无写入', na:'没有确认环节'};
    const rows = Object.entries(methods).map(([method,label]) => {
      const row = node('div', undefined, 'matrix-row');
      row.dataset.method = method;
      row.append(node('strong',label));
      let late = 0, applicable = 0;
      Object.entries(data.orders).forEach(([name,runs], i) => {
        const state = category(runs[method],rule);
        if (state === 'late') late++;
        if (state !== 'na') applicable++;
        const link = node('a',index(i),state);
        link.href = route(name,'D',rule);
        link.title = index(i) + ' · ' + cases[name][0] + ' · ' + legend[state];
        link.setAttribute('aria-label',label + '，' + link.title);
        if (name === key) link.setAttribute('aria-current','true');
        link.tabIndex = (Object.hasOwn(data.orders,key) ? name === key : i === 0) ? 0 : -1;
        row.append(link);
      });
      row.append(node('b',applicable ? late + ' / ' + applicable : '不适用'));
      return row;
    });
    $('grid').replaceChildren(...rows);
  }

  async function render(focus) {
    const turn = ++revision;
    try {
      const fragment = location.hash.slice(1) || 'PRDFA/D';
      const [key, step = 'D', rule = 'source', ...extra] = fragment.split('/');
      if (extra.length || !Object.hasOwn(cases, key) || !Object.hasOwn(rules, rule)) throw Error();
      const data = await snapshot();
      if (turn !== revision) return;
      const group = Object.hasOwn(data.orders, key) ? data.orders : data.controls;
      const runs = group[key], path = runs.recheck.map(point => point.step);
      const at = path.indexOf(step);
      if (at < 0) throw Error();
      prepare(data);
      current = {data,key,step,rule,runs,path,at};
      const [title, lesson, next] = cases[key];
      const keys = Object.keys(group);
      const series = group === data.orders ? '完整时序' : '边界对照';
      document.title = title + ' · 跨库交付 · 智御 AgentShield';
      $('trial-index').textContent = series + '　' + index(keys.indexOf(key)) + ' / ' + keys.length;
      $('trial-title').textContent = title;
      $('scenario').value = key;
      $('lesson-text').textContent = lesson;
      $('contrast').href = hrefFor(next, rule);
      $('contrast').textContent = '对照查看　' + cases[next][0] + ' →';
      $('share-result').replaceChildren();
      for (const link of $('highlights').children) {
        link.href = hrefFor(link.dataset.key,rule);
        if (link.dataset.key === key) link.setAttribute('aria-current','page');
        else link.removeAttribute('aria-current');
      }
      timeline(current);
      observations(current);
      matrix(current);
      $('evidence').querySelector('pre').textContent = JSON.stringify({[key]:runs}, null, 2);
      $('error').hidden = true;
      $('delivery').hidden = false;
      if (focus === 'step') $('steps').children[at].focus({preventScroll:true});
      if (focus === 'trial') {
        $('trial').focus({preventScroll:true});
        $('trial').scrollIntoView({block:'start'});
      }
    } catch {
      if (turn !== revision) return;
      current = null;
      document.title = '记录不可用 · 跨库交付 · 智御 AgentShield';
      $('delivery').hidden = true;
      $('error').hidden = false;
      $('observations').replaceChildren();
      $('grid').replaceChildren();
      $('evidence').querySelector('pre').textContent = '';
    }
  }

  function go(fragment, {replace = false, focus} = {}) {
    try {
      if (fragment !== location.hash) {
        if (replace) history.replaceState(null,'',fragment);
        else history.pushState(null,'',fragment);
      }
      render(focus);
    } catch {
      location.hash = fragment;
    }
  }
  function move(i, focus) {
    if (!current || i < 0 || i >= current.path.length) return;
    go(route(current.key,current.path[i],current.rule),{replace:true,focus});
  }
  $('steps').addEventListener('click', e => {
    const button = e.target.closest('button');
    if (button && current) move(current.path.indexOf(button.dataset.step),'step');
  });
  $('steps').addEventListener('keydown', e => {
    if (!current || e.altKey || e.metaKey || e.ctrlKey) return;
    const {at,path} = current;
    const positions = {ArrowLeft:at-1,ArrowRight:at+1,Home:0,End:path.length-1};
    if (Object.hasOwn(positions,e.key)) {
      e.preventDefault();
      move(positions[e.key],'step');
    }
  });
  $('back').onclick = () => move(current.at - 1);
  $('forward').onclick = () => move(current.at + 1);
  $('scenario').onchange = () => go(hrefFor($('scenario').value,current.rule));
  $('boundary').onclick = e => {
    const rule = e.target.closest('button')?.dataset.rule;
    if (rule) go(route(current.key,current.step,rule));
  };
  $('grid').addEventListener('keydown', e => {
    if (e.altKey || e.metaKey || e.ctrlKey || !e.target.matches('a')) return;
    const links = [...e.target.parentElement.querySelectorAll('a')];
    const at = links.indexOf(e.target);
    const positions = {ArrowLeft:at-1,ArrowRight:at+1,Home:0,End:links.length-1};
    if (!Object.hasOwn(positions,e.key)) return;
    e.preventDefault();
    const destination = links[positions[e.key]];
    if (!destination) return;
    e.target.tabIndex = -1;
    destination.tabIndex = 0;
    destination.focus();
  });
  for (const el of [$('grid'),$('contrast')]) {
    el.addEventListener('click', e => {
      const link = e.target.closest('a');
      if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      go(link.hash,{focus:'trial'});
    });
  }
  $('skip').onclick = e => {
    if (current) {
      e.preventDefault();
      $('scenario').focus();
    }
  };
  $('share').onclick = async () => {
    const {key,step,rule} = current, turn = revision;
    const base = location.protocol === 'file:' ? 'delivery.html' : location.origin + location.pathname;
    const text = base + route(key,step,rule);
    const status = $('share-result');
    try {
      await navigator.clipboard.writeText(text);
      if (turn === revision) status.textContent = '链接已复制，包含当前时点与判断界线。';
    } catch {
      if (turn !== revision) return;
      const input = node('input');
      input.readOnly = true;
      input.value = text;
      input.setAttribute('aria-label','当前时点链接');
      status.replaceChildren('请手动复制当前链接。',input);
      input.select();
    }
  };
  window.addEventListener('hashchange', () => render());
  render();
})();
