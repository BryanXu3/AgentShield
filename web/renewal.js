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
  async function snapshot() {
    const raw = JSON.stringify(window.RENEWAL);
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(raw));
    const hex = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, '0')).join('');
    if (hex !== $('renewal-data').dataset.snapshot) throw new Error('Unpaired files');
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

  async function render() {
    const request = ++revision;
    $('share-result').replaceChildren();
    try {
      const data = await snapshot();
      if (request !== revision) return;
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
      $('error').hidden = true;
      $('study').hidden = false;
    } catch {
      if (request !== revision) return;
      selected = undefined;
      $('study').hidden = true;
      for (const id of ['matrix', 'counts', 'chain', 'explain']) $(id).replaceChildren();
      $('evidence').querySelector('pre').textContent = '';
      $('error').hidden = false;
    }
  }

  $('skip').onclick = () => ($('study').hidden ? $('error').querySelector('a') :
    $('history').querySelector('[aria-pressed=true]')).focus();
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
