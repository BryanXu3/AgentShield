# 本地复现

下面的命令都从仓库根目录执行。完整控制台和回归测试使用 Python 3.12、uv 和 macOS 或 Linux。文件锁依赖 POSIX 的 `fcntl`。首次安装需要获取锁定的依赖。运行实验无需模型、容器和第三方 API。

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
