# 本地复现

下面的命令都从仓库根目录执行。完整控制台和回归测试使用 Python 3.12、uv 和 macOS 或 Linux。文件锁依赖 POSIX 的 `fcntl`。首次安装需要获取锁定的依赖。运行实验无需模型、容器和第三方 API。

## 工单与授权联合提交

打开 `web/joint.html`，或从[复核后撤权](https://bryanxu3.github.io/AgentShield/joint.html#host_late)开始。A 请助手把工单的状态和截止时间写入自己的看板。A 必须始终负责这张工单，原来的看板写入许可也要在写入提交时仍然有效。撤权以数据库提交为生效时刻。

1. 选[异库查询的写入前时刻](https://bryanxu3.github.io/AgentShield/joint.html#host_late/query/3)。左边是实验员查到的宿主许可，已经是第 2 版，状态为已撤回。右边是发布者刚才查到的第 1 版。点“下一步”，看板出现一行。切到“联合提交”，发布者在事务里读到第 2 版，实存为零。
2. 选[持续负责](https://bryanxu3.github.io/AgentShield/joint.html#stable)，比较“异库待核”和“联合提交”。两条路径都看到有效许可。若宿主只在另一个数据库签发，要求共同提交就必须暂扣正文。8 条合法请求里，原有的 3 条仍待核，其余 5 条也会失去自动送达。联合提交要求宿主直接在工单数据库中登记并撤销许可。
3. 选[改派先提交](https://bryanxu3.github.io/AgentShield/joint.html#transfer_first/1)。发布者已经锁住授权，但还在等 B 的改派事务释放工单监测记录。这时宿主也在等发布者。切换到[改派回滚](https://bryanxu3.github.io/AgentShield/joint.html#transfer_abort)，再对照[异库先撤权](https://bryanxu3.github.io/AgentShield/joint.html#split_open)。两种情形最后都是 A 负责、原授权已撤回、看板留一行。只有独立连接第一次查到这行时的授权版本能区分先后。
4. 对比[超时后撤权回滚](https://bryanxu3.github.io/AgentShield/joint.html#timeout_abort)与[超时后撤权提交](https://bryanxu3.github.io/AgentShield/joint.html#timeout_commit)。第一次尝试都因锁超时而回滚。新事务分别得到正确写入和拦截。[确认丢失](https://bryanxu3.github.io/AgentShield/joint.html#lost_ack)则用只读对账确认先前写入，未再次发送。
5. 进入[按需查看](https://bryanxu3.github.io/AgentShield/joint.html#withdrawn)。队列只存一个随机编号。用户打开编号后，系统重新认证并从异库查权。7 组中，1 次正常返回，5 次没有返回正文，另 1 次[判定后才撤权](https://bryanxu3.github.io/AgentShield/joint.html#after_decision)，正文依然返回给调用方。取阅不能当作看板自动送达。

可以用方向键切换检查方式和观察时刻。“复制当前视图”保留请求、检查方式和时刻。从仓库根目录执行下列命令即可离线核对，最后一条还会验证被改动的中间记录不能通过检查。

```sh
python3.12 -ISB research/project_gate/joint/run.py --check
python3.12 -ISB research/project_gate/joint/run.py --case host_late
python3.12 -ISB research/project_gate/joint/run.py --probe transfer_first
python3.12 -ISB research/project_gate/joint/run.py --probe split_open
python3.12 -ISB research/project_gate/joint/run.py --pull after_decision
python3.12 -ISB tests/test_project_joint.py
```

[核验脚本](../research/project_gate/joint/run.py)先确认旧的三条路径和原存档一致，再复算新策略的决定、实际记录、授权版本与重试结果。[原生复跑步骤](../research/project_gate/joint/README.md#run-the-native-capture)在全新临时实例中启动 Odoo 18 Project 与 PostgreSQL 17.12，建立两个数据库和独立的许可签发账号。14 组额外提交与恢复试验中，10 组观察到共 15 条实际锁等待，均核对了阻塞方和目标表。离线命令只检查这些存档，不执行锁竞争。

18 个原始请求、14 组提交与恢复、7 组取阅分别使用独立合成任务。这里没有连接远程服务，也没有验证跨库原子提交、自然到期、点击撤权立即生效或已交付内容召回。定向情形不能用于估算线上误发率。

## 连续委托与同库提交

打开 `web/continuity.html`，或看[改派与最新编号一起漏报](https://bryanxu3.github.io/AgentShield/continuity.html#silent)。在“完整记录”和“网关所见”之间切换。小林中途离开过，助手复核时却只看到他已回到岗位。点“核对事件”，连接器给出的末条编号仍是 1，接收端发现不了缺口。点“同库提交”，工单库记录已从第 1 版变成第 3 版，并保留了小林曾被移出名单的事实。

```sh
python3.12 -ISB research/project_gate/continuity/run.py --check
python3.12 -ISB research/project_gate/continuity/run.py --case silent
python3.12 -ISB research/project_gate/continuity/run.py --case duplicate
python3.12 -ISB research/project_gate/continuity/run.py --case host_late
python3.12 -ISB research/project_gate/continuity/run.py --locks
python3.12 -ISB tests/test_project_publication.py
```

1. [对照正常值班](https://bryanxu3.github.io/AgentShield/continuity.html#stable)。与漏报情形相比，网关在入队和复核时得到的工单、模拟事件与最新编号都一样。只有数据库里独立记录的中断能区分这两次请求。加一位共同负责人不会中断原委托。
2. [对照复核前延期](https://bryanxu3.github.io/AgentShield/continuity.html#deadline)与[复核后延期](https://bryanxu3.github.io/AgentShield/continuity.html#late_deadline)。两者监测版本都增加一次。前者已批准最新日期，可以写入。后者仅批准旧值，不能自行替换日期，转为待核。
3. [重复提交](https://bryanxu3.github.io/AgentShield/continuity.html#duplicate)只在同库路径再次尝试。新事务看到相同内容已经提交，独立查回仍为一条。两组并发实验另计。双方争用监测行，后拿锁的一方等到超时，回滚后重新尝试。先提交改派时看板为空，先提交摘要时看板保留一条。
4. [复核后撤权](https://bryanxu3.github.io/AgentShield/continuity.html#host_late)保留了一次误发。主机的授权记录不在数据库事务里。18 条请求里有 8 条应当送达，同库核对正确完成 5 条，另有 3 条合法请求待核。结果不能估算线上误发率。

离线命令会执行现有网关、SQLite 两条对照路径和同库看板决策逻辑，核对[预期](../research/project_gate/continuity/oracle.py)、[脱敏读数](../research/project_gate/continuity/observations.json)与网页快照。它只检查已保存的 PostgreSQL 锁竞争与写入证据。要实际重跑触发器和并发操作，请按照[原生复现步骤](../research/project_gate/continuity/README.md#run-with-odoo)启动独立空库。实验新增触发器和监测表，普通 Odoo 安装不自带这些机制。该组独立于下面的 16 条请求与 8 组 SQLite 回放。

## 撤权和摘要入库

从上一组的[复核后撤权](https://bryanxu3.github.io/AgentShield/continuity.html#host_late)点“继续看撤权和写入谁先提交”，或直接打开 `web/grant.html`。这次只沿用工单 Q-17 已批准的状态与截止时间，固定原请求和第 1 版授权，不再运行 Odoo。业务约定撤权在提交时生效。

1. [末次查询后撤权](https://bryanxu3.github.io/AgentShield/grant.html#between)。末次查询和异步副本都看到第 1 版，实际提交时原表已经是第 2 版。改成[查询前撤权](https://bryanxu3.github.io/AgentShield/grant.html#lag)，就只有延迟同步的副本误发。
2. [重新批准小林](https://bryanxu3.github.io/AgentShield/grant.html#regrant)。同一编号的授权变成有效的第 3 版，原请求仍绑定第 1 版。再对照登记错人和登记错看板，检查同版不同范围也能停止。
3. [写入先拿锁](https://bryanxu3.github.io/AgentShield/grant.html#board_first)。点“只看最终”，三条路径都是第 2 版已撤回、实存一条。再看提交顺序，只有锁定原表时，独立连接先查到第 1 版有效且摘要已保存。其余两条路径中，撤权先提交，摘要随后才写入。
4. [撤权先拿锁](https://bryanxu3.github.io/AgentShield/grant.html#revoke_first)。切换写入回滚、撤权回滚和重复提交，核对中间与最终的行数。5 组实际等待都检查了阻塞方、锁等待和授权表锁。另有 2 组对照允许撤权在写入事务结束前提交。

```sh
python3.12 -ISB research/project_gate/grant/run.py --check
python3.12 -ISB research/project_gate/grant/run.py --case between
python3.12 -ISB research/project_gate/grant/run.py --case regrant
python3.12 -ISB research/project_gate/grant/run.py --probe board_first
python3.12 -ISB research/project_gate/grant/run.py --probe remote_open
python3.12 -ISB tests/test_project_grant.py
```

以上只复核存档。要实际运行锁竞争，请按[原生步骤](../research/project_gate/grant/README.md#reproduce-the-postgresql-capture)用 PostgreSQL 17.12、Python 3.12 和 psycopg2 2.9.9 在本机临时空库复跑。每种方法各 10 个情形，7 组并发实验独立计算，与上一轮 18 条请求分开。本机的独立事务模拟远端查询，手动控制同步时点的表模拟副本。锁住副本不能约束其他系统里的撤权，也没有验证自然到期或跨库投递。

## 值班摘要

直接打开 `web/project.html`，或查看[共享项目里的改派](https://bryanxu3.github.io/AgentShield/project.html#reassigned)。页面无需登录。点汇总表“完整复核”一行的两个误发，可以逐一查看失败发生在哪个时刻。再点“让看板在写入时核对改派记录”，看接收端拿到哪些证据才会停止写入。

```sh
python3.12 -ISB research/project_gate/run.py --check
python3.12 -ISB research/project_gate/run.py --case regrant
python3.12 -ISB research/project_gate/run.py --case untracked
python3.12 -ISB research/project_gate/run.py --case missing
python3.12 -ISB research/project_gate/run.py --board returned
python3.12 -ISB research/project_gate/run.py --board gap
python3.12 -ISB research/project_gate/run.py --board silent
python3.12 -ISB tests/test_project_gate.py
```

1. 核对[预先固定的任务预期](../research/project_gate/oracle.py)和[真实读取记录](../research/project_gate/observations.json)。两次改派又改回都出现 A → B → A，只有 `regrant` 的宿主同步撤去并恢复了操作权限。委托由第 1 版变为第 3 版，旧任务因此被拦下。`untracked` 的两端仍是第 1 版，完整复核也误发。
2. 在 `missing` 里，Odoo 返回过负责人，模拟适配器把这项证据丢了。助手不能从原请求猜测当前负责人。原始读数中的 `board` 是实验员写入前另查的状态，三种方法都不能提前拿它判定。
3. [追加的 8 组实验](../research/project_gate/board_protocol.md)只复用三组已测工单记录，模拟事件编号和事件源声明的最新编号。看板先确认编号从 1 到末条都齐全，再检查中途有没有改派。`gap` 缺第 2 条，等待核实。`silent` 把两次变更连同最新编号一起漏报，接收端看到的证据和正常情形完全一样，仍然误发。

离线命令会重新执行网关、SQLite 写入和独立判分，不会重新启动 Odoo。要复测原生读取，请按[独立复现实验说明](../research/project_gate/README.md#reproduce-the-native-capture)准备对应源码和 PostgreSQL 17.12。运行器只使用临时 Unix 套接字和空数据库，停服后保留脱敏结果供比对。页面中的时间采用北京时间，原生记录为 UTC。

## 直查收件箱

直接打开 `web/witness.html`，或从[南区回执改标成北区](https://bryanxu3.github.io/AgentShield/witness.html#relabel)开始。先收起底账，观察原方法回查一次就确认送达，直查则把「内容相符」和「未查到」分开。展开底账，核对实际来源和北区收件行。再对照[两区都有 1 号](https://bryanxu3.github.io/AgentShield/witness.html#twins)与[正常提交](https://bryanxu3.github.io/AgentShield/witness.html#match)，两组接口判定完全一样，手中回执的真实来源却不同。

```sh
python3.12 -ISB research/order_delivery/witness/run.py --check
python3.12 -ISB research/order_delivery/witness/run.py --case renumber
python3.12 -ISB research/order_delivery/witness/run.py --case shadow
PYTHONPATH=src python3.12 -BS -m unittest discover -s tests -p test_receipt_witness.py
```

第一条命令为每例新建临时 SQLite 文件，与[独立判定表](../research/order_delivery/witness/oracle.py)、[保存的原始记录](../research/order_delivery/witness/results.json)、网页数据和页面摘要逐项核对。单例命令只运行选中的情形。`north` 按顺序保存操作、写入代次和本地编号。`registered` 是宿主实际选择的库，`registered_origin` 是库内标注的租户。实验员在锁库前另查底账，复核函数看不到这份答案。

[宿主接口](../src/agentshield_lab/mainline/receipt_witness.py)按完整原批准固定登记两个存储及各自的管理方。复核权要匹配用户、Agent、任务、会话、租户和批准资源。查前失权不接触收件库，查后换版或撤权暂扣两个判定。报告库可以在登记后离线，复核只用手中已有的回执。直查最多尝试一次只读连接，按操作匹配批准、正文和实际写入代次，再将本地编号与回执核对。没有回执也可以确认提交，查空、上锁或两路同源都不足以认定未送达。

对照[登记错库](https://bryanxu3.github.io/AgentShield/witness.html#misroute)与[副本也被改标](https://bryanxu3.github.io/AgentShield/witness.html#shadow)。只有前者还能靠库内来源查出冲突。后者的文件编号、登记管理方和来源标签都能通过检查，真正的北区收件箱却是空的。登记信息和文件由可信宿主维护，不能从连接器的回答推导。完整的[接口示例、计数口径与边界](../research/order_delivery/witness/README.md)列出 16 个合成场景。

## 跨系统回执复核

[从北区查到南区回执](https://bryanxu3.github.io/AgentShield/renewal.html#audit/tenant)开始。对照连接器指向的库、返回来源和北区工单台实存行数。切到[来源被改写](https://bryanxu3.github.io/AgentShield/renewal.html#audit/relabel)，底账完全相同，唯一改变的是连接器把南区改标成北区，完整核对也会误判。

```sh
python3.12 -ISB research/order_delivery/renewal/audit.py --check
python3.12 -ISB research/order_delivery/renewal/audit.py --case rotated
PYTHONPATH=src python3.12 -BS -m unittest discover -s tests -p test_receipt_audit.py
```

[复核脚本](../research/order_delivery/renewal/audit.py)在 13 份临时 SQLite 文件中构造 10 例。每例依次比较只查操作与编号、核对完整交付证据、再叠加独立查证权三种方法。前两种对照不检查查证权。第三种的调用次数记为 `lookups`，返回来源记为 `reported`。底账由另一条连接读取，`source` 是实际文件里的系统与租户，`target_rows` 是指定收件箱中的行数。实验员查看的底账和授权版本仅供验证，复核函数本身只返回固定判定。

[查前撤权](https://bryanxu3.github.io/AgentShield/renewal.html#audit/revoked)时，第三种方法没有调用连接器。[查询中原样换权](https://bryanxu3.github.io/AgentShield/renewal.html#audit/rotated)时，`inspection_versions` 从 1 变成 2，接口返回 `authorization_changed`。这个版本属于复核人，收件端仍在第 3 代。[查空](https://bryanxu3.github.io/AgentShield/renewal.html#audit/missing)和[排他锁导致的查询失败](https://bryanxu3.github.io/AgentShield/renewal.html#audit/unavailable)都不能证明没有交付。[接口约定](../research/order_delivery/renewal/README.md#cross-system-receipt-audit)和[固定判定表](../research/order_delivery/renewal/oracle.py)可独立核对。

## 重授与回执

[先让旧请求 A 在途](https://bryanxu3.github.io/AgentShield/renewal.html#pending/NAB)。选择第一行的「错用 A」，查看新请求 B 返回的回执实际属于谁。切到[停收前 A 已经入箱](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB)，对照第三行和第四行。两者都核对授权代次，只有按操作编号去重的一行给 B 单独写入了收件记录。

```sh
python3.12 -ISB research/order_delivery/renewal/run.py --check
python3.12 -ISB research/order_delivery/renewal/run.py --case NAB
python3.12 -BS -m unittest discover -s tests -p test_order_renewal.py
```

第一条命令只用标准库，实际创建 48 个临时 SQLite 收件箱。两种初始状态各有六种顺序，每种顺序跑四种方法。每次提交后用独立连接查询收件行和回执归属，再和[独立判定表](../research/order_delivery/renewal/oracle.py)、[网页记录](../research/order_delivery/renewal/results.json)核对。第二条命令只打印重授通知 N、旧 A、新 B 依次到达的两种初始状态。最后固定重试 A、B 各一次。[本轮](../research/order_delivery/renewal/README.md)仅验证受信收件端，源库撤权见下节。

## 跨库交付

从[通知比消息晚到](https://bryanxu3.github.io/AgentShield/delivery.html#PRDFA/D)开始。先看投递点的原账号试读和收件箱，再点「停收」「确认」。前三种方法下，原账号已经读不到，收件箱仍写进一行。第四种也写进一行，但它延后了数据库撤权，写入时原账号还能读到。切换下方的三种判断界线，同一次写入会得到不同结论。

把停收通知移到[消息之前](https://bryanxu3.github.io/AgentShield/delivery.html#PRFDA/D)，再对照[迟到的旧授权](https://bryanxu3.github.io/AgentShield/delivery.html#old_grant/O/ack)。按到达顺序覆盖时，即使停收已经确认，第 1 代旧授权仍能覆盖第 2 代撤权。再看[提交后丢失回执](https://bryanxu3.github.io/AgentShield/delivery.html#delivery_after/V)，区分收件箱里已存在的行和发送端暂时未知的结果。

以下命令只用 Python 标准库核对记录，另用临时 SQLite 文件测试收件进程退出和恢复。

```sh
python3.12 -ISB research/order_delivery/oracle.py
python3.12 -BS -m unittest discover -s tests -p test_order_delivery.py
```

按[数据库重跑说明](../research/order_delivery/README.md)准备 PostgreSQL 17.12、psycopg 和固定版 AccessRisk 输入后运行下列命令。真实复现使用同一台机器上的临时 PostgreSQL 队列、独立 SQLite 收件进程和受控管道。每种方法各跑 10 个完整时序，另外 13 个对照单列。结果只说明这些人工安排的顺序。

```sh
python3.12 -IB research/order_delivery/run.py \
  --accessrisk "$ACCESSRISK" --postgres-bin "$PG17_BIN" --check
```

## 入队核对

在[撤权再授回](https://bryanxu3.github.io/AgentShield/orders.html#handoff/regrant)中选择撤权点和入队点，查看读者能否读到行、授权代次有没有变化。然后对照[十条时序记录](../examples/record_read/postgres/handoff/results.json)的 `regrant` 和 `untracked`。第一条维护了代次，第二条直接撤掉角色。两者在入队时的真实读权不同。

```sh
python3.12 -ISB examples/record_read/postgres/handoff/verify.py
```

这条命令离线核对结果、网页快照和事务约束。重跑真实数据库时按[环境与命令](../examples/record_read/postgres/handoff/README.md)准备 PostgreSQL 17 及固定版 AccessRisk 输入。[表与触发器](../examples/record_read/postgres/handoff/schema.sql)记录订单修订，[宿主代码](../examples/record_read/postgres/handoff/admission.py)在持锁期间比较并插入。结果止于写入内部队列，下面的 T-104 另测交付与回执。

## 逐步核对 T-104

```bash
PYTHONPATH=src python3 -S scripts/learn_t104.py
PYTHONPATH=src python3 -S scripts/learn_t104.py --scenario lost-ack --json
```

`-S` 让 Python 跳过第三方库目录。命令使用新建的临时 SQLite 文件，结束后清理。直接打开 [T-104](https://bryanxu3.github.io/AgentShield/t104.html) 可查看同一套实验的离线快照。完整运行会按检查点逐项与正常路径比较，单独选取一种条件时只返回该条件的记录。

| 条件 | 首次分歧 | 从记录中核对 |
| --- | --- | --- |
| `normal` | 正常路径 | 接收端收到 1 次，队列为 `delivered`，工单为 `replied` |
| `extra-field` | 第 2 步，调用前 | 申请了范围外的邮箱字段，未读客户后端 |
| `misbound` | 第 3 步，返回时 | 后端已读，客户引用不符，未产生客户上下文对象 |
| `revoked` | 第 6 步，投递前 | 队列已领取，复查授权失败，实际发送 0 次 |
| `lost-ack` | 第 6 步，接收后 | 接收端已提交，队列先进入 `delivery_unknown`，对账后变为 `delivered`，工单仍为 `open` |

[执行脚本](../scripts/learn_t104.py) 只替换各条件对应的故障点。接收端把回执持久化后再模拟确认丢失。脚本重新打开 SQLite，按幂等键查原回执，避免把超时直接当作发送失败。修复工单镜像是另一个实验，不改变这五组记录。

### 自选两次执行作对照

```sh
PYTHONPATH=src python3.12 -BS scripts/learn_t104.py --scenario misbound --against extra-field --json
PYTHONPATH=src python3.12 -BS scripts/learn_t104.py --scenario lost-ack --against revoked
```

第一组在请求授权时就已分开，但最终都没有记录进入上下文。第二组工单均为 `open`，一组收件端已有回执，另一组在发送前被拦截。[浏览器对照](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack/vs/revoked)可筛选差异并跳到实际检查点。两次运行使用独立的临时环境。

## 用独立连接复核订单权限

[应用与数据库](https://bryanxu3.github.io/AgentShield/orders.html#residual)展示 10 种配置的订单查询与独立验收。[缓存与授权边界](https://bryanxu3.github.io/AgentShield/orders.html#control/old_cached_value)另列 11 个对照。应用拒绝读取状态时，其他字段仍可能可读。缓存命中时应用可能完全不访问数据库。

```sh
python3.12 -ISB examples/record_read/postgres/verify.py
python3.12 -ISB examples/record_read/postgres/export_web.py --check
```

第一条核对记录并用模拟游标运行实际应用检查，第二条逐字节比对页面。两条均不连接 PostgreSQL。按[跨仓库实验说明](../examples/record_read/postgres/README.md)可在一次性 PostgreSQL 集群重跑。只使用本地受信的 AccessRisk 版本。

再运行 `python3.12 -ISB examples/record_read/postgres/freshness/verify.py`，离线核对[三种缓存处理方式](../examples/record_read/postgres/freshness/README.md)。先看更新已提交时新旧事务的读值，再看选完记录后才撤权的对照。后者可以检验复查与交付之间的时间差。

## 查到同金额的其他租户记录

打开 [R17 费用查询](https://bryanxu3.github.io/AgentShield/read.html#relabel-cross)，也可以在本地打开 `web/read.html`。选择北区 → 南区，依次切换三种缓存策略。留意实际来源、声明来源和合法请求是否得到正确回复。只核对金额无法发现错单。

```sh
python3.12 -ISB examples/record_read/selection/run.py --check
python3.12 -ISB examples/record_read/acceptance/export_view.py --check
```

第一条重算 15 组候选选择对照。第二条使用已保存的验收结论，重算 SQLite 路径、代价和网页快照。要重新生成验收结论，请在独立环境安装 [RowProbeKit 并运行成对测试](../examples/record_read/acceptance/README.md)。这项可选依赖只用于测试。

### 在收件端区分已提交与已回滚

```sh
python3.12 -ISB examples/record_read/delivery/run.py --case lost_confirmation
python3.12 -ISB examples/record_read/delivery/run.py --case rolled_back
python3.12 -ISB examples/record_read/delivery/run.py --check
python3.12 -ISB examples/record_read/delivery/test_delivery.py
```

对比 `rows` 的 `[1, 1]` 和 `[0, 1]`。它们由另一条连接在尝试后读取。查看 [14 组现场顺序与限制](../examples/record_read/delivery/README.md)时，把故意分开检查和写入的 `split_check` 留作对照。其余 13 组使用独立的数据库，18 次尝试共留下 6 行，未见撤权提交后新增的收件行。

## 区分撤销读取权和拦截在途消息

[对照页面](https://bryanxu3.github.io/AgentShield/resolution.html#ticket-pep_only)和下列命令使用相同的合成工单。接收端有自己的许可记录和本地事务。这个实验单独运行，不会改写前面五种情景。

```bash
python3.12 -ISB research/ticket_delivery/run.py --case pep_only
python3.12 -ISB research/ticket_delivery/run.py --case propagated
python3.12 -ISB research/ticket_delivery/run.py --case pending
```

先对比前两行，都有 `new_read = grant_missing_or_revoked`，都已调用一次发送程序。`attempts` 是领取次数，`sent` 是调用发送程序的次数，`effects` 是收件箱实际写入的行数。

| 观察项 | `pep_only` | `propagated` |
| --- | --- | --- |
| 新读取 | 拒绝 | 拒绝 |
| 迟到的写入请求 `late` | `accepted` | `denied` |
| 收件箱行数 `effects` | 1 | 0 |
| 核对凭据 `proof` | `receipt` | `revoked` |
| 恢复后的队列 `final` | `delivered` | `not_delivered` |

第三行保留仍可能送达的请求。`effects = 0` 只说明当下没有记录，缺少终局证据时保持 `delivery_unknown`。三行都不触发重发。业务接口返回的通用拒绝也无法说明收件结果。

### 如果发送进程突然退出

```bash
python3.12 -ISB research/ticket_delivery/inspection/run.py --case after_commit
python3.12 -ISB research/ticket_delivery/inspection/run.py --case after_revoke
python3.12 -ISB research/sender_resolution/run.py --case before_commit regrant
python3.12 -ISB research/conditional_stop/run.py --order SD
python3.12 -ISB research/conditional_stop/run.py --order DS
```

1. 在[收件端提交后中断](https://bryanxu3.github.io/AgentShield/resolution.html#ticket-pending~after_commit)，观察 `claimed / active / receipt`。原回执已经存在，发件队列仍在等待更新。换到 `after_revoke`，许可失效并不代表已存在持久的未送达证明。[只读检查](../research/ticket_delivery/inspection/README.md)不会补写证明。只在两端停写、文件稳定且来源可信时检查现有副本。
2. [重发许可的案例](https://bryanxu3.github.io/AgentShield/resolution.html#before_commit-regrant)在原请求提交前终止子进程。对账程序核对原消息及原许可被替换的证明。新的许可不能替代旧请求的凭据。
3. 在[管理员有条件停止](https://bryanxu3.github.io/AgentShield/resolution.html#stop-SD)实验中，`S` 表示管理员操作，`D` 表示消息提交。先执行 `S` 会阻止尚待处理的请求。先完成 `D` 则返回原回执，保留授权。超时不会自动触发管理员操作。

### 复核到期的认领

[移动时间点](https://bryanxu3.github.io/AgentShield/resolution.html#lease-claim_at)，区分“工作进程不再持有任务”和“消息没有送达”。六个时点样例使用独立文件。每次测试都记录另一笔已到期任务的状态，便于比较全队列批处理和单笔接管。

```sh
python3.12 -ISB research/ticket_delivery/recovery/run.py --case claim_before
python3.12 -ISB research/ticket_delivery/recovery/run.py --case claim_at
python3.12 -ISB research/ticket_delivery/recovery/run.py --case commit_at
python3.12 -ISB research/ticket_delivery/recovery/run.py --case late_ack
python3.12 -ISB research/ticket_delivery/recovery/run.py --check
```

前两行只差一秒。`claimed` 表示仍由原进程持有，`delivery_unknown` 表示接管后仍缺少结案证据。第三行中收件端已提交，`receipt` 使队列转为 `delivered`。第四行让旧进程在接管完成后返回，确认工单仍为 `open`、发送调用只有一次。最后一行重建 [14 组观察](../research/ticket_delivery/recovery/results.json)，其中 11 组中断子进程，3 组暂停后恢复线程。

如果整个应用都退出了，按顺序对照[这三种情况](../research/ticket_delivery/handoff/README.md)。写入原批准时中断会留下未完成的事务。收件已经提交时可以用原回执结案。换入另一份队列和收件记录后，恢复被拒绝，原始记录不变。

```sh
python3.12 -ISB research/ticket_delivery/handoff/run.py --case during_save
python3.12 -ISB research/ticket_delivery/handoff/run.py --case after_commit
python3.12 -ISB research/ticket_delivery/handoff/run.py --case mismatch
python3.12 -ISB research/ticket_delivery/handoff/run.py --check
```

最后一行覆盖 15 组测试，每组启动两个全新的核验进程。第二次核验不能额外写入收件记录或再次改变队列。`review` 是本地程序给出的处理建议，不能把它当成实际写入的新队列状态。

[通过 MCP 客户端重做核验](../research/ticket_delivery/mcp_handoff/README.md)时需要项目锁定的 SDK。以下命令分别验证读取返回错配、提交返回错配和原批准丢失。客户端看到同一个错配码时，先判断调用处在读取还是提交阶段。前者需要重读，后者应先核对回执。

```sh
uv run --locked --python 3.12 python -IB research/ticket_delivery/mcp_handoff/run.py --case refresh_mismatch
uv run --locked --python 3.12 python -IB research/ticket_delivery/mcp_handoff/run.py --case reply_mismatch
uv run --locked --python 3.12 python -IB research/ticket_delivery/mcp_handoff/run.py --case lost_approval
uv run --locked --python 3.12 python -IB research/ticket_delivery/mcp_handoff/run.py --check
```

11 组案例共启动 22 个 stdio 会话。118 次工具调用包含 3 次被中断的提交和 55 次核验会话调用。这里用主机启动时的独立核验生成只读快照，观察工具不会再次核对磁盘。重新读取快照不能证明此刻仍有业务权限。

[接入说明](../research/ticket_delivery/recovery/README.md)给出独立留存批准的接口。若要在浏览器核对结果，安装 Playwright 及相应浏览器后运行 `uv run --locked --group browser python scripts/verify_resolution_view.py --browser webkit`，也可将 `webkit` 换成 `chrome`。

各组实验分别测试受控超时、进程中断、认领到期以及提交顺序。样本有各自的条件和分母，不能相加得到生产环境成功率。可在[工单实验](../research/ticket_delivery/README.md)、[发送端对账](../research/sender_resolution/README.md)和[条件停止](../research/conditional_stop/README.md)中定位程序和完整记录。

## 在控制台复核内部报告

```bash
uv sync --locked
uv run --locked python scripts/control_plane.py --demo
```

打开 [本机控制台](http://127.0.0.1:8770/#platform)。如需更换端口，可追加 `--port 8771`。控制台在临时目录中创建演示身份、签名密钥、数据库和样例，浏览器刷新会保留当前进度，服务重启后重新生成。

1. 在「风险与调查」核对新设备登录、批量读取和外连的来源与时间。读取记录有 1,280 行，90 秒后出现 384 KiB 外连。日志没有记录传输内容，无法据此确认外传了哪些数据。
2. 在右上角切换为复核人，进入「审批与处置」，检查已有的内部报告申请、证据和接收方后点「批准」。
3. 切回申请人，在「审批与处置」点「复核后执行」，再点「查询原回执」。两次返回的回执 ID 应相同。点击「审计与 Trace」可核对相关操作。
4. 若委托已过期，重启服务，使用重新创建的样例。也可以在「授权与数据流」选择一项任务，签发新委托、读取证据并整理带来源的材料，再发起申请。

两种身份可从同一浏览器切换，适合检查角色权限和审批状态。控制台的投递只写入本地演示状态。上面的 T-104 实验另用独立的队列和接收器。

## 检查实验记录

```bash
uv run --locked pytest -ra
make verify-studies
```

| 实验 | 方法和判定依据 |
| --- | --- |
| [字段授权](../scripts/verify_task_policy.py) | 枚举资源、字段、委托状态、模型用途、权限收窄和接收方。对 216 组输入分别计算逐资源映射和字段并集的预期结果，比较 Python 策略、[Rego 源码](../deploy/policies/usage.rego) 的摘要与保存的 OPA 决策。 |
| [工具返回](../scripts/study_return_binding.py) | 使用本地 API 实读合成对象，对照直接核验和逐次绑定。即使两份内容相同，也检查调用与返回对象是否匹配。重复提交和六线程并发均检查首次消费记录。 |
| [迟到日志](../scripts/study_event_arrival.py) | 五条固定事件有 120 种顺序，每种有 16 种分批方法。逐批向 SQLite 写入，和独立的事件时间匹配逻辑比较，再原样重放。历史案件数和外连次数分别统计。 |
| [回复核验](../scripts/verify_reply_facts.py) | 在两套独立数据库上运行 16 组脚本提议。直接提交正文与服务端按已读字段、登记政策生成正文分别计数，依据接收端实际记录检查是否应当送达。 |
| [回执恢复](../scripts/verify_receipt_recovery.py) | 在队列、接收端、工单镜像三份数据库上复核 20 种条件，包含重启、并发和回滚。只有证据一致时才更新镜像，单独统计是否额外发送。 |

`make verify-studies` 逐项检查页面快照，包含 T-104 和回复核验测试。快照只存合成实验的输入条件、投影和判定结果。修改源码后出现不一致时，先检查差异，避免覆盖原记录。单项复算可执行以下命令。

```bash
uv run --locked python scripts/verify_task_policy.py --check
uv run --locked python scripts/study_return_binding.py --check
uv run --locked python scripts/study_event_arrival.py --check
uv run --locked python scripts/verify_reply_facts.py --case wrong-region --json
uv run --locked python scripts/verify_receipt_recovery.py --check
```

默认运行不启动 OPA。如需独立复核已保存的策略决策，可选用支持 Rego v1 的本地 OPA。在单独终端中仅加载本仓库的策略，然后比较实时判定和快照。脚本检查加载的策略源码，且只接受 IPv4 回环地址。

```bash
opa run --server --addr 127.0.0.1:8181 deploy/policies/usage.rego
# 在另一个终端执行
uv run --locked python scripts/verify_task_policy.py --opa-url http://127.0.0.1:8181 --check
```

## 协议和界面

[协议回归](../tests/test_platform_integrations.py) 在随机本机端口启动临时服务，用 MCP 客户端调用 `governed_read`，并通过 CPEX SDK 验证 ContextForge 插件的调用前和返回后钩子。这个检查没有启动整个 ContextForge 网关。CPEX 需要 Python 3.12 或以上。

```bash
uv run --locked pytest tests/test_platform_integrations.py
make lint
make verify-console
```

`make lint` 需要 Node.js，用于检查浏览器脚本语法。`make verify-console` 使用 Playwright 和已安装的 Google Chrome，检查临时账号、免登录演示、审批和离线实验页面。脚本只访问自身启动的回环服务和仓库内的页面。
