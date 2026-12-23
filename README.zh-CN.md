# AgentShield

[T-104 工单回放](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack) · [English](README.md) · [复现实验](docs/reproduction.md) · [安全边界](SECURITY.md)

AgentShield 是一个在本机运行的 Agent 工具授权网关。它把读取权限绑定到用户、Agent、任务、资源和字段，在工具返回、材料派生、审批和投递时重新检查授权。

以重复扣款工单 T-104 为例，客服需要客户的服务等级和地区。多申请一个邮箱字段，应在读取前被拒绝。若请求合法，但后端返回其他客户的记录，网关应在接收结果时拒绝创建上下文对象。两种情况下都没有客户数据进入上下文，区别在于后端是否实际读取过数据。

## 刚撤销的审批又开了，旧消息还可以写进去吗？

发送端核对通过后，管理员撤销授权，又为同一条消息重新授权。写入时查询“当前有效”得到的答案是肯定的，但排队的请求带的是上一份许可。

[切换事件顺序](https://bryanxu3.github.io/BryanXu3/?lang=zh#commit) · [实验记录](research/commit_guard/) · [接收端协议](research/commit_guard/protocol.md) · [实现](src/agentshield_lab/mainline/commit_guard.py)

在十种事件顺序中，三种允许写入，四个方案都能正常投递。剩下七种应该拒绝。只在发送端核对会误写七次，接收端提前核对版本会误写三次，写入时只查有效位也会误写三次。后两个方案各错三次，却只有一种错误顺序重合。在同一 SQLite 事务里核对原授权和消息内容、写入收件箱、记录回执后，七种都未误写。

```sh
python3 -I -S -B research/commit_guard/run.py --order PRGC
python3 -I -S -B research/commit_guard/run.py --check
```

第二条命令会在临时目录重放所有顺序，并在指定位置强制结束 18 个实验子进程以检查恢复行为。该接收端需要显式接入。它只约束与授权表共用本地数据库的收件箱，无法替外部邮件服务做原子提交。

## 查不到回执，可以直接关闭工单吗？

先查回执，再让延迟的消息送达。20 种事件顺序中，把空结果直接判为关闭，会有 **3 次**被后续写入推翻。[接收端协议](research/receipt_closure/)在投递前登记原始请求。首次查询保留 6 次待确认，本组顺序没有误关闭。

另行重跑 9 个投递中断场景，接收端找回 5 条成功回执，确认 4 个原请求已无法提交。发送队列仍保留 4 个未知。该结论依赖事先登记、可信的接收端数据库和不可逆的授权历史。不能据此回填旧系统的记录。

[切换查询时机](https://bryanxu3.github.io/BryanXu3/?lang=zh&query=QD#commit) · [实现](src/agentshield_lab/mainline/receipt_closure.py) · [中断与竞争记录](research/receipt_closure/results.json)

```sh
python3 -I -S -B research/receipt_closure/run.py --order QD
```

## 运行

在仓库根目录使用 Python 3.12，运行以下命令即可复现五种工单路径。实验只使用标准库和临时 SQLite 数据库。

```bash
PYTHONPATH=src python3 -S scripts/learn_t104.py
```

克隆仓库后，也可以直接用浏览器打开本机的 `web/index.html` 查看离线快照。选择 [确认丢失](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack)，可分别核对队列、接收端和工单。接收端已有回执时，发送方可以对账，工单状态仍需单独同步。

完整控制台需要 macOS 或 Linux、Python 3.12 和 uv。

```bash
uv sync --locked
uv run --locked python scripts/control_plane.py --demo
```

打开 [本机控制台](http://127.0.0.1:8770/#platform)。在「风险与调查」核对关联事件，切换为复核人，在「审批与处置」批准已有的内部报告申请。切回申请人执行，再点「查询原回执」，两次返回的回执编号应相同。重启服务可重置样例。

## 核心实现

| 检查点 | 实现与验证 |
| --- | --- |
| 委托范围 | [按资源编译字段与用途](src/agentshield_lab/platform/delegation.py)，[比较字段并集与逐资源授权](https://bryanxu3.github.io/AgentShield/policy-lab.html#case/37) |
| 工具返回 | [MCP 网关](src/agentshield_lab/platform/api.py) 暴露 `governed_read`。[逐次绑定](src/agentshield_lab/platform/invocation.py) 将请求与返回对象关联并记录首次消费，[合成对照](https://bryanxu3.github.io/AgentShield/return-binding.html#swap) 覆盖错换、重复和并发 |
| 事件与证据 | [事件关联](src/agentshield_lab/platform/telemetry.py) 按事件发生时间计算，案件保留当时引用的来源版本。[调整送达顺序](https://bryanxu3.github.io/AgentShield/arrival.html#ABEDC-14) 可观察同一次外连如何关联多张案件 |
| 审批与执行 | [LangGraph 工作流](src/agentshield_lab/platform/workflows.py) 在审批处暂停。[控制面](src/agentshield_lab/platform/control.py) 核对当前身份、证据和接收方，在同一 SQLite 事务中记录处置与回执 |
| 业务回复 | [事实核验](src/agentshield_lab/mainline/verified_reply.py) 将结构化提议与已读字段和登记政策比较。[配对实验](https://bryanxu3.github.io/AgentShield/verification.html#wrong-region) 通过本地接收端检查实际送达内容 |

## 测试

```bash
uv run --locked pytest -ra
make verify-studies
```

测试覆盖真实的本机 MCP 请求、授权变更、审批失效与回执恢复。默认策略由 Python 执行。字段实验离线校验已保存的 OPA 决策和 Rego 文件摘要。所有案例均为合成数据，默认没有模型推理、外部投递或真实退款。实验中的通过数只描述各自的输入集合。

[MIT License](LICENSE)
