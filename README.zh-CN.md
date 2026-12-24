# AgentShield

AgentShield 是一个在本机运行的 AI Agent 与 MCP 工具授权网关。它按任务限制 Agent 可以读取的字段，核对工具返回的记录，并在投递已入队的回复前复查授权。

[回放一次越权拦截](https://bryanxu3.github.io/AgentShield/t104.html#extra-field) · [English](README.md) · [复现指南](docs/reproduction.md) · [安全边界](SECURITY.md)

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

## 用 MCP 客户端验证网关

[MCP 服务](src/agentshield_lab/platform/api.py)在 `/mcp/` 提供 `governed_read` 工具。[集成测试](tests/test_platform_integrations.py)会启动本机 HTTP 服务，用标准 MCP 客户端发起调用。未携带凭据的请求得到 HTTP 401。使用委托令牌读取同一客户的两个字段时，返回的 `object.content` 为 `{"segment":"plus","region":"west"}`。

安装 [uv](https://docs.astral.sh/uv/) 后，在仓库根目录运行以下命令。

```sh
uv sync --locked --python 3.12
uv run --locked pytest tests/test_platform_integrations.py
```

- **字段权限属于哪个资源？** 在[任务范围](src/agentshield_lab/platform/delegation.py)里明确指定只允许读取 A 库的标题和 B 库的正文，网关就会拒绝读取 A 库的正文。旧客户端省略 `scope` 时，默认授权范围更宽。[对比两种策略](https://bryanxu3.github.io/AgentShield/policy-lab.html#case/37)。
- **返回结果属于哪次调用？** 两次读取可能得到完全相同的内容。只核对对象完整性时，两份有效结果可以互换。[ContextForge 适配器](src/agentshield_lab/platform/contextforge.py)为[每次调用分配独立标识](src/agentshield_lab/platform/invocation.py)，网关据此拒绝错换或重复提交的结果。[回放两次读取](https://bryanxu3.github.io/AgentShield/return-binding.html#swap)。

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

## 可选的接收端实验

这两项实验需要接收端配合，把授权记录、收件箱和回执放在同一个 SQLite 数据库中。它们独立于控制台和上面的五种工单情景。

- [**撤销后重新授权**](research/commit_guard/)。同一条消息重新获批后，旧请求看起来也有了权限。只查当前授权是否有效，在 7 种应拒绝的事件顺序中误写了 3 次。在写入事务内核对原授权和消息内容后，7 种全部拦截，另 3 种应放行的投递均成功。
- [**查不到回执**](research/receipt_closure/)。20 种事件顺序中，有 3 种在首次查不到回执后仍然送达。提前登记请求后，接收端对其中 6 种情况给出「待确认」，没有把后来送达的请求误判为不可能送达。另有 9 种中断恢复情景，接收端确认 5 次已送达、4 次原请求已无法送达。发送队列中的后 4 条记录仍为未知。

```sh
python3.12 -I -S -B research/commit_guard/run.py --order PRGC
python3.12 -I -S -B research/receipt_closure/run.py --order QD
```

运行 `make verify-studies` 会复算实验并与已保存的记录对照，其中包括在指定位置中断本机测试子进程。完整测试命令为 `uv run --locked pytest -ra`。上述结果仅覆盖列出的事件顺序和本地存储条件，无法保证外部服务恰好投递一次。

[MIT 许可证](LICENSE)
