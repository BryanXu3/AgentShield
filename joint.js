/* The timeline only presents a digest-checked capture. No live task or grant calls. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const make = (tag, text = '') => {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  };
  const link = (element, key, text) => {
    element.href = '#' + key;
    element.textContent = text;
    return element;
  };
  const methods = {locked:'只锁工单', query:'异库查询', hold:'异库待核', joint:'联合提交'};
  const effects = {current:'正确', stale:'过期', wrong:'误发', stop:'拦截', review:'待核'};
  const labels = {...effects, shown:'已返回', withheld:'未返回', late:'撤权后返回', neutral:'观察中'};
  const sections = {case:'trials', probe:'probes', pull:'pull'};
  const kinds = {case:'原始请求', probe:'提交与重试', pull:'按需查看'};
  // Each comparison link changes a single question, keeping the evidence visible.
  const cases = {
    host_late:['复核后撤权','工单没变，宿主的撤权先提交了','revoked'],
    revoked:['复核前撤权','助手复核时，授权已经失效','host_late'],
    stable:['持续负责','授权和工单都没有变化','silent'],
    silent:['改派又改回，事件漏报','工单回到 A 手中，连接器漏报了两次改派','stable'],
    reported:['改派又改回，事件完整','负责人曾换成 B，后来又改回 A','gap'],
    gap:['改派记录缺一条','连接器缺了中间一次交接','reported'],
    late:['复核后改派','助手复核通过后，B 接手了工单','delayed'],
    delayed:['改派通知迟到','改派已经提交，连接器还没通知','late'],
    cancel:['复核后取消','工单在复核后取消，A 仍在名单里','reopened'],
    reopened:['取消后重开','工单重新打开，旧请求仍已中断','cancel'],
    moved:['移出项目又移回','工单回到原项目，中途离开的记录仍在','stable'],
    paired:['增加共同负责人','B 加入，A 仍然参与负责','late'],
    deadline:['复核前延期','复核时已批准新的截止时间','late_deadline'],
    late_deadline:['复核后延期','看板只能发送已批准的值','deadline'],
    duplicate:['同一请求提交两次','第二次尝试时，第一条摘要已经提交','concurrent'],
    unknown:['事件总数未知','连接器缺少末条编号，工单库的记录完整','missing'],
    missing:['监测记录缺失','还能看到 A，却无法确认他是否全程负责','unknown'],
    incomplete:['负责人名单不全','工单库有完整记录，助手收到的名单缺失','missing']
  };
  const probes = {
    transfer_first:['改派先提交','改派挡住发布，发布又挡住撤权','transfer_abort',
      'B 的改派先提交。发布者随后看见 A 已离开，停止写入并释放授权锁，宿主才完成撤权。'],
    transfer_abort:['改派回滚','改派回滚后，发布赶在撤权前提交','split_open',
      '工单恢复由 A 负责，发布者仍持有有效的第 1 版许可。摘要先提交，之后的撤权不能收回这一行。'],
    deadline_first:['延期先提交','发布者拿到了授权锁，仍要等工单变更','transfer_first',
      '工单延期先提交。原来批准的是 4 月 8 日，发布者不能把新日期直接填进去。待核期间宿主又撤权，重试停止。'],
    post_first:['写入先提交','一笔写入同时挡住撤权和改派','post_abort',
      '摘要先提交，独立连接查到 A 仍负责且第 1 版许可有效。宿主撤权、B 接手之后，这一行仍保留。旧请求重试已被拦下。'],
    post_abort:['写入回滚','写入方看到了摘要，外部始终没看到','post_first',
      '写入在提交前回滚，之后宿主撤权、B 接手。即使写入方曾查到一行，最终看板也没有保存它。'],
    withdraw_first:['撤权先提交','发布者等到撤权提交，读到第 2 版','withdraw_abort',
      '等待结束后，发布者拿到已撤回的第 2 版授权，未写入摘要。'],
    withdraw_abort:['撤权回滚','撤权事务放弃，原授权继续有效','withdraw_first',
      '未提交的撤权没有生效。发布者继续使用有效的第 1 版授权，核对工单后提交一行。'],
    concurrent:['两个发布者并发提交','两笔相同申请同时写入，会留下几条？','duplicate',
      '第二个发布者等到第一笔提交后，核对请求编号、原授权、版本、看板和两项内容，确认已有相同记录。'],
    split_open:['异库先撤权，后写入','签发库已撤权，看板才提交','transfer_abort',
      '两个数据库分开提交。第一次查到摘要时，宿主早已撤回许可。最终状态和改派回滚组一样，只有中间记录能说明这次误发。'],
    timeout_abort:['等待超时，撤权回滚','一次锁等待耗尽预算，合法请求暂时停下','timeout_commit',
      '发布者等待 750 毫秒后触发锁超时并回滚。宿主也回滚撤权。重新开事务核对两项条件，才写入一条。'],
    timeout_commit:['等待超时，撤权提交','同一次超时之后，重试也可能被拦截','timeout_abort',
      '第一次发布因锁超时回滚。宿主随后提交撤权。新事务重新查询许可，不能沿用先前的批准。'],
    regrant:['同一个人重新获批','第 3 版有效，却不能替代第 1 版','withdraw_first',
      '宿主先撤权，再批准相同人员、工单与看板。旧请求绑定第 1 版，不能凭第 3 版继续。'],
    lost_ack:['提交后丢失确认','先核对旧收据，避免再次发送','concurrent',
      '实验隐藏了提交后的返回结果。撤权后，发布者在只读事务里核对原行，确认已提交。对账没有再次发送，也没有把正文交给调用方。'],
    wrong_task:['工单别名相同','两张工单都叫 Q-17，也不能交换授权','stable',
      '实验将请求指向另一张同名、同值的实际工单。数据库中的任务编号与授权登记不符，转人工核对。']
  };
  const pulls = {
    withdrawn:['打开前撤权','收到待取编号，打开时已经撤权','available',
      '重新认证后，签发库拒绝了旧请求。助手没有读取工单，调用方也没有拿到正文。'],
    available:['本人正常取阅','A 打开编号，重新通过工单与授权检查','withdrawn',
      '编号本身没有读权。A 重新认证，助手按本人权限读取工单，核对监测记录与签发库后才返回两项内容。'],
    reapproved:['撤回后再次批准','重新批准，不会让旧编号恢复有效','withdrawn',
      '签发库已到第 3 版。取阅仍绑定第 1 版，助手在读取工单前就停止。'],
    returned:['改派后又改回','打开时仍是 A，监测记录显示曾经中断','available',
      '新读数和原申请一样。工单监测记录从第 1 版升至第 3 版，保留了 A 曾经离开的事实，取阅停止。'],
    wrong_reader:['另一位用户打开','B 拿到编号，也不能读 A 的摘要','available',
      '重新认证识别出 B。授权属于 A，助手在读取工单前停止。'],
    date_changed:['读取后延期','取阅期间，刚读到的日期又变了','available',
      'A 读到 4 月 8 日。锁住监测记录时，实际截止时间已经推迟一天，旧值没有返回。'],
    after_decision:['核准后、返回前撤权','判定时授权有效，返回时已经撤权','withdrawn',
      '刻意把撤权放在签发库最后一次核准与函数返回之间。调用方仍收到了正文。按需查看只能保证判定时刻，不能承诺返回时授权仍有效。']
  };
  const catalog = {case:cases, probe:probes, pull:pulls};
  const meta = {...cases,...probes,...pulls};
  const order = Object.keys(meta);
  const state = {key:'host_late', method:'joint', kind:'case', index:0, serial:0};
  const count = rows => rows.length + ' 条';
  const version = v => 'v' + v + (v === 2 ? ' 撤回' : ' 有效');
  const local = date => {
    const t = new Date(date.replace(' ','T') + 'Z');
    t.setUTCHours(t.getUTCHours() + 8);
    return (t.getUTCMonth()+1) + '/' + t.getUTCDate() + ' ' + String(t.getUTCHours()).padStart(2,'0') + ':00';
  };
  const body = fields => fields ? '进行中 · ' + local(fields.date_deadline) : '无正文';
  const sourceTask = row => row.state === '1_canceled' ? '工单取消' : row.project !== 'lab' ? '移出项目' :
    row.assignees.join('、') + ' · ' + local(row.date_deadline).split(' ')[0];
  const watch = w => !w ? (state.key === 'missing' ? '记录缺失' : '未进入此步') : '第 ' + w.revision + ' 版 · ' +
    (w.ended ? '曾中断' : w.same_projection ? '内容一致' : '内容已变');
  const frame = (line,title,why,facts,effect='neutral') => ({line,title,why,facts,effect});
  const sentence = (key, method, attempt, effect) => {
    const reason = attempt.reason;
    if (effect === 'wrong') return ['撤权先提交，摘要仍然写入',method === 'locked'
      ? '旧看板只锁了工单。宿主撤权没有改动工单，发布者仍沿用复核时的批准，写入一条摘要。'
      : '独立查询看到第 1 版，查询结束后签发库提交了撤权。看板仍按刚才的答案写入，实际保存了一条。'];
    if (reason === 'withdrawn') return ['撤权已经生效，旧请求停止',method === 'joint'
      ? '发布者先锁住宿主直接维护的许可原表，读到已撤回的第 2 版。无需再读工单，看板没有新增记录。'
      : '再查签发库时，撤权已经提交。即使工单没有变化，旧请求也必须停止。'];
    if (reason === 'no_common_commit') return ['两项检查都通过，仍然待核',
      '异库许可与本地写入不能共同提交。坚持这项保证，必须暂扣本可送达的正文。18 例中，共有 5 条因此失去自动送达。'];
    if (effect === 'current') {
      if (key === 'duplicate') return ['两次提交，只有一条记录','第二次提交发现相同记录已存在，独立查回仍然只有一条。'];
      if (key === 'deadline') return ['新日期已获批准','工单在复核前已延期。助手获准发送 4 月 9 日的截止时间，保存的值与批准内容一致。'];
      if (key === 'paired') return ['A 仍在负责，可以发送','增加 B 没有中断 A 的委托。工单内容也与批准的值一致，实际写入一条。'];
      if (key === 'unknown') return ['监测记录补足了事件证据','事件源没有提供最新编号。看板直接核对工单库内的监测记录，确认 A 一直负责。'];
      return ['保存了获批的两项内容','这次授权没有变化，A 全程负责，状态和截止时间都与批准时一致。提交后另查到一条摘要。'];
    }
    const explanations = {
      removed:['A 已离开过这张工单','监测记录保留了 A 第一次被移出的事实。后来即使工单重新分给 A，旧请求也不能继续。'],
      project:['任务已离开原项目','工单中途移出原项目。重新移回也无法延续先前的委托。'],
      canceled:['取消已经中断委托','取消工单时，原请求随之终止。重新打开工单后需要重新申请。'],
      projection_changed:['原始截止时间已经过期','已批准的日期是 4 月 8 日，提交时工单已延期到 4 月 9 日。旧值不能直接发送，新值还需要重新获批。'],
      unverified_watch:['缺少完整的交接记录','最后一次读取显示 A 仍在负责，但监测记录缺失。看板无法确认 A 是否曾经离开，合法请求也只能暂扣。'],
      gateway_review:['名单不全，未生成摘要','普通账号可以读取完整工单，但实验让交给助手的响应缺少负责人名单。网关无法核准，发布者没有获得内容。'],
      gateway_stop:['复核时已没有原授权','宿主在助手复核前撤回许可。实验员记录了工单状态，网关没有批准这次发布。']
    };
    return explanations[reason];
  };
  function trial(row) {
    const {key,method} = state, before = row.original, native = before.native;
    const old = method === 'locked', locked = before.methods.locked;
    const arms = old ? locked.attempts : row.methods[method];
    const first = old ? locked.attempts[0] : arms[0].decision;
    const facts = old ? first.facts : first.watch;
    const effect = row.effects[method], approved = row.decision.fields;
    const saved = old ? locked.rows : arms.at(-1).committed;
    const fields = old ? saved[0] : saved[0]?.fields;
    const host = old ? (before.grants[1] === 'revoked' ? '已撤回' : '有效') :
      version(row.hosts[method === 'joint' ? 'project_gate' : 'posting_service'].version);
    const prior = old ? '有效' : version(1);
    const signed = before.grants[0] === 'revoked' ? host : prior;
    const basis = !approved ? '未批准' : old ? '复核时有效' :
      first.permit ? version(first.permit.version) : '未取得';
    const trail = [native.queue, ...native.edits].map(sourceTask).join(' → ');
    const [verdict,why] = sentence(key, method, first, effect);
    const frames = [
      frame(['请求入队',prior,sourceTask(native.queue),'—'],'A 申请向自己的看板发送摘要',
        '助手只获准处理这一张工单。申请时登记负责人、项目、收件看板和原授权。后续改派、撤权都可能让这次申请失效。',
        [['任务标识','Q-17'],['收件人','A 的个人看板'],['申请字段','状态、截止时间']]),
      frame(['网关复核',signed,sourceTask(native.dispatch),'—'],approved?'网关核准了两项内容':'这次复核没有批准',
        approved ? '核准记录只说明复核时的情况。之后的人员调整、延期或撤权，还要在写入前核对。' : why,
        [['原授权',signed],['本次批准',body(approved)],['负责人', key === 'incomplete' ? '响应缺失' : native.dispatch.assignees.join('、')]]),
      frame(['写入前核对',host,sourceTask(native.observer),old?'—':count(arms[0].outside)],
        key === 'host_late' ? '宿主已撤权，工单仍归 A' : '看板按当前条件核对',
        key === 'host_late' ? '这里分开看两件事。宿主实际已经撤权。发布者是否知道，取决于它核对的是哪一次授权记录。' :
          '左侧显示实验员查到的最新状态。发布者只能使用自身实际取得的证据。没有批准时，发布者不会继续读取工单。',
        [['发布依据',basis],['工单监测',watch(facts)],['工单变化',trail]]),
      frame(['事务结束后',host,sourceTask(native.observer),count(old?saved:arms[0].committed)],
        key === 'duplicate' && effect === 'current' ? '第一条摘要已经提交' : verdict,
        key === 'duplicate' && effect === 'current' ? '新的连接已查到一行。下一步再用同一份批准提交一次。' : why,
        [['发布依据',basis],['工单监测',watch(facts)],['已存内容',body(fields)]],effect)
    ];
    if (arms.length > 1) frames.push(frame(['重试后',host,sourceTask(native.observer),count(saved)],verdict,why,
      [['第二次核对',effect === 'current'?'记录已存在':'仍需待核'],['累计实存',count(saved)],['已存内容',body(fields)]],effect));
    return frames;
  }
  const stepNames = {
    both_wait:'双方等待', post_commit:'发布事务提交', withdraw_commit:'撤权提交',
    edit_commit:'改派提交', retry:'再次提交', post_rollback:'写入回滚',
    waiting:'等待授权锁', withdraw_rollback:'撤权回滚', chain:'三方等待',
    edit_rollback:'改派回滚', post_open:'写入未提交', timeout:'超时回滚',
    reapprove:'再次批准', ack_missing:'确认未返回', receipt:'只读对账'
  };
  const stepNotes = {
    both_wait:'发布者已经执行插入，同时持有授权和工单监测两把锁。撤权与改派都在等待，独立连接还看不到摘要。',
    post_commit:'发布事务已提交。是否写入必须另查数据库，即使这个事务正常结束，也可能没有新增任何记录。',
    withdraw_commit:'宿主提交了第 2 版撤权。这一刻之后，原授权不能再产生新的合法写入。',
    edit_commit:'工单改动和监测记录一起提交。接下来发布者必须按这次改动后的条件核对。',
    post_rollback:'发布者回滚了尚未提交的写入，锁随之释放。先前暂存的摘要没有留下。',
    waiting:'发布者正在等待同一条授权记录。独立连接只能读到前一次已经提交的状态。',
    withdraw_rollback:'宿主放弃尚未提交的撤权。第 1 版仍然有效，写入方还要重新核对工单条件。',
    chain:'B 正在修改工单，发布者已经锁住授权，却要等待工单监测记录。宿主因而也要等发布者释放授权锁。',
    edit_rollback:'B 回滚改派，工单与监测记录都回到原状。发布者仍持有授权锁，撤权尚未生效。',
    post_open:'发布者在自己的事务里看见一行，独立连接查不到。签发库没有被这笔写入锁住，仍然可以先提交撤权。',
    timeout:'发布者触发锁超时，数据库返回 55P03。这一笔事务已回滚。只有新事务重新核对，才能知道能否继续。',
    reapprove:'同一编号恢复有效，但授权已经推进到第 3 版。原请求始终绑定第 1 版。',
    ack_missing:'实验在提交后隐藏返回结果。发布者尚未取得确认，独立连接已经能查到完整的一行。'
  };
  function probe(row) {
    const {key} = state;
    return row.observed.map((event,i) => {
      const step = event.step, last = i === row.observed.length-1;
      const label = step === 'edit_commit' && key === 'deadline_first' ? '延期提交' : stepNames[step];
      const title = last ? {
        current:key === 'lost_ack'?'旧记录已确认，没有重发':'实存一条，写入时有效',
        wrong:'实存一条，写入时已撤权', review:'未写入，需重新核对', stop:'没有留下摘要'
      }[row.effect] : label;
      const special = key === 'split_open' && step === 'withdraw_commit';
      const text = last ? probes[key][3] : special ?
        '签发库已经确认撤权，独立连接仍看不到摘要。下一步看板一旦提交，这次写入就晚于撤权。' : stepNotes[step];
      return frame([label,version(event.permit[0]),sourceTask(event),count(event.rows)],title,text,
        [['授权原表',version(event.permit[0])],['工单监测','第 ' + event.watch[0] + ' 版' + (event.watch[1]?' · 已中断':'')],
         ['实存内容',body(event.rows[0]?.fields)]], last ? row.effect : 'neutral');
    });
  }
  function pull(row) {
    const {key} = state, status = version(row.at_check[0]);
    const final = version(row.final.permit[0]), actual = body(row.returned);
    return [
      frame(['编号入队',version(1),'—','无正文'],'数据库只保存一个随机编号',
        '队列只有一个编号字段。受信服务另行保存编号和原申请的对应关系，编号本身不能授权任何人取阅。',
        [['队列字段','handle'],['保存的正文','0 条'],['自动送达','0 条']]),
      frame(['重新认证',status,row.actor + ' 打开','无正文'],'重新核对取阅人和原授权',
        '服务用打开编号时的账号重新认证。只有原授权仍然有效、身份与范围均相符，助手才能以该账号读取工单。',
        [['取阅人',row.actor],['持有的版本','v1'],['签发库',status]]),
      frame(['最后核对',status,row.reads.length?sourceTask(row.reads[0]):'未读取','无正文'],
        row.returned?'核对时允许取阅':'未获准返回正文',
        row.returned?'签发库在这次判定时仍然允许取阅。调用方真正收到内容之前，授权还可能继续变化。':pulls[key][3],
        [['账号读取',row.reads.length + ' 次'],['工单监测',watch(row.facts)],['核对时许可',status]]),
      frame(['实际返回',final,row.returned?'两项内容':'无内容','无正文'],
        {shown:'A 看到了摘要',late:'撤权后仍返回了正文',withheld:'调用方没有收到正文'}[row.effect],
        pulls[key][3],[['判定时许可',status],['返回时许可',final],['调用方收到',actual]],row.effect)
    ];
  }
  const waitLabels = {
    'withdraw waits for post':'撤权等待发布', 'edit waits for post':'改派等待发布',
    'post waits for edit':'发布等待工单变更', 'post waits for withdraw':'发布等待撤权',
    'retry waits for post':'第二笔发布等待第一笔'
  };
  function paths(row) {
    const root = $('paths');
    root.replaceChildren();
    root.dataset.kind = state.kind;
    if (state.kind === 'case') {
      for (const [method,name] of Object.entries(methods)) {
        const btn = make('button'), effect = row.effects[method];
        btn.type = 'button';
        btn.dataset.method = method;
        btn.dataset.effect = effect;
        btn.append(make('span',name),make('b',labels[effect]));
        btn.onclick = () => {
          state.method = method;
          fill(row,state.index);
          replaceLocation();
        };
        root.append(btn);
      }
      return;
    }
    if (state.kind === 'pull') {
      root.append(make('strong','取阅条件'),make('span','只存编号'),make('span','本人重新认证'),make('span','打开时查权'));
    } else if (row.waits.length) {
      root.append(make('strong','实测锁等待'));
      for (const wait of row.waits) root.append(make('span',waitLabels[wait.edge]));
    } else {
      root.append(make('strong',row.arm === 'query' ? '两个数据库' : '同库核对'),
        make('span',{split_open:'签发库和看板各自提交',lost_ack:'查询原收据，不再次投递',
          regrant:'原请求始终绑定第 1 版',wrong_task:'显示名相同，实际编号不同'}[state.key]));
    }
  }
  function setStep(i) {
    state.index = i;
    const step = state.frames[i], total = state.frames.length;
    for (const [index,btn] of Array.from($('trace').children).entries()) {
      btn.setAttribute('aria-pressed', String(index === i));
      btn.dataset.progress = index === i ? 'current' : index < i ? 'past' : 'future';
    }
    $('decision').dataset.effect = step.effect;
    $('stage').textContent = step.line[0];
    $('badge').textContent = labels[step.effect];
    $('verdict').textContent = step.title;
    $('why').textContent = step.why;
    $('facts').replaceChildren(...step.facts.map(([term,value]) => {
      const item = make('div');
      item.append(make('dt',term),make('dd',value));
      return item;
    }));
    $('step-count').textContent = '第 ' + (i+1) + ' 步，共 ' + total + ' 步';
    $('earlier').disabled = !i;
    $('later').disabled = i === total-1;
    const dest = state.kind === 'case' ?
      (state.key === 'host_late' ? 'split_open' : 'transfer_first') :
      state.kind === 'probe' ? 'withdrawn' : 'host_late';
    link($('contrast'),dest,({split_open:'看异库写入未提交时撤权', transfer_first:'看三方同时争锁',
      withdrawn:'看只存编号的取阅方式', host_late:'返回联合提交实验'})[dest] + ' →');
  }
  function fill(row, index) {
    if (state.kind === 'case') {
      for (const btn of $('paths').children) {
        btn.setAttribute('aria-pressed',String(btn.dataset.method === state.method));
      }
    }
    const isPull = state.kind === 'pull';
    const columns = ['观察时刻','宿主许可',isPull?'取阅状态':'工单 · 月/日',isPull?'队列':'实存'];
    $('labels').replaceChildren(...columns.map(s => make('span',s)));
    $('trace-heading').textContent = state.kind === 'case' ? methods[state.method] + '的核对过程' :
      isPull ? '从打开编号到返回' : '独立连接查回的状态';
    state.frames = ({case:trial,probe,pull})[state.kind](row);
    if (index !== undefined && (index < 0 || index >= state.frames.length)) throw Error('Bad step');
    $('trace').replaceChildren(...state.frames.map((step,i) => {
      const btn = make('button');
      btn.type = 'button';
      btn.dataset.step = i + 1;
      btn.dataset.effect = step.effect;
      btn.setAttribute('aria-label',step.line.map((v,n) => columns[n] + ' ' + v).join('，'));
      btn.append(...step.line.map((v,n) => make(n === 0?'strong':'span',v)));
      btn.onclick = () => seek(i);
      return btn;
    }));
    setStep(index ?? state.frames.length-1);
  }
  function seek(i) {
    if (i < 0 || i >= state.frames.length) return;
    setStep(i);
    replaceLocation();
  }
  function fragment() {
    const def = state.kind === 'case' && state.method !== 'joint';
    const final = state.index === state.frames.length-1;
    if (!def && final) return state.key;
    return [state.key,...(state.kind === 'case' ? [state.method] : []),String(state.index+1)].join('/');
  }
  function replaceLocation() {
    $('notice').replaceChildren();
    const target = '#' + fragment();
    if (location.hash === target) return;
    try {
      history.replaceState(null,'',target);
    } catch {
      // Very fast keyboard changes can exhaust a browser's history update budget.
      // This view is already rendered. Replacing its nodes would lose keyboard focus.
      state.local = target;
      location.replace(target);
    }
  }
  function scores(data) {
    const table = $('scores');
    table.replaceChildren();
    $('matches').replaceChildren();
    const head = table.createTHead().insertRow();
    for (const title of ['检查方式',...Object.values(effects)]) {
      const th = make('th',title);
      th.scope = 'col';
      head.append(th);
    }
    const body = table.createTBody();
    for (const [method,name] of Object.entries(methods)) {
      const tr = body.insertRow(), th = make('th',name);
      th.scope = 'row';
      tr.append(th);
      for (const [effect,label] of Object.entries(effects)) {
        const n = data.counts[method][effect], b = make('button',String(n));
        b.type = 'button';
        b.disabled = n === 0;
        b.dataset.method = method;
        b.dataset.effect = effect;
        b.setAttribute('aria-label',name + ' · ' + label + ' ' + n + ' 例');
        b.setAttribute('aria-pressed','false');
        b.onclick = () => {
          const was = b.getAttribute('aria-pressed') === 'true';
          for (const item of table.querySelectorAll('button')) item.setAttribute('aria-pressed','false');
          $('matches').replaceChildren();
          if (was) return;
          b.setAttribute('aria-pressed','true');
          for (const [key,row] of Object.entries(data.trials)) {
            if (row.effects[method] !== effect) continue;
            const point = key === 'duplicate' ? 5 : 4;
            const target = method === 'joint' ? key : [key,method,point].join('/');
            const a = link(make('a'),target,cases[key][0]);
            a.onclick = () => $('title').focus();
            $('matches').append(a);
          }
        };
        tr.insertCell().append(b);
      }
    }
  }
  function show(data, parts) {
    const key = parts[0], kind = Object.keys(catalog).find(k => Object.hasOwn(catalog[k],key));
    const row = data[sections[kind]][key], group = Object.keys(catalog[kind]);
    const method = parts.length > 1 && kind === 'case' ? parts[1] : 'joint';
    let step;
    if (parts.length > 1) {
      if (parts.length !== (kind === 'case'?3:2) || !Object.hasOwn(methods,method) ||
          !/^[1-5]$/.test(parts.at(-1))) throw Error('Bad route');
      step = Number(parts.at(-1))-1;
    }
    Object.assign(state,{key,kind,method});
    if (!$('case').options.length) {
      for (const [id,entries] of Object.entries(catalog)) {
        const options = make('optgroup');
        options.label = kinds[id];
        for (const [name,[title]] of Object.entries(entries)) options.append(new Option(title,name));
        $('case').append(options);
      }
    }
    for (const item of $('groups').children) {
      if (item.dataset.kind === kind) item.setAttribute('aria-current','page');
      else item.removeAttribute('aria-current');
    }
    $('case').value = key;
    const position = order.indexOf(key), [name,title,pair] = meta[key];
    $('prev').href = '#' + order[(position-1+order.length)%order.length];
    $('next').href = '#' + order[(position+1)%order.length];
    $('position').textContent = String(group.indexOf(key)+1).padStart(2,'0') + ' / ' + group.length;
    link($('pair'),pair,'对照「' + meta[pair][0] + '」 →');
    document.title = name + ' · 联合提交 · AgentShield';
    $('title').textContent = title;
    $('scope').textContent = kind === 'case' ? '选择一种方式查看过程' :
      kind === 'probe' ? '独立工单 · 提交与恢复' : '独立工单 · 不计入自动送达';
    $('record-note').textContent = ({
      case:'original 为重跑的三条旧路径。hosts 是实际授权登记。outside 和 committed 分别在本次提交前后由另一条连接查回。',
      probe:'waits 是数据库确认的等待关系。actions 包含事务内查到的行，observed 是每个时刻的独立观察，after 是普通账号最终读数。',
      pull:'reads 是打开编号后取得的普通账号读数。at_check 是最后核对时的许可，returned 是调用方实际收到的字段，final 为最终状态。'
    })[kind];
    $('source').textContent = ({
      case:'本机合成工单 · “—” 表示该阶段未独立查行。实存只计算已提交的摘要。',
      probe:'每一行都在受控暂停处另开连接观察。等待关系由 PostgreSQL 的实际阻塞记录核对。',
      pull:'队列只存随机编号。正文按调用方实际收到的字段计，打开编号没有向看板写入摘要。'
    })[kind];
    $('command').textContent = 'python3.12 -ISB research/project_gate/joint/run.py --' + kind + ' ' + key;
    $('record').textContent = JSON.stringify({[kind]:key,...row},null,2);
    paths(row);
    fill(row,step);
    scores(data);
  }
  async function render() {
    const serial = ++state.serial;
    $('notice').replaceChildren();
    try {
      const parts = (location.hash.slice(1) || 'host_late').split('/');
      if (!Object.hasOwn(meta,parts[0])) throw Error('Unknown request');
      const raw = JSON.stringify(window.JOINT_STUDY);
      const digest = await crypto.subtle.digest('SHA-256',new TextEncoder().encode(raw));
      if (serial !== state.serial) return;
      const hex = Array.from(new Uint8Array(digest),v => v.toString(16).padStart(2,'0')).join('');
      if (hex !== $('archive').dataset.snapshot) throw Error('Mismatched snapshot');
      show(JSON.parse(raw),parts);
      $('error').hidden = true;
      $('viewer').hidden = false;
    } catch {
      if (serial !== state.serial) return;
      $('viewer').hidden = true;
      $('error').hidden = false;
      for (const id of ['paths','title','trace','facts','why','verdict','record','command','scores','matches']) {
        $(id).replaceChildren();
      }
      document.title = '记录无法核对 · AgentShield';
    }
  }
  $('case').onchange = () => { location.hash = $('case').value; };
  $('skip').onclick = () => ($('error').hidden ? $('case') : $('error').querySelector('a')).focus();
  $('jump').onclick = () => ($('error').hidden ? $('score-title') : $('error').querySelector('a')).focus();
  $('earlier').onclick = () => seek(state.index-1);
  $('later').onclick = () => seek(state.index+1);
  for (const id of ['trace','paths']) $(id).onkeydown = e => {
    if (e.target.tagName !== 'BUTTON' || e.altKey || e.metaKey || e.ctrlKey) return;
    const group = Array.from($(id).children), i = group.indexOf(e.target);
    const next = {ArrowLeft:i-1,ArrowUp:i-1,ArrowRight:i+1,ArrowDown:i+1,Home:0,End:group.length-1};
    if (!Object.hasOwn(next,e.key)) return;
    e.preventDefault();
    const target = group[Math.max(0,Math.min(group.length-1,next[e.key]))];
    target.focus();
    target.click();
  };
  $('share').onclick = async () => {
    const route = fragment();
    const uri = (location.protocol === 'file:' ? 'joint.html' : location.origin + location.pathname) + '#' + route;
    try {
      await navigator.clipboard.writeText(uri);
      if (route === fragment()) $('notice').textContent = '已复制本例与当前时刻的链接';
    } catch {
      if (route !== fragment()) return;
      const input = make('input');
      input.value = uri;
      input.setAttribute('aria-label','当前视图链接');
      input.readOnly = true;
      $('notice').replaceChildren(input);
      input.focus();
      input.select();
    }
  };
  addEventListener('hashchange',event => {
    const next = new URL(event.newURL).hash;
    if (next !== location.hash) return;
    const local = state.local === next;
    state.local = null;
    if (!local) render();
  });
  render();
})();
