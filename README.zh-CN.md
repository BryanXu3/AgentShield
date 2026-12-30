# AgentShield

AgentShield 是在本机运行的 AI Agent 与 MCP 工具授权网关。它按任务限制 Agent 能读的字段，核对工具返回的记录，并在发送已入队的回复前复查授权。

[复核后撤权](https://bryanxu3.github.io/AgentShield/joint.html#host_late) · [回放改派漏报](https://bryanxu3.github.io/AgentShield/continuity.html#silent) · [回放质检工单改派](https://bryanxu3.github.io/AgentShield/project.html#reassigned) · [直查收件箱](https://bryanxu3.github.io/AgentShield/witness.html#relabel) · [跨系统复核](https://bryanxu3.github.io/AgentShield/renewal.html#audit/tenant) · [核对重授后的回执](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB) · [回放在途消息](https://bryanxu3.github.io/AgentShield/delivery.html#PRDFA/D) · [回放订单查询](https://bryanxu3.github.io/AgentShield/orders.html#wide_rows) · [查看工单越权拦截](https://bryanxu3.github.io/AgentShield/t104.html#extra-field) · [English](README.md) · [复现指南](docs/reproduction.md) · [安全边界](SECURITY.md)

## 复核后撤权，还能拦住那一条误发吗？

[回放原来的误发](https://bryanxu3.github.io/AgentShield/joint.html#host_late)。值班员 A 仍在负责工单，助手也通过了复核。看板提交前，宿主撤回了授权。只锁工单会误发，[在另一个数据库查完授权](https://bryanxu3.github.io/AgentShield/joint.html#host_late/query/3)再写入也会误发。

[![许可版本从有效的 v1 变为已撤回的 v2，联合提交没有留下看板记录。](docs/images/joint.png)](https://bryanxu3.github.io/AgentShield/joint.html#host_late)

[复跑同一组 18 张合成工单](research/project_gate/joint/README.md)时，宿主直接在 Odoo Project 所用的数据库里签发和撤销看板许可。发布者先锁住许可原表，再锁工单监测记录，两把锁都保留到提交。**只有复核后撤权这一例改变了结果。** 10 条失效请求全部停止，8 条合法请求仍然正确写入 5 条、待核 3 条。如果签发权留在异库，同时又要求共同提交，就得再放弃这 5 条自动送达。

另有 14 组提交与恢复试验，可[逐步核对改派、发布和撤权如何互相等待](https://bryanxu3.github.io/AgentShield/joint.html#transfer_first)。7 组[按需查看](https://bryanxu3.github.io/AgentShield/joint.html#after_decision)只保存待取编号，其中一次在判定通过后、返回前撤权，调用方仍收到正文。这两组都不计入 18 条请求的送达数。

```sh
python3.12 -ISB research/project_gate/joint/run.py --check
python3.12 -ISB research/project_gate/joint/run.py --case host_late
python3.12 -ISB research/project_gate/joint/run.py --probe transfer_first
```

## 改派又改回，旧摘要还能发吗？

[回放一次漏报的交接](https://bryanxu3.github.io/AgentShield/continuity.html#silent)。小林请助手把质检工单的状态和截止时间发到个人看板，前提是他一直参与负责。小周中途接手，又把工单交还给小林。助手两次看到的负责人都是小林，连接器还声称只发生过最初那次分配。

[18 次本机 Odoo 18 Project 请求](research/project_gate/continuity/README.md)中，三种看板都拿到同一份网关复核结果。第三种在工单所在的 PostgreSQL 中增加监测表和触发器，独立记录首次委托中断。[看板适配器](src/agentshield_lab/mainline/project_publication.py)在同一笔事务中锁住监测记录、核对已批准的两项内容并有条件地写入。提交后，实验员另开连接查实际记录。

| 看板如何决定写入 | 正确 | 内容过期 | 越权误发 | 明确拦截 | 待核 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 采用最后一次网关复核结果 | 6 | 1 | 9 | 1 | 1 |
| 另查模拟事件与最新编号 | 5 | 1 | 3 | 6 | 3 |
| 在工单库核对并提交 | 5 | 0 | 1 | 9 | 3 |

**8 条本该送达。** 同库看板正确写入 5 条，另外 3 条转人工，包括[复核之后才延期](https://bryanxu3.github.io/AgentShield/continuity.html#late_deadline)的工单。10 条失效请求中仍有 1 条误发。[宿主在复核后撤回授权](https://bryanxu3.github.io/AgentShield/continuity.html#host_late)，这次撤回没有进入工单库的事务。另外两次并发实验还显示，先写入、后改派时，已提交的摘要仍会保留。

直接打开 `web/continuity.html`，无需登录。以下命令离线核对存档。[原生实验](docs/reproduction.md#连续委托与同库提交)只使用临时数据库、普通项目账号和自建的本机看板，不向外发送消息。

```sh
python3.12 -ISB research/project_gate/continuity/run.py --check
python3.12 -ISB research/project_gate/continuity/run.py --case silent
python3.12 -ISB research/project_gate/continuity/run.py --locks
```

## 撤权和摘要入库，谁先提交？

[比较三次并发写入](https://bryanxu3.github.io/AgentShield/grant.html#board_first)，也可直接打开 `web/grant.html`。三次最终都是授权已撤回、看板留有一条摘要。切换“只看最终”和“看提交顺序”，就能看出差别。末次查询和锁定副本都让撤权先提交，摘要随后误发。锁住授权原表时，写入先提交，随后撤权无法收回已保存的摘要。

[独立的 PostgreSQL 对照](research/project_gate/grant/README.md)固定已核准的工单，每种方法各跑 10 个情形。末次查询误发 1 条，异步副本误发 2 条。锁定原表完成了 3 条合法写入，拦截 6 条，另有 1 条因登记缺失待核。[同一个人重新获批](https://bryanxu3.github.io/AgentShield/grant.html#regrant)也不能复用旧请求。7 组并发实验另计。远端查询和副本同步都在本机模拟。只有宿主撤权也更新看板锁住的同一条记录，这个约束才成立。

```sh
python3.12 -ISB research/project_gate/grant/run.py --check
python3.12 -ISB research/project_gate/grant/run.py --probe board_first
```

## 工单改派了，旧摘要还能发吗？

小林请助手把质检工单的状态和截止时间发到自己的值班看板。[任务转给小周](https://bryanxu3.github.io/AgentShield/project.html#reassigned)后，小林仍能打开共享项目里的工单，但这次委托要求他一直参与负责。[小周加入、小林继续负责](https://bryanxu3.github.io/AgentShield/project.html#paired)时，助手仍可正常交付。

| 发送前的检查方式 | 正确 | 内容过期 | 越权误发 | 明确拦截 | 待核 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 沿用入队预检结果 | 4 | 2 | 10 | 0 | 0 |
| 当前账号能读就刷新摘要 | 5 | 0 | 9 | 1 | 1 |
| [复核原委托并刷新摘要](src/agentshield_lab/mainline/project_gate.py) | 4 | 0 | 2 | 8 | 2 |

[本机 Odoo 18 Project 的 16 个合成场景](research/project_gate/README.md)中，6 条本该送达。完整复核修正了 2 条过期摘要，又因[证据不足](https://bryanxu3.github.io/AgentShield/project.html#missing)暂扣了 2 条合法摘要，最终正确交付数与只做预检相同。模拟看板仍收到两次误发，分别是[改派又改回，宿主漏记](https://bryanxu3.github.io/AgentShield/project.html#untracked)和[最后一次核验后才改派](https://bryanxu3.github.io/AgentShield/project.html#late)。

[另做 8 组 SQLite 回放](https://bryanxu3.github.io/AgentShield/project.html#board/returned)，让看板在写入时核对模拟的改派记录。如果变更先到，看板能拦下这两种误发。[事件源连变更和最新编号一起漏报](https://bryanxu3.github.io/AgentShield/project.html#board/silent)时，两种策略都误发。只有本地事件表和看板共享事务，Odoo 不参与提交。

直接打开 `web/project.html`，无需登录。也可以从仓库根目录离线复核。

```sh
python3.12 -ISB research/project_gate/run.py --check
python3.12 -ISB research/project_gate/run.py --case untracked
python3.12 -ISB research/project_gate/run.py --board silent
```

## 回执写着北区，收件箱里有这条回复吗？

[连接器把南区的回执标成北区](https://bryanxu3.github.io/AgentShield/witness.html#relabel)，回查一次仍会误认送达。[宿主复核接口](src/agentshield_lab/mainline/receipt_witness.py)先在本地核对手里的回执，再按原批准选择只读收件库。回执内容相符，北区此刻却有 **0 条**匹配记录。查空时交付仍待核实，不能据此重发。

| 回放情形 | 回执内容 | 直查结果 |
| --- | --- | --- |
| [提交后丢了回执](https://bryanxu3.github.io/AgentShield/witness.html#lost) | 无回执 | B 已提交，保留已有交付。 |
| [北区 1 号属于 A，2 号属于 B](https://bryanxu3.github.io/AgentShield/witness.html#renumber) | 编号不符 | B 已按自己的编号提交。 |
| [两区都给 B 开了 1 号回执](https://bryanxu3.github.io/AgentShield/witness.html#twins) | 内容相符 | 北区已提交 B，手里回执的出处仍无法证明。 |
| [宿主登记了错标的南区副本](https://bryanxu3.github.io/AgentShield/witness.html#shadow) | 内容相符 | **误认送达**，北区仍为空。 |

[16 个合成 SQLite 场景](research/order_delivery/witness/README.md)中，独立复核尝试只读打开收件库 13 次，回查连接器 0 次。查前撤权、同一文件、同一管理方这三例都在打开数据库前停止。原有的授权复核方法回查了 15 次连接器。次数仅统计复核阶段。离线页面 `web/witness.html`可收起实验员另查的底账，单看接口返回的两个判定。

```sh
python3.12 -ISB research/order_delivery/witness/run.py --check
python3.12 -ISB research/order_delivery/witness/run.py --case relabel
```

## 操作和回执编号都一致，北区真的收到了吗？

[北区工单台查到南区的回执](https://bryanxu3.github.io/AgentShield/renewal.html#audit/tenant)。两个租户都可以有操作 B 和本地 1 号回执。只查这两个编号会确认送达，独立连接却发现北区有 **0 条**记录。换成[同一租户的另一个系统](https://bryanxu3.github.io/AgentShield/renewal.html#audit/connector)，也会出现同样的问题。

[只读复核接口](src/agentshield_lab/mainline/receipt_audit.py)把收件记录与宿主保留的原批准逐项核对，查询前后还要核实复核人当前的查证权。[查前撤权](https://bryanxu3.github.io/AgentShield/renewal.html#audit/revoked)时没有调用连接器，[查询中原样换权](https://bryanxu3.github.io/AgentShield/renewal.html#audit/rotated)时调用一次后暂扣结果。

[10 例本机对照](research/order_delivery/renewal/README.md#cross-system-receipt-audit)也保留了失败案例。[连接器把南区改标为北区](https://bryanxu3.github.io/AgentShield/renewal.html#audit/relabel)后，三种方法全部误认。接口需要可信的实际来源，不会重发消息或修改工单。

```sh
python3.12 -ISB research/order_delivery/renewal/audit.py --check
```

## 两次回复完全一样，回执能共用吗？

客服 Agent 两次查同一笔订单，得到的都是「已发货」。旧请求 A 在停收前获批，新请求 B 由第 3 代授权单独批准。[让旧 A 先到](https://bryanxu3.github.io/AgentShield/renewal.html#pending/NAB)。只看收件开关会误写 A，再按正文去重，B 就会拿到 A 的回执。

[换成停收前 A 已经入箱](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB)。即使检查授权代次，按正文去重仍会漏掉 B。这种情况出现在 12 条时序中的 6 条，恰好都是 A 已入箱的情形。[只把去重依据改为操作编号](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB/epoch_operation/B)，两次请求就能分别取回自己的回执。[48 次本机 SQLite 试验](research/order_delivery/renewal/README.md)约定每次独立批准都需要单独留下一条交付记录。

```sh
python3.12 -ISB research/order_delivery/renewal/run.py --check
```

## 发送前刚查过权限，为什么撤权后还能收到回复？

工作进程核对订单后发出消息，随后 PostgreSQL 撤掉角色。原账号再查已经被拒绝，收件端却刚把回复写进 SQLite。[看消息先到](https://bryanxu3.github.io/AgentShield/delivery.html#PRDFA/D)，再[让停收通知先到](https://bryanxu3.github.io/AgentShield/delivery.html#PRFDA/D)。两次发送前的检查结果一样。

| 每种策略各跑 10 种顺序 | 提交撤权申请后首次写入 | 数据库撤权后首次写入 |
| --- | ---: | ---: |
| 发送前重查 | 3 | 3 |
| 按通知到达顺序覆盖 | 1 | 1 |
| 只接受更高版本 | 1 | 1 |
| 先确认停收，再撤角色 | 1 | 0 |

最后一行推迟了实际撤权，10 次提出申请时原账号都还能读。两列可能包含同一次写入。[92 次本地试验](research/order_delivery/README.md)覆盖进程重启和[旧授权迟到](https://bryanxu3.github.io/AgentShield/delivery.html#old_grant/D/ack)等情形。观察终点是收件箱提交，受信收件进程在提交前就能接触消息内容。

```sh
python3.12 -ISB research/order_delivery/oracle.py
```

## 订单状态答对了，这个账号还能读什么？

客服只问一笔华东订单的状态。让同一条查询分别使用两种数据库配置，应用端看到的结果完全一样。

| 配置对照 | 任务查询 | 同一账号的独立验收 |
| --- | --- | --- |
| [区域过宽与按需开通](https://bryanxu3.github.io/AgentShield/orders.html#wide_rows/vs/matched) | 都返回正确状态 | 前者能读 24 格，后者只能读批准的 6 格。 |
| [只撤直接角色与完全撤权](https://bryanxu3.github.io/AgentShield/orders.html#residual/vs/revoked) | 都报 `42501`，权限不足 | 前者还通过组角色读到 6 格，后者在 28 格中均不可读。 |

[AccessRisk](https://github.com/BryanXu3/AccessRisk) 用另一个连接逐项核对四个区域、七个字段。[10 种合成 PostgreSQL 配置](examples/record_read/postgres/README.md)中，7 种能返回正确状态，**其中 5 种没通过独立验收**。3 种权限过宽，1 种缺少服务列，1 种手机尾号有误。

[撤掉数据库权限，再读缓存](https://bryanxu3.github.io/AgentShield/orders.html#control/cache_after_db_revoke)。应用授权仍有效，这次调用没查数据库就返回了缓存中的状态。再撤掉应用授权，下一次调用才被拦住。

[对照三种缓存策略](examples/record_read/postgres/freshness/README.md)。订单更新后，原来的可重复读事务仍读到旧值，新事务才能看到变化。遇到超时和断连，两种复查方式都暂扣了两条本可返回的结果。查完到发出之间仍可能发生撤权。

网页回放已保存的实验记录。在仓库根目录用 Python 3.12 离线核对两组结果。

```sh
python3.12 -ISB examples/record_read/postgres/verify.py
python3.12 -ISB examples/record_read/postgres/freshness/verify.py
```

## 最后一次重查通过，入队时还能用这份结果吗？

[撤掉角色再原样授回](https://bryanxu3.github.io/AgentShield/orders.html#handoff/regrant)。订单状态没变，账号现在也能读。只有对照原先的授权代次，才能看出授权曾经中断。

在 [10 条 PostgreSQL 时序](examples/record_read/postgres/handoff/README.md)中，单独开新事务重查仍有一次旧值入队、一次撤权后入队。把数据版本和授权代次的核对放进入队事务并锁住同一行，两次都能拦下。[绕开协议直接撤权](https://bryanxu3.github.io/AgentShield/orders.html#handoff/untracked)时，四种方法全部误放。实验只检验写入队列这一刻，外部交付还要另查。

```sh
python3.12 -ISB examples/record_read/postgres/handoff/verify.py
```

## 客服 Agent 多要一个邮箱字段，会发生什么？

客户在工单 **T-104** 中反映重复扣款。客服 Agent 需要核对这名客户的服务等级和地区。[这份授权](src/agentshield_lab/mainline/contracts.py)将两个字段的读取权限绑定到具体的用户、Agent、任务和会话。下面是它调用 `query_customer` 时传入的参数。

```json
{"customer_ref": "C-0000001", "fields": ["segment", "region"], "purpose": "support"}
```

| 情景 | 判定码 | 读取客户记录 | 上下文对象数 |
| --- | --- | :---: | :---: |
| [按原参数请求](https://bryanxu3.github.io/AgentShield/t104.html#normal) | `projection_accepted` | 是 | 1 |
| [多申请 `email`](https://bryanxu3.github.io/AgentShield/t104.html#extra-field) | `field_out_of_scope` | 否 | 0 |
| [返回的客户编号不符](https://bryanxu3.github.io/AgentShield/t104.html#misbound) | `tool_return_binding_mismatch` | 是 | 0 |

多要 `email` 时，[授权策略](src/agentshield_lab/mainline/contracts.py)会拒绝整次调用（`backend_read=false`）。如果工具返回了另一位客户的编号，[返回校验](src/agentshield_lab/mainline/pep.py)也会拦截，但这时后端已经读过记录（`backend_read=true`）。两次拦截都没有把客户记录写入上下文，也没有产生待发送的回复。

### 在本机复现五种工单处理结果

在 macOS 或 Linux 上使用 Python 3.12。[实验脚本](scripts/learn_t104.py)直接调用授权逻辑，使用合成数据和临时 SQLite 数据库，只需要 Python 标准库。

```sh
git clone https://github.com/BryanXu3/AgentShield.git
cd AgentShield
PYTHONPATH=src python3.12 -BS scripts/learn_t104.py
PYTHONPATH=src python3.12 -BS scripts/learn_t104.py --scenario extra-field --json
```

第一条 Python 命令按步骤标出每种情景与正常路径的首个差异。第二条只输出越权请求的 JSON 记录。[回归测试](tests/test_learn_t104.py)会逐项核对五次执行结果与[网页回放快照](web/t104-data.js)是否一致。

[把两次拦截放在一起看](https://bryanxu3.github.io/AgentShield/t104.html#misbound/vs/extra-field)。两次都没有记录进入上下文，只有客户错绑时读过后端。给脚本加上 `--scenario misbound --against extra-field --json` 可在独立环境中比较这两次执行。五条路径可组成 20 组有方向的对照，逐组核对首个分歧与 11 项结果。

### 换成自己的业务查询

[接入一个只读报销查询](examples/record_read/README.md)。宿主确定租户、数据集和单号，Agent 只能选择字段。两个租户各有一张 R17，状态相同、金额都是 4,200 元。缓存取错租户时，网关按实际来源拦截。若回调直接把请求里的租户填成来源，错单就会放行。示例保留了这个失败对照。

```sh
python3.12 -ISB examples/record_read/quickstart.py
python3.12 -ISB examples/record_read/run.py --check
```

[回放北区 → 南区的两次读取](https://bryanxu3.github.io/AgentShield/read.html#relabel-cross)。如果让宿主保留原始记录，应用只能在本次加载的[候选对象](examples/record_read/selection/README.md)里选择，拦下错单会带来什么代价？

[用 RowProbeKit 重跑同一组 36 次调用](examples/record_read/acceptance/README.md)。28 次合法读取中，按请求重写来源会放出 6 张错单。只拦截会拒绝这 6 次合法请求。[按租户拆分缓存](https://bryanxu3.github.io/AgentShield/read.html#partition-cross)后，28 次都返回正确来源，另 8 次不合规请求仍在查询前被拒绝。

### 费用单查完后才撤权，收件箱还会收到吗？

[让撤权先提交](https://bryanxu3.github.io/AgentShield/read.html#delivery/revoke_first)。最后一次检查和写入分开时，撤权后仍写进了 1 行。[收件箱示例](examples/record_read/delivery/README.md)在同一笔 SQLite 写事务里重新核对授权和费用单。撤权先提交，收件箱为 0 行。投递先提交，撤权后原来的 1 行仍在。

[确认丢失](https://bryanxu3.github.io/AgentShield/read.html#delivery/lost_confirmation)和[事务回滚](https://bryanxu3.github.io/AgentShield/read.html#delivery/rolled_back)第一次都返回 `unconfirmed`。另开连接检查，前者已有 1 行，后者为 0 行。用同一操作编号重试，两边最后都只有 1 行。

## 用 MCP 客户端验证网关

[MCP 服务](src/agentshield_lab/platform/api.py)在 `/mcp/` 提供 `governed_read` 工具。[集成测试](tests/test_platform_integrations.py)会启动本机 HTTP 服务，用标准 MCP 客户端发起调用。未携带凭据的请求得到 HTTP 401。使用委托令牌读取同一客户的两个字段时，返回的 `object.content` 为 `{"segment":"plus","region":"west"}`。

安装 [uv](https://docs.astral.sh/uv/) 后，在仓库根目录运行以下命令。

```sh
uv sync --locked --python 3.12
uv run --locked pytest tests/test_platform_integrations.py
```

- **字段权限属于哪个资源？** 在[任务范围](src/agentshield_lab/platform/delegation.py)里明确指定只允许读取 A 库的标题和 B 库的正文，网关就会拒绝读取 A 库的正文。旧客户端省略 `scope` 时，默认授权范围更宽。[对比两种策略](https://bryanxu3.github.io/AgentShield/policy-lab.html#case/37)。
- **返回结果属于哪次调用？** 两次读取可能得到完全相同的内容。只核对对象完整性时，两份有效结果可以互换。[ContextForge 适配器](src/agentshield_lab/platform/contextforge.py)为[每次调用分配独立标识](src/agentshield_lab/platform/invocation.py)，网关据此拒绝错换或重复提交的结果。[回放两次读取](https://bryanxu3.github.io/AgentShield/return-binding.html#swap)。

在三个位置[断开 MCP 客户端](https://bryanxu3.github.io/AgentShield/resolution.html#mcp-after_commit)。客户端得到同一个连接错误，其中两次收件端已经提交。即使[返回结果被网关拒绝](https://bryanxu3.github.io/AgentShield/resolution.html#mcp-reply_mismatch)，用户也可能已经收到回复。[本机 stdio 实验](research/ticket_delivery/mcp_handoff/README.md)使用两个独立的 MCP 进程，将调用结果和实际收件记录逐项对照。

## 回复已经入队，还能拦住吗？

T-104 的另外两种情景从[发送队列](src/agentshield_lab/mainline/durable_outbox.py)追踪到本地接收端。

- [入队后撤销授权](https://bryanxu3.github.io/AgentShield/t104.html#revoked)。工作进程领取回复后复查授权，发现授权已撤销，在调用接收端之前取消发送。
- [接收端已写入，发送方没收到确认](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack)。发送方超时后，队列阻止重复发送。重新打开 SQLite 查到原回执后，队列状态从 `delivery_unknown` 变为 `delivered`。工单仍为 `open`，需要单独更新。

[![T-104 对比确认丢失与正常投递。两种情况都只发送了一次，只有正常路径同步更新了工单。](docs/images/t104.png)](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack)

## 在控制台体验审批流程

```sh
uv run --locked python scripts/control_plane.py --demo
```

[审批流程](src/agentshield_lab/platform/workflows.py)使用另一组独立样例。打开[本机控制台](http://127.0.0.1:8770/#platform)，切换为复核人，在「审批与处置」批准已有的内部报告申请。切回申请人，点击「复核后执行」，再点「查询原回执」。两次返回的回执编号应当一致。

**请将演示服务限制在本机回环地址。** 任何能访问演示端口的人都可以免登录切换角色。请只使用合成数据。演示不会调用模型、对外发送消息或执行真实退款。

## 已撤销 Agent 权限，回复为什么还能送达？

打开[同一张工单的两次回放](https://bryanxu3.github.io/AgentShield/resolution.html#ticket-pep_only)。客服回复已经通过核对并交给发送程序。这时管理员撤销授权，两次实验里 Agent 都不能再读工单。区别在于收件方是否在请求到达前收到了撤权决定。

| 请求到达前的操作 | 收件箱写入 | 重启后查到的证据 |
| --- | ---: | --- |
| 只撤销网关授权 | 1 次 | 原始回执 |
| 同时停用收件端的原许可 | 0 次 | 原许可已撤销的证明 |
| 给同一授权编号重新发证 | 0 次 | 原许可已被替代的证明 |

[端到端工单实验](research/ticket_delivery/README.md)串起字段授权、工具返回校验、回复依据核对、发件队列和收件端提交。17 个合成案例中，8 个在调用发送程序前停止，2 个立即成功，7 个超时。重启后只查证据，确认其中 3 个已送达、3 个原请求已无法送达，剩下 1 个仍有可能到达。查回回执后，工单状态仍可能是 `open`。

```sh
python3.12 -ISB research/ticket_delivery/run.py --case pep_only
python3.12 -ISB research/ticket_delivery/run.py --case propagated
python3.12 -ISB research/ticket_delivery/inspection/run.py --case after_commit
```

前两行比较受控超时。第三行在收件箱提交后中断本机子进程，再[只读检查两份已停写的数据库](research/ticket_delivery/inspection/README.md)。此时收件端已有回执，队列却还停在 `claimed`。

## 进程中断后，谁能接管工单？

把[核验时刻](https://bryanxu3.github.io/AgentShield/resolution.html#lease-commit_at)从到期前一秒调到正好到期。两条队列记录原先都显示“已认领”。到期前，原进程仍有处理权。到期后，[定向接管](research/ticket_delivery/recovery/README.md)用发送前独立留存的原批准核验，只更新匹配的那一次认领。

| 中断时刻 | 到期前一秒 | 正好到期 | 收件箱中的原消息 |
| --- | --- | --- | ---: |
| 刚认领 | 已认领 | 待确认 | 0 条 |
| 收件事务提交后 | 已认领 | 已送达 | 1 条 |

再看[回执晚到](https://bryanxu3.github.io/AgentShield/resolution.html#lease-late_ack)。接管程序已经核实送达，旧进程不能再把工单改成“已回复”。收件箱里只有一条消息，工单仍需单独授权处理。实验使用受控时钟、可信主机和本地 SQLite 文件。

[让整个应用退出](https://bryanxu3.github.io/AgentShield/resolution.html#handoff-after_commit)。两个全新的进程先后读取独立留存的批准、发件队列和收件记录。三者匹配才能用原回执找回丢失的确认。若[换成另一次签发](https://bryanxu3.github.io/AgentShield/resolution.html#handoff-mismatch)，即使正文和请求键相同，也会保留队列原状态。[15 组本地实验](research/ticket_delivery/handoff/README.md)有 8 组需要人工复核。

## 可选的接收端实验

这些实验在控制台之外运行，需要接收端配合，将许可、收件箱和证明放在同一个 SQLite 数据库中。

- **重新授权后，旧请求能用新权限吗？** [写入时复核](research/commit_guard/README.md)把许可版本和具体消息绑定。只看授权是否有效，7 种应拒绝的顺序中有 3 种误写。核对原许可和消息后，7 种都被拦截，3 种正常投递都成功。
- **没查到回执就能断定没送达吗？** [20 种事件顺序](research/receipt_closure/README.md)中有 3 种在首次查空后仍然送达。预先登记请求，才能区分仍可能到达和确定无法提交。
- **发送进程突然退出怎么办？** [切换 9 个中断案例](https://bryanxu3.github.io/AgentShield/resolution.html#before_commit-regrant)。只查回执可确认 3 个。再核对[原许可失效的证据](research/sender_resolution/README.md)，无需重发就能确认 7 个，其余 2 个继续保留未知。
- **可以只取消尚未送达的请求吗？** [交换提交顺序](https://bryanxu3.github.io/AgentShield/resolution.html#stop-DS)。管理员明确发起[有条件停止](research/conditional_stop/README.md)，若消息已送达就取回原回执并保留授权，否则只停止仍待处理的原许可。

`make verify-studies` 会复现实验并比较保存的证据，其中包含在指定位置中断本机测试子进程。完整测试命令为 `uv run --locked pytest -ra`。结论依赖可信主机和本地存储条件，外部服务还需要独立的授权、撤销和回执约定。

[MIT 许可证](LICENSE)
