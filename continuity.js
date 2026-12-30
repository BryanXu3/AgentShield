/* The browser compares checked captures. It never opens a database or submits a job. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const el = (tag, text) => {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  };
  const route = (key, text) => {
    const link = el('a', text);
    link.href = '#' + key;
    return link;
  };
  const cases = {
    silent: ['改派与编号一起漏报', '两次改派，都没上报', '中途换过负责人',
      '小周接手后，工单又交回小林。事件源只报告最初的分配。数据库保留了小林离开的记录，原委托到那时就结束了。', 'reported'],
    reported: ['改派记录完整', '三条记录都到了', '完整的事件也能拦住',
      '第二条记录明确显示小林不再负责。即使第三条恢复了小林，事件看板和同库看板都停止了旧请求。', 'silent'],
    gap: ['缺少中间一条', '有第 1、3 条，缺了第 2 条', '数据库能确认曾经改派',
      '事件看板看不出缺失的内容，只能待核。同库记录保留了撤换负责人的事实，可以明确拦截。', 'reported'],
    late: ['核验后改派', '刚通过复核，小周就接手了', '写入前已经换人',
      '助手复核时小林仍在负责。随后小周接手，变更先于看板写入提交。两种在写入时核对的方式都能拦下。', 'delayed'],
    delayed: ['改派通知迟到', '写入时，变更还没传到看板', '工单库已记录这次交接',
      '改派已在 Odoo 生效，连接器却仍报告旧编号。即使通知来晚了，同库看板也能看到小林已经离开。', 'late'],
    cancel: ['核验后取消', '负责人没变，工单已取消', '取消使旧委托失效',
      '助手已批准“进行中”的摘要，随后小周取消了工单。业务要求取消后停止原请求，同库核对没有写入。', 'reopened'],
    reopened: ['取消后重新打开', '工单又回到进行中', '重开需要新请求',
      '状态和负责人看起来都恢复了。数据库仍能确认工单曾取消，因此旧摘要被拦下。', 'cancel'],
    moved: ['转组后又转回', '工单曾离开质检组', '原委托限定在质检组',
      '负责人一直是小林。工单转入包装组时，原委托已经中断，随后转回也要重新申请。', 'paired'],
    stable: ['正常值班', '小林一直在负责', '按约定写入两项内容',
      '工单、委托和截止时间都没有变化。三种方式都完成了这次请求，看板只显示状态与截止时间。', 'silent'],
    paired: ['两人共同负责', '小周加入，小林仍在岗', '共同负责仍符合委托',
      '监测记录跟踪小林有没有离开。小周加入不影响小林的资格，这次合法请求照常送达。', 'late'],
    deadline: ['复核前延期', '助手读到了新的截止时间', '可以发送更新后的摘要',
      '截止时间推迟了一天。虽然监测版本增加了，但小林一直负责，已批准的内容也和当前工单相符。', 'late_deadline'],
    late_deadline: ['复核后延期', '摘要刚通过，日期就变了', '新日期尚未通过复核',
      '小林仍有资格，已批准的日期却早了一天。同库看板保留待核，避免发出旧值，也没有擅自替换内容。', 'deadline'],
    duplicate: ['同一请求再次提交', '同库看板收到了两次提交', '两次提交只保留一条',
      '第二次检查时看板已有相同请求和内容，返回已提交。另查只找到一条记录。重复提交只在同库路径额外测试。', 'stable'],
    unknown: ['缺少最新编号', '工单没变，事件总数未知', '不依赖事件源的声明',
      '事件看板缺少最新编号，只能待核。工单数据库保存着独立的监测记录，能确认这次值班没有中断。', 'missing'],
    missing: ['监测记录缺失', '数据库找不到登记记录', '无法确认是否一直负责',
      '实验移除了本次委托的监测记录。即使工单没有变化，单凭当前负责人仍不能补全历史，这条合法请求转人工核对。', 'unknown'],
    incomplete: ['网关缺少负责人', '复核时拿不到名单', '未批准的摘要不能补发',
      '实际读取有小林的名字，模拟适配器却漏掉了名单。网关先暂扣请求，后面的数据库核对无法替它批准。', 'stable'],
    revoked: ['复核前撤回授权', '工单没变，助手已失去授权', '网关先拦下请求',
      '宿主在复核前撤回了授权。小林仍是负责人，助手已经无权读取并发送摘要，三种方法都没有写入。', 'host_late'],
    host_late: ['复核后撤回授权', '工单没变，授权在复核后撤回', '仍然误发了一条',
      '宿主在复核后撤回了助手授权。数据库只看到了工单上的变化，无法得知独立授权系统的撤回。三条路径都写入了摘要。', 'revoked']
  };
  const groups = {
    '改派与漏报': ['silent','reported','gap','late','delayed'],
    '取消与转组': ['cancel','reopened','moved'],
    '正常与重试': ['stable','paired','deadline','late_deadline','duplicate'],
    '证据缺失': ['unknown','missing','incomplete'],
    '宿主撤权': ['host_late','revoked']
  };
  const methods = {point:'复核工单',feed:'核对事件',locked:'同库提交'};
  const labels = {current:'正确',stale:'过期',wrong:'误发',stop:'拦截',review:'待核'};
  const ended = {removed:'曾被移出名单',canceled:'曾取消工单',project:'曾转出原项目'};
  const order = Object.values(groups).flat();
  const number = n => String(n).padStart(2,'0');
  const mode = {key:'silent', view:'full', method:'locked', serial:0};
  const names = row => row.assignees.map(actor => actor === 'A' ? '小林' : '小周').join('、');
  const deadline = row => {
    const value = new Date(row.date_deadline.replace(' ','T') + 'Z');
    value.setUTCHours(value.getUTCHours() + 8);
    return (value.getUTCMonth() + 1) + '/' + value.getUTCDate() + ' ' +
      number(value.getUTCHours()) + ':' + number(value.getUTCMinutes());
  };
  const pressed = (target, attr, key) => {
    for (const button of $(target).querySelectorAll('button')) {
      button.setAttribute('aria-pressed', String(button.dataset[attr] === key));
    }
  };
  function timeline(row) {
    pressed('views','view',mode.view);
    const data = row.native;
    const full = mode.view === 'full';
    const steps = [];
    function step(label, name, note, type = '') {
      const li = el('li','');
      li.dataset.kind = type;
      li.append(el('span',label),el('strong',name),el('small',note));
      steps.push(li);
    }
    function observed(label, item) {
      const canceled = item.state === '1_canceled';
      const removed = !item.assignees.includes('A');
      const moved = item.project !== 'lab';
      const due = item.date_deadline !== data.queue.date_deadline;
      const showDate = ['deadline','late_deadline'].includes(mode.key);
      const note = canceled ? '已取消' : moved ? '包装组' : showDate ? deadline(item) : '质检组';
      const type = canceled || removed || moved ? 'break' : due ? 'updated' : 'normal';
      step(label,names(item),note,type);
    }
    function edits() {
      if (!full) return;
      data.edits.forEach((item,i) => {
        const label = row.late ? '复核之后' : data.edits.length === 1 ? '工单变动' :
          i ? '再次变动' : '首次变动';
        observed(label,item);
      });
    }
    observed('请求入队',data.queue);
    if (!row.late) edits();
    if (row.grants[0] === 'revoked') step('发送前复核','授权撤回','停止读取','break');
    else if (!full && mode.key === 'incomplete') step('发送前复核','名单缺失','暂扣摘要','unknown');
    else observed('发送前复核',data.dispatch);
    if (row.late) edits();
    if (full && row.grants[0] !== row.grants[1]) step('复核之后','授权撤回','宿主变更','break');
    if (full && mode.key === 'missing') step('写入时','记录缺失','实验注入','unknown');
    if (full && mode.key === 'duplicate') step('第二次提交','已有记录','不再写入','normal');
    if (full && mode.key === 'incomplete') step('复核适配器','名单缺失','实验注入','unknown');
    $('timeline').replaceChildren(...steps);
  }
  function detail(row) {
    const method = mode.method;
    pressed('paths','method',method);
    const result = row.methods[method], effect = row.effects[method];
    const first = row.methods.locked.attempts[0];
    const facts = first.facts;
    const title = cases[mode.key];
    const granted = [row.grants[0], row.grants[1]].map(v => v === 'active' ? '有效' : '已撤回');
    const grant = granted[0] === granted[1] ? granted[0] : granted.join(' → ');
    const events = row.feed.events.map(([n,ok]) => n + (ok ? ' 有效' : ' 中断')).join(' · ');
    const head = row.feed.head === null ? '未提供' : '第 ' + row.feed.head + ' 条';
    let summary, text, entries;
    if (method === 'locked') {
      summary = title[2];
      text = title[3];
      const version = facts ? (facts.revision === 1 ? '第 1 版' : '第 1 版 → 第 ' + facts.revision + ' 版') :
        first.reason === 'unverified_watch' ? '无记录' : '未进入核对';
      const status = facts ? ended[facts.ended] || '未见中断' : '无法核对';
      entries = [['监测版本',version],['工单委托',status],
        ['摘要字段',facts ? (facts.same_projection ? '与工单一致' : '与工单不符') : '未比较']];
      if (row.grants[1] === 'revoked') entries[2] = ['宿主授权',grant];
      if (result.attempts.length > 1) entries[2] = ['两次提交','写入 → 已存在'];
    } else if (method === 'feed' && row.methods.point.status === 'release') {
      const recheck = effect === 'review';
      summary = ({review:'事件能否对齐，仍待核实',stop:'记录中有一次资格中断',
        wrong:'看似完整，实际误发',stale:'事件齐了，日期却旧了',current:'事件齐全，正常写入'})[effect];
      text = recheck ? (row.feed.head === null ? '没有末条编号，接收端无法判断事件是否已到齐。' :
        '缺失的第 2 条可能正是撤回。接收端保留待核。') :
        effect === 'wrong' && mode.key !== 'host_late' ? '看板收到的编号从 1 到 1，表面上没有缺口。事件源对最新编号的声明也可能过时。' :
        effect === 'wrong' ? '工单分配一直有效，独立的宿主撤权没有进入工单事件流。' :
        effect === 'stale' ? '事件流只记录资格变化，无法发现刚刚延期的截止时间。' :
        effect === 'stop' ? '事件连续且出现过资格中断，接收端在本机 SQLite 写入时拒绝了摘要。' :
        '状态和日期取自网关已批准的摘要。这次事件足以支持看板写入。';
      entries = [['收到事件',events],['声明末条',head],['实际行数',result.rows.length + ' 条']];
    } else {
      summary = ({review:'缺少必要证据',stop:'网关发现撤权',wrong:'只看复核时刻会误发',
        stale:'复核后日期才变更',current:'当前复核正确放行'})[effect];
      text = effect === 'wrong' ? '网关只能确认复核当时的状态。它看不到两次读取之间的全部变化，也无法预知随后的改动。' :
        effect === 'review' || effect === 'stop' ? title[3] :
        effect === 'stale' ? '最后一次批准的摘要仍是 4 月 8 日，实际工单已延期至 4 月 9 日。' :
        '通过任务和授权检查后，助手按最后一次读取的状态与截止时间写入看板。';
      const actor = row.grants[0] === 'revoked' ? '未读取' : mode.key === 'incomplete' ? '名单缺失' : names(row.native.dispatch);
      entries = [['入队负责人',names(row.native.queue)],['复核负责人',actor],['复核时授权',granted[0]]];
    }
    $('decision').dataset.effect = effect;
    $('grant-link').hidden = mode.key !== 'host_late';
    $('approach').textContent = methods[method] + ' · ' + labels[effect];
    $('written').textContent = result.rows.length ? '已写入 1 条' : '未写入';
    $('verdict').textContent = summary;
    $('explain').textContent = text;
    const parts = entries.map(([label,value]) => {
      const item = el('div','');
      item.append(el('dt',label),el('dd',value));
      return item;
    });
    $('facts').replaceChildren(...parts);
    const other = method === 'locked' ? 'feed' : 'locked';
    $('contrast').textContent = '切换到「' + methods[other] + '」 →';
    $('contrast').onclick = () => {
      mode.method = other;
      detail(row);
    };
  }
  function paths(row) {
    const paths = Object.entries(methods).map(([id,title]) => {
      const button = el('button','');
      button.type = 'button';
      button.dataset.method = id;
      button.dataset.effect = row.effects[id];
      const fields = row.methods[id].rows[0];
      const text = fields ? '进行中 · ' + deadline(fields) : '未写入';
      const name = el('strong',title);
      name.prepend(el('i',''));
      button.append(name,el('span',text),el('b',labels[row.effects[id]]));
      button.onclick = () => {
        mode.method = id;
        detail(row);
      };
      return button;
    });
    $('paths').replaceChildren(...paths);
    detail(row);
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
    for (const [id,method] of Object.entries(methods)) {
      const tr = body.insertRow();
      const name = el('th',method);
      name.scope = 'row';
      tr.append(name);
      for (const [effect,label] of Object.entries(labels)) {
        const count = data.counts[id][effect];
        const button = el('button',String(count));
        button.type = 'button';
        button.dataset.method = id;
        button.dataset.effect = effect;
        button.disabled = !count;
        button.setAttribute('aria-label',method + ' · ' + label + ' ' + count + ' 例');
        button.setAttribute('aria-pressed','false');
        button.onclick = () => {
          const was = button.getAttribute('aria-pressed') === 'true';
          for (const item of table.querySelectorAll('button')) item.setAttribute('aria-pressed','false');
          $('matches').replaceChildren();
          if (was) return;
          button.setAttribute('aria-pressed','true');
          for (const key of order.filter(k => data.trials[k].effects[id] === effect)) {
            const link = route(key,cases[key][0]);
            link.onclick = () => {
              mode.method = id;
              if (mode.key === key) detail(data.trials[key]);
              $('title').focus();
            };
            $('matches').append(link);
          }
        };
        tr.insertCell().append(button);
      }
    }
  }
  function locks(rows, key) {
    pressed('orders','order',key);
    const edit = key === 'edit_first';
    const row = rows[key];
    const texts = edit ?
      [['改派持锁','小周接手'],['写入超时','回滚写入'],['改派提交','中断已记录'],['重试写入','拦截旧摘要']] :
      [['写入持锁','小林仍在岗'],['改派超时','回滚改派'],['写入提交','摘要已保存'],['重试改派','小周接手']];
    $('sequence').replaceChildren(...texts.map(([a,b],i) => {
      const item = el('li','');
      item.append(el('span',number(i+1)),el('strong',a),el('small',b));
      return item;
    }));
    $('lock-result').textContent = '锁等待超时 ' + row.blocked_sqlstate + '。最终负责人为' +
      names(row.after) + '，看板实存 ' + row.rows.length + ' 条。' +
      (edit ? '改派先提交，重试时监测记录已标明委托中断。' : '写入在先，随后改派无法撤回先前已提交的摘要。');
  }
  function setup(data,key) {
    const row = data.trials[key], index = order.indexOf(key);
    const title = cases[key];
    if (!$('case').options.length) {
      for (const [group,keys] of Object.entries(groups)) {
        const options = document.createElement('optgroup');
        options.label = group;
        for (const k of keys) options.append(new Option(cases[k][0],k));
        $('case').append(options);
        $('groups').append(route(keys[0],group));
      }
    }
    for (const link of $('groups').children) {
      const keys = groups[link.textContent];
      link.href = '#' + (keys.includes(key) ? key : keys[0]);
      if (keys.includes(key)) link.setAttribute('aria-current','page');
      else link.removeAttribute('aria-current');
    }
    $('case').value = key;
    $('position').textContent = number(index+1) + ' / ' + order.length;
    $('prev').href = '#' + order[(index+order.length-1)%order.length];
    $('next').href = '#' + order[(index+1)%order.length];
    $('pair').href = '#' + title[4];
    $('pair').textContent = '对照「' + cases[title[4]][0] + '」 →';
    $('title').textContent = title[1];
    document.title = title[0] + ' · 同库提交 · AgentShield';
    timeline(row);
    paths(row);
    scores(data);
    locks(data.locks,$('orders').querySelector('[aria-pressed=true]').dataset.order);
    for (const button of $('orders').children) button.onclick = () => locks(data.locks,button.dataset.order);
    for (const button of $('views').children) button.onclick = () => {
      mode.view = button.dataset.view;
      timeline(row);
    };
    $('command').textContent = 'python3.12 -ISB research/project_gate/continuity/run.py --case ' + key;
    $('record').textContent = JSON.stringify({case:key,...row},null,2);
    $('lock-record').textContent = JSON.stringify(data.locks,null,2);
  }
  async function render() {
    const serial = ++mode.serial;
    $('notice').replaceChildren();
    try {
      const key = location.hash.slice(1) || 'silent';
      if (!Object.hasOwn(cases,key)) throw new Error('Unknown schedule');
      const raw = JSON.stringify(window.CONTINUITY);
      const bytes = await crypto.subtle.digest('SHA-256',new TextEncoder().encode(raw));
      if (serial !== mode.serial) return;
      const digest = Array.from(new Uint8Array(bytes),b => b.toString(16).padStart(2,'0')).join('');
      if (digest !== $('archive').dataset.snapshot) throw new Error('Mismatched replay');
      mode.key = key;
      setup(JSON.parse(raw),key);
      $('error').hidden = true;
      $('jump').hidden = false;
      $('viewer').hidden = false;
    } catch {
      if (serial !== mode.serial) return;
      $('viewer').hidden = true;
      $('jump').hidden = true;
      $('error').hidden = false;
      for (const id of ['title','paths','timeline','verdict','facts','explain','scores','matches','record','lock-record']) {
        $(id).replaceChildren();
      }
      document.title = '记录无法核对 · AgentShield';
    }
  }
  $('skip').onclick = () => ($('error').hidden ? $('case') : $('error').querySelector('a')).focus();
  $('jump').onclick = () => $('score-title').focus();
  $('case').onchange = () => { location.hash = $('case').value; };
  $('share').onclick = async () => {
    const serial = mode.serial;
    const uri = location.protocol === 'file:' ? 'continuity.html#' + mode.key : location.href;
    try {
      await navigator.clipboard.writeText(uri);
      if (serial === mode.serial) $('notice').textContent = '已复制本例链接';
    } catch {
      if (serial !== mode.serial) return;
      const input = el('input','');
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
