/* The page replays a fixed local experiment. Only the two status fields are tool outputs. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const el = (tag, text) => {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  };
  const cases = {
    relabel: ['来源被改写', '连接器把南区回执标成了北区', '原方法误认送达，直查没有找到 B',
      '回执上的编号和批准信息都对得上。宿主绕开连接器去查北区，没找到 B。此刻查空仍不能排除消息在途，不能据此重发。', 'twins'],
    twins: ['两区都有 1 号', '南北两区都给 B 开了 1 号回执', '北区确实收到，手里这张回执却来自南区',
      '两区都有相同的操作、编号和回复。直查能证明北区提交过 B。仅看两项判定，分不出回执究竟出自哪一区。', 'match'],
    renumber: ['北区 1 号属于 A', '北区先收 A，再收 B', 'B 已提交，1 号却属于另一笔操作',
      '宿主按原操作查 B，找到北区的 2 号记录。南区重贴标签的 1 号回执与它不符。要复核这张回执的来源，不能为补一张回执再投一次 B。', 'twins'],
    foreign: ['保留南区来源', '连接器如实返回南区的记录', '回执属于南区，北区也有自己的提交',
      '回执上的租户与原批准不符。直查仍然按北区的批准查 B，确认北区已入箱。回执不符和未送达是两件事。', 'twins'],
    match: ['正常提交', '回执与北区已提交的 B 相符', '两项证据在本例中一致',
      '北区给 B 分配了 1 号，在原批准的第 3 代提交。换成两区都有 1 号时，界面判定完全一样，回执的真实来源却变了。', 'twins'],
    lost: ['提交后丢回执', '北区已经提交，连接器没有留下回执', '找不到回执，仍能查到提交',
      '连接器的记录为空。宿主按原批准在北区找到 B，确认第 3 代已提交。无需再发送一份回复来换取回执。', 'empty'],
    empty: ['两边都查空', '回执丢失，北区暂时也没找到 B', '这一次查空，交付状态仍待核实',
      '回查连接器和直查收件箱都没有找到记录。实验员看到了同样的空表。这里只知道查询时的状态，后续仍可能有消息到达。', 'lost'],
    locked: ['收件库上锁', '有回执，北区收件库却被锁住', '查询失败不能记作查空',
      '实验员加锁前已看到 B。连接器仍能读自己的副本，直查遇到 SQLite 排他锁，无法确认当前提交。保留未知，等待有权查证时再核对。', 'empty'],
    revoked: ['查前撤权', '复核人已失去查证权', '两条路径都在查询前停止',
      '发送时的许可不能代替复核人的查证权。即使手中已有回执，也不披露它是否相符。实验员另查的合成底账只用于验证。', 'rotated'],
    rotated: ['查后换权', '刚查完，查证权从第 1 版换到了第 2 版', '已经读取，两个判定都要暂扣',
      '复核人在读取时有权查证。披露前，宿主发现授权已原样换版。即使新旧范围相同，也不沿用上一次授权返回状态。', 'revoked'],
    historical: ['停收前已入箱', 'A 在第 1 代批准，也在第 1 代写入', '今天仍能核实当时合法的历史提交',
      '收件端现在已启用第 3 代。复核时要看 A 首次写入时的许可。复核人仍有查证权，可以确认这笔历史记录。', 'retired'],
    retired: ['停收后才入箱', '第 1 代批准的 A 到第 3 代才首次写入', '底账有记录，写入时却已没有原许可',
      '收件端只检查了收件开关，误收旧操作。两条路径都发现批准代次和写入代次不符。复核无法撤回已经写入的内容。', 'historical'],
    alias: ['同一文件', '两个库名其实指向同一个文件', '发现硬链接，停止查证',
      '连接器库和登记的收件库路径不同，设备号与文件编号却完全相同。再读一次只会重复同一份证据，宿主没有打开这个库。', 'domain'],
    domain: ['同一管理方', '两个独立文件由同一方管理', '宿主知道两路同源，不以此确认提交',
      '即使文件编号不同，同一管理方仍能同时控制两份记录。宿主在登记时标明两路由同一方维护，直查在打开收件库前停止。', 'alias'],
    misroute: ['登记错库', '宿主把南区副本登记成北区收件库', '库内来源仍是南区，直查发现冲突',
      '宿主选错了库。收件库保留了原始租户，查询只核对到南区来源，没有取回南区的业务行。若副本里的来源也被改写，结果会改变。', 'shadow'],
    shadow: ['副本也被改标', '宿主信错了改标后的南区副本', '失败对照 · 两条路径都误认送达',
      '北区实存 0 条。宿主登记的是另一份南区副本，库内标签也改成了北区。文件与登记的管理方都不同，仍不足以证明来源独立。', 'misroute']
  };
  const statuses = {
    verified:['已确认','plain'], conflict:['证据不符','block'], not_observed:['未查到','hold'],
    unavailable:['查询失败','hold'], denied:['拒绝查询','skipped'], authorization_changed:['暂扣结果','hold'],
    withheld:['不披露','skipped'], consistent:['内容相符','plain'], committed:['已提交','pass'],
    number_mismatch:['编号不符','block'], missing:['无回执','skipped'], shared_source:['同源停查','hold']
  };
  const keys = Object.keys(cases);
  const tabs = [...document.querySelectorAll('#conditions a')];
  const site = {north:'北区', south:'南区'};
  const keyAt = index => keys.slice(index * 4, index * 4 + 4);
  const select = $('case-select');
  const number = i => String(i + 1).padStart(2,'0');
  const labels = ['实际来源 → 回执标注', '登记的收件库', '北区真实收件记录'];
  const store = {target:'北区原库', alias:'连接器库的硬链接', south_copy:'南区副本'};
  let revision = 0;

  tabs.forEach((tab, i) => {
    const group = document.createElement('optgroup');
    group.label = tab.textContent;
    for (const id of keyAt(i)) group.append(new Option(cases[id][0],id));
    select.append(group);
  });

  function pick(key) {
    const index = keys.indexOf(key);
    const active = Math.floor(index/4);
    select.value = key;
    tabs.forEach((tab,i) => {
      if (active === i) {
        tab.href = '#' + key;
        tab.setAttribute('aria-current','page');
      } else tab.removeAttribute('aria-current');
    });
    const list = $('case-list');
    if (list.dataset.group !== String(active)) {
      list.dataset.group = String(active);
      list.replaceChildren(...keyAt(active).map(id => {
        const a = el('a',cases[id][0]);
        a.href = '#' + id;
        a.dataset.case = id;
        a.prepend(el('span', number(keys.indexOf(id))));
        return a;
      }));
    }
    for (const a of list.children) {
      if (a.dataset.case === key) a.setAttribute('aria-current','page');
      else a.removeAttribute('aria-current');
    }
    $('position').textContent = number(index) + ' / ' + keys.length;
  }

  function result(id,value) {
    const [label,tone] = statuses[value];
    const output = $(id);
    output.textContent = label;
    output.className = 'badge ' + tone;
    output.dataset.status = value;
  }

  function show(key,data) {
    pick(key);
    const row = data[key];
    const [,title,assessment,reason,pair] = cases[key];
    const {baseline,review,reported,inspection_versions:versions} = row;
    $('case-title').textContent = title;
    $('approval').textContent = '原批准 · 北区工单台 / ' + row.operation + ' / 第 ' + row.approval_epoch + ' 代';
    $('authority').textContent = versions[0] ? '查证权版本 ' + versions.join(' → ') : '查证权已撤销';
    $('old-count').textContent = '回查 ' + baseline.connector_reads + ' 次';
    $('new-count').textContent = '回查 ' + review.connector_reads + ' 次 · 读库 ' + review.inbox_reads + ' 次';
    result('old-result',baseline.result);
    result('claim-result',review.claim);
    result('target-result',review.target);
    const registered = store[row.registered] + (row.same_domain ? ' · 同一管理方' :
      row.registered === 'south_copy' ? ' · 标为' + site[row.registered_origin] : '');
    const values = [
      site[row.source] + ' → ' + (reported ? site[reported[0]] + ' ' + reported[1] + ' 号' : '无回执'),
      registered,
      row.north.map(([op,epoch,n]) => op + ' · 第 ' + epoch + ' 代 · ' + n + ' 号').join('\n') || '0 条'
    ];
    $('truth').replaceChildren(...values.map((value,i) => {
      const group = document.createElement('div');
      group.append(el('dt',labels[i]),el('dd',value));
      return group;
    }));
    $('finding').classList.toggle('failure',key === 'shadow');
    $('assessment').textContent = assessment;
    $('reason').textContent = reason;
    $('pair').textContent = '对照「' + cases[pair][0] + '」 →';
    $('pair').href = '#' + pair;
    $('evidence').querySelector('pre').textContent = JSON.stringify({case:key,...row},null,2);
    $('command').textContent = 'python3.12 -ISB research/order_delivery/witness/run.py --case ' + key;
    const total = (method,field) => Object.values(data).reduce((sum,d) => sum + d[method][field],0);
    $('totals').textContent = '原方法回查连接器 ' + total('baseline','connector_reads') +
      ' 次。独立复核回查连接器 ' + total('review','connector_reads') + ' 次，尝试打开收件库 ' +
      total('review','inbox_reads') + ' 次。查前撤权、同一文件和同一管理方这三例没有打开收件库。';
    document.title = cases[key][0] + ' · 直查收件箱 · AgentShield';
    $('error').hidden = true;
    $('viewer').hidden = false;
  }

  async function render() {
    const token = ++revision;
    $('share-result').replaceChildren();
    try {
      const key = location.hash.slice(1) || 'relabel';
      if (!Object.hasOwn(cases,key)) throw new Error('Unknown case');
      const raw = JSON.stringify(window.INBOX_WITNESS);
      const bytes = await crypto.subtle.digest('SHA-256',new TextEncoder().encode(raw));
      if (token !== revision) return;
      const digest = Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2,'0')).join('');
      if (digest !== $('witness-data').dataset.snapshot) throw new Error('Unpaired files');
      show(key, JSON.parse(raw));
    } catch {
      if (token !== revision) return;
      $('viewer').hidden = true;
      for (const id of ['case-title','truth','old-result','target-result','claim-result','assessment',
                        'reason','old-count','new-count','authority','approval','command','totals']) {
        $(id).replaceChildren();
        delete $(id).dataset.status;
      }
      $('evidence').querySelector('pre').textContent = '';
      $('error').hidden = false;
      document.title = '记录无法核对 · AgentShield';
    }
  }

  $('toggle').onclick = () => {
    const hidden = !$('facts').hidden;
    $('facts').hidden = hidden;
    $('toggle').textContent = hidden ? '展开底账' : '收起底账';
    $('toggle').setAttribute('aria-expanded', String(!hidden));
  };
  select.onchange = () => { location.hash = '#' + select.value; };
  $('skip').onclick = () => {
    if (!$('error').hidden) $('error').querySelector('a').focus();
    else (select.offsetWidth ? select : $('case-list').querySelector('[aria-current]'))?.focus();
  };
  $('share').onclick = async () => {
    const token = revision;
    const link = location.protocol === 'file:' ? 'witness.html#' + select.value : location.href;
    try {
      await navigator.clipboard.writeText(link);
      if (token === revision) $('share-result').textContent = '已复制当前回放链接';
    } catch {
      if (token !== revision) return;
      const field = document.createElement('input');
      field.setAttribute('aria-label','当前回放链接，可手动复制');
      field.readOnly = true;
      field.value = link;
      $('share-result').replaceChildren(field);
      field.select();
    }
  };
  window.addEventListener('hashchange',render);
  render();
})();
