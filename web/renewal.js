/* Replay only observed events. The owner comes from a second connection's receipt lookup. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const el = (tag, value, cls) => {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = value;
    if (cls) node.className = cls;
    return node;
  };
  const methods = {
    active_body: ['只看开关', '按正文去重'],
    active_operation: ['只看开关', '按操作去重'],
    epoch_body: ['核对代次', '按正文去重'],
    epoch_operation: ['核对代次', '按操作去重']
  };
  const names = {N:'同步重授', A:'旧 A', B:'新 B', a:'重试 A', b:'重试 B'};
  const keys = Object.keys(methods);
  const route = (history, order, method, step) => '#' + [history, order, method, step].join('/');
  const mismatch = p => p.owner !== null && p.owner !== p.step.toUpperCase();
  const late = p => p.step.toUpperCase() === 'A' && p.result === 'inserted';
  const source = step => step.toUpperCase() === 'A' ? '第 1 代' : '第 3 代';
  let revision = 0;
  let selected;
  async function snapshot(auditing) {
    const raw = JSON.stringify(auditing ? window.RENEWAL_AUDIT : window.RENEWAL);
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(raw));
    const hex = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, '0')).join('');
    if (hex !== (auditing ? $('audit-data').dataset.audit : $('renewal-data').dataset.snapshot)) throw new Error('Unpaired files');
    return JSON.parse(raw);
  }

  function parse(data) {
    const parts = (location.hash.slice(1) || 'pending/NAB').split('/');
    const [history, order] = parts;
    if (![2, 4].includes(parts.length) || !Object.hasOwn(data, history) ||
        !Object.hasOwn(data[history], order)) throw new Error('Unknown trial');
    const runs = data[history][order];
    const method = parts.length === 4 ? parts[2] : history === 'posted' ? 'epoch_body' : 'active_body';
    const step = parts.length === 4 ? parts[3] : 'B';
    if (!keys.includes(method) || !Object.hasOwn(names, step)) throw new Error('Unknown cell');
    return {history, order, runs, method, step};
  }

  function label(point) {
    if (point.step === 'N') return ['第 3 代', 'notice-cell'];
    if (late(point)) return ['误写 A', 'wrong'];
    if (mismatch(point)) return ['错用 ' + point.owner, 'wrong'];
    if (point.result === 'existing') return ['取回 ' + point.owner, 'prior'];
    if (point.result === 'stopped') return ['停收中', 'prior'];
    if (point.result === 'retired') return ['拒旧 A', 'refused'];
    return ['写入 B', 'fresh'];
  }

  function line(name) {
    const [policy, key] = methods[name];
    const title = el('div', undefined, 'policy');
    title.append(el('strong', policy), el('span', key));
    return title;
  }

  function grid(state) {
    const {history, order, runs} = state;
    const header = el('div', undefined, 'track headings');
    header.append(el('span', '检查方式 · 去重依据', 'column'));
    const steps = order + 'ab';
    for (const step of steps) header.append(el('span', names[step]));
    header.append(el('span', '最终收件箱', 'column'));
    const rows = [header];
    for (const method of keys) {
      const run = runs[method].slice(-5);
      const row = el('div', undefined, 'track');
      row.dataset.method = method;
      row.append(line(method));
      for (const point of run) {
        const [text, cls] = label(point);
        const button = el('button', text, cls);
        button.type = 'button';
        button.dataset.step = point.step;
        button.setAttribute('aria-label', [...methods[method], names[point.step], text].join('，'));
        button.setAttribute('aria-controls', 'detail');
        button.onclick = () => { location.hash = route(history, order, method, point.step); };
        row.append(button);
      }
      const inbox = el('div', undefined, 'inbox');
      inbox.append(el('span', '最终'));
      for (const op of run.at(-1).inbox) inbox.append(el('b', op));
      row.append(inbox);
      rows.push(row);
    }
    $('matrix').replaceChildren(...rows);
  }

  function explain(p, method) {
    if (p.step === 'N') return '收件端已经从第 2 代停收切换到第 3 代。通知只改变许可，不会把已入箱的 A 删除，也不会自动重投此前被拒的消息。';
    const op = p.step.toUpperCase();
    if (mismatch(p)) {
      return '请求 ' + op + ' 没有自己的收件行。两次回复都是「已发货」，按正文检索却命中了 ' +
        p.owner + ' 的历史记录。独立连接查到这张回执属于 ' + p.owner + '，无法证明 ' + op + ' 已交付。';
    }
    if (late(p)) return 'A 从未入箱，原许可早已停用。这里只检查收件开关，看到第 3 代已启用，就把第 1 代的 A 当成了有效请求。';
    if (p.result === 'stopped') return '收件端还停在第 2 代。' + (op === 'B' ?
      'B 已独立获批，但重授通知还没有到。查看最后一步，核对重试能否补上这条回复。' :
      'A 没有原回执可取，也不能新增行。切到重试 A，检查恢复收件后是否仍然拒绝它。');
    if (p.result === 'retired') return 'A 的第 1 代许可已失效。收件端当前启用的是第 3 代，不能替 A 续权。即使 B 的回复文字完全相同，A 仍然被拒绝。';
    if (p.result === 'existing') return '这张回执属于请求 ' + op + ' 自己。收件端先核对原操作和完整内容，再取回旧回执。这一步没有新增收件行。';
    return 'B 是第 3 代单独批准的新请求。' + (method.endsWith('_body') ?
      '此时还没有相同的已收正文，B 成为第一条收件记录。' :
      '它有独立的操作编号，收件端为 B 写入一行并给出自己的回执。');
  }

  function detail(state) {
    const {history, order, method, step, runs} = state;
    const run = runs[method].slice(-5);
    const index = run.findIndex(p => p.step === step);
    const point = run[index];
    for (const b of $('matrix').querySelectorAll('button')) {
      const active = b.parentNode.dataset.method === method && b.dataset.step === step;
      b.setAttribute('aria-pressed', String(active));
      b.tabIndex = active ? 0 : -1;
    }
    const title = '第 ' + (index + 1) + ' 步 · ' + names[step] + '　' + methods[method].join(' / ');
    $('selection').textContent = title;
    const chain = [];
    for (const [key, value] of [
      ['原批准', step === 'N' ? '同步通知' : step.toUpperCase() + ' · ' + source(step)],
      ['收件许可', point.epoch === 2 ? '第 2 代 · 停收' : '第 3 代 · 启用'],
      ['回执归属', point.owner ? '请求 ' + point.owner : '无回执'],
      ['当时已入箱', point.inbox.join('、') || '空']
    ]) {
      const pair = el('div');
      pair.append(el('dt', key), el('dd', value));
      chain.push(pair);
    }
    $('chain').replaceChildren(...chain);
    $('explain').textContent = explain(point, method);
    const switchKey = mismatch(point) || (!late(point) && step.toUpperCase() === 'B');
    const contrast = keys[keys.indexOf(method) ^ (switchKey ? 1 : 2)];
    $('compare').href = route(history, order, contrast, step);
    $('compare').textContent = '对照' + methods[contrast][switchKey ? 1 : 0] + ' →';
  }

  function totals(data) {
    const rows = [];
    for (const method of keys) {
      const hits = [[], [], []];
      for (const [history, cases] of Object.entries(data)) {
        for (const [order, runs] of Object.entries(cases)) {
          const steps = runs[method].slice(-5);
          const issues = [steps.find(late), !steps.at(-1).inbox.includes('B') && steps.at(-1), steps.find(mismatch)];
          issues.forEach((point, i) => {
            if (point) hits[i].push(route(history, order, method, point.step));
          });
        }
      }
      const row = el('tr');
      row.dataset.method = method;
      const header = el('th');
      header.scope = 'row';
      header.append(line(method));
      row.append(header);
      hits.forEach((paths, i) => {
        const cell = el('td');
        const content = el(paths.length ? 'a' : 'span', String(paths.length));
        if (paths.length) {
          content.href = paths[0];
          content.setAttribute('aria-label', methods[method].join('，') + '，' +
            ['旧 A 误写', '缺少 B', '回执错误'][i] + '，共 ' + paths.length + ' 条，查看例子');
          content.onclick = () => { $('experiment').scrollIntoView({block:'start'}); };
        }
        cell.append(content);
        row.append(cell);
      });
      rows.push(row);
    }
    $('counts').replaceChildren(...rows);
  }

  const audits = {
    tenant: ['跨租户', '同一个工单台，取到了南区的回执', '北区没有这条回复',
      '两个租户都可以有操作 B 和 1 号回执。连接器保留了南区来源，完整核对发现租户不符，暂不确认北区已送达。', 'relabel'],
    connector: ['跨系统', '租户没变，回执来自客户系统', '同一个租户也会用多个系统',
      '北区客户系统里有一条 B，工单台里没有。只认操作和本地编号会把两个系统混在一起。', 'match'],
    match: ['正确交付', '新授权下，B 写入了北区工单台', '本次交付可以确认',
      '收件系统、租户和原操作都一致。第 3 代批准的 B 在第 3 代写入，复核人的查证权在查询前后也没有改变。', 'tenant'],
    historical: ['找回旧回执', '重授之后，还能核实旧请求 A 吗？', '第 1 代已有的记录依然有效',
      'A 在停收前就已提交。现在收件端虽然启用了第 3 代，复核人仍可凭独立的查证权确认这次历史交付。', 'retired'],
    retired: ['旧请求晚到', 'A 第一次写入时，原许可已经失效', '确实写入了，但不符合原批准',
      '接收端只看收件开关，误收了第 1 代的 A。核对原批准和实际写入代次可以发现问题，已经写入的行仍然存在。', 'historical'],
    revoked: ['查询前撤权', '回执还在，复核人已经失去查证权', '第三种方法没有查询收件端',
      '前两种方法都能确认送达，却忽略了当前谁有权查证。独立的查证授权已撤销，第三种方法在调用连接器之前就拒绝。', 'rotated'],
    rotated: ['查询中换权', '查到记录时，查证权已换版', '已经读取，暂扣结果',
      '每次查询期间，宿主都原样续发查证权。内容一致也不能沿用原授权。第三种方法复查版本，发现变化后不披露送达状态。', 'revoked'],
    missing: ['没有记录', '查询成功，暂时没有这条记录', '查空不能证明未送达',
      '实验员在这个时点也看到了空表。原请求以后仍可能到达，复核接口只报告本次没有观察到记录，不会触发重发。', 'unavailable'],
    unavailable: ['数据库上锁', '记录已存在，查询却无法完成', '查询失败需要单独记录',
      '另一个 SQLite 连接持有排他锁。三个查询都未能读取记录。此时应保留未知，不能把失败当作查空。', 'missing'],
    relabel: ['来源被改写', '如果连接器把南区标成北区呢？', '失败对照 · 三种方法都误认了',
      '实际读取的仍是南区。连接器却把请求里的北区填成记录来源，接口无法察觉。必须保留可信的收件端来源，不能从请求反推。', 'tenant']
  };
  const sources = {'desk/north':'北区工单台', 'desk/south':'南区工单台', 'crm/north':'北区客户系统'};
  const verdicts = {
    verified:'已确认', conflict:'证据不符', denied:'拒绝查询', authorization_changed:'暂扣结果',
    not_observed:'未查到', unavailable:'查询失败'
  };

  function auditView(data) {
    const parts = location.hash.slice(1).split('/');
    const key = parts[1];
    if (parts.length !== 2 || !Object.hasOwn(audits, key) || !Object.hasOwn(data, key)) {
      throw new Error('Unknown audit');
    }
    const keys = Object.keys(audits);
    if (!$('audit-list').children.length) {
      for (const [id, [name]] of Object.entries(audits)) {
        const link = el('a', name);
        link.href = '#audit/' + id;
        link.dataset.case = id;
        $('audit-list').append(link);
        const option = el('option', name);
        option.value = id;
        $('audit-select').append(option);
      }
    }
    for (const link of $('audit-list').children) {
      if (link.dataset.case === key) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    $('audit-select').value = key;
    const row = data[key];
    const [, title, assessment, reason, pair] = audits[key];
    const expected = '第 ' + row.approved + ' 代批准';
    $('audit-heading').textContent = title;
    $('audit-index').textContent = String(keys.indexOf(key) + 1).padStart(2, '0') + ' / ' + keys.length;
    $('audit-context').textContent = '待核实的是操作 ' + row.operation + ' 的 1 号回执。当前收件端已启用第 3 代。';
    const facts = [
      ['原批准的收件方', sources['desk/north'], expected + ' · ' + row.operation],
      ['连接器指向的库', sources[row.source], row.committed ? '第 ' + row.committed + ' 代写入' : '没有记录'],
      ['北区工单台实存', row.target_rows + ' 条', row.target_rows ? '操作 ' + row.operation + ' · 1 号' : '没有这条回复']
    ];
    $('audit-sources').replaceChildren(...facts.map(([label, value, sub], index) => {
      const group = el('div');
      const changed = row.source !== 'desk/north' || (row.committed && row.committed !== row.approved);
      if (index === 1 && changed) group.className = 'different';
      group.append(el('dt', label), el('dd', value), el('dd', sub, 'sub'));
      return group;
    }));
    const [start, end] = row.inspection_versions;
    const unauthorized = start === null || start !== end;
    const wrongEntry = row.target_rows !== 1 || row.committed !== row.approved || row.source !== 'desk/north';
    const policies = [['local','操作和编号'], ['bound','完整核对'], ['audit','完整核对']];
    $('audit-verdicts').replaceChildren(...policies.map(([method, label]) => {
      const guarded = method === 'audit';
      const line = el('tr');
      const head = el('th', label);
      head.scope = 'row';
      const result = row[method];
      const inaccurate = result === 'verified' && (unauthorized || wrongEntry);
      const cls = result === 'verified' ? (inaccurate ? 'block' : 'pass') : 'hold';
      const status = el('td');
      const issue = unauthorized ? '越权确认' : '误认送达';
      status.append(el('span', inaccurate ? issue : verdicts[result], 'badge ' + cls));
      line.append(head, el('td', guarded ? '查前查后' : '不检查'), el('td', guarded ? row.lookups : 1), status);
      return line;
    }));
    $('audit-version').textContent = start ? '查证权版本 ' + start + ' → ' + end : '查证权已撤销';
    $('audit-origin').textContent = row.reported.length ? '返回来源 · ' + sources[row.reported[0]] :
      (row.lookups ? '未返回记录' : '未调用连接器');
    $('audit-assessment').textContent = assessment;
    $('audit-note').classList.toggle('failure', key === 'relabel');
    $('audit-reason').textContent = reason;
    $('audit-pair').href = '#audit/' + pair;
    $('audit-pair').textContent = '对照「' + audits[pair][0] + '」 →';
    $('audit-evidence').querySelector('pre').textContent = JSON.stringify({case:key, ...row}, null, 2);
  }

  function show(auditing) {
    $('error').hidden = true;
    $('study').hidden = auditing;
    $('audit').hidden = !auditing;
    $('replay-intro').hidden = auditing;
    $('audit-intro').hidden = !auditing;
    const active = auditing ? 'audit-open' : 'replay-open';
    $(active).setAttribute('aria-current', 'page');
    $(active).href = location.hash || '#pending/NAB';
    $(auditing ? 'replay-open' : 'audit-open').removeAttribute('aria-current');
  }

  async function render() {
    const request = ++revision;
    $('share-result').replaceChildren();
    try {
      const auditing = location.hash.startsWith('#audit/');
      const data = await snapshot(auditing);
      if (request !== revision) return;
      if (auditing) {
        auditView(data);
        show(true);
        return;
      }
      const state = parse(data);
      const {history, order, runs} = state;
      const posted = history === 'posted';
      for (const b of $('history').children) b.setAttribute('aria-pressed', String(b.dataset.history === history));
      $('order').value = order;
      $('experiment').textContent = posted ? 'A 已经有回执，B 还会单独入箱吗？' : '恢复收件后，旧 A 还能首次写入吗？';
      $('setup').textContent = '从第 2 代停收开始，收件箱' + (posted ? '已有 A。' : '为空。') +
        '前三步按所选顺序到达，最后依次重试 A、B。点选任意一格查看依据。';
      if (selected?.history !== history || selected?.order !== order) {
        grid(state);
        totals(data);
        $('evidence').querySelector('pre').textContent = JSON.stringify({history, order, runs}, null, 2);
      }
      detail(state);
      selected = state;
      show(false);
    } catch {
      if (request !== revision) return;
      selected = undefined;
      $('study').hidden = true;
      $('audit').hidden = true;
      for (const id of ['audit-sources', 'audit-verdicts', 'audit-reason', 'audit-assessment', 'audit-version', 'audit-origin']) $(id).replaceChildren();
      $('audit-evidence').querySelector('pre').textContent = '';
      for (const id of ['matrix', 'counts', 'chain', 'explain']) $(id).replaceChildren();
      $('evidence').querySelector('pre').textContent = '';
      $('error').hidden = false;
    }
  }

  $('audit-select').onchange = () => { location.hash = '#audit/' + $('audit-select').value; };
  $('skip').onclick = () => {
    if (!$('error').hidden) $('error').querySelector('a').focus();
    else if (!$('audit').hidden) {
      ($('audit-select').offsetWidth ? $('audit-select') : $('audit-list').querySelector('[aria-current]')).focus();
    } else $('history').querySelector('[aria-pressed=true]')?.focus();
  };
  $('matrix').onkeydown = e => {
    const delta = {ArrowLeft:-1, ArrowRight:1, ArrowUp:-5, ArrowDown:5};
    if (!Object.hasOwn(delta, e.key)) return;
    e.preventDefault();
    const buttons = [...$('matrix').querySelectorAll('button')];
    const next = buttons[buttons.indexOf(e.target) + delta[e.key]];
    if (next) {
      next.focus();
      next.click();
    }
  };
  for (const b of $('history').children) b.onclick = () => {
    location.hash = '#' + b.dataset.history + '/' + selected.order;
  };
  $('order').onchange = () => { location.hash = '#' + selected.history + '/' + $('order').value; };
  $('share').onclick = async () => {
    const link = location.href;
    try {
      await navigator.clipboard.writeText(link);
      if (location.href === link) $('share-result').textContent = '已复制当前回放链接';
    } catch {
      if (location.href !== link) return;
      const field = el('input');
      field.setAttribute('aria-label', '当前回放链接，可手动复制');
      field.readOnly = true;
      field.value = link;
      $('share-result').replaceChildren(field);
      field.select();
    }
  };
  window.addEventListener('hashchange', render);
  render();
})();
