# AgentShield

A local authorization gateway for AI agents and MCP tools. It binds a tool call to the user, task, resource and permitted fields, then checks the returned object and any later delivery.

[Replay a support ticket](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack) · [中文](README.zh-CN.md) · [Reproduction guide](docs/reproduction.md) · [Security model](SECURITY.md)

## Can a revoked request use a fresh approval?

The sender checks permission. An administrator revokes it and approves the same reply again before it reaches the inbox. A check for “active” now passes. The queued request still carries the old approval.

[Reorder the events](https://bryanxu3.github.io/BryanXu3/?lang=en#commit) · [Experiment](research/commit_guard/) · [Recipient protocol](research/commit_guard/protocol.md) · [SQLite implementation](src/agentshield_lab/mainline/commit_guard.py)

| Check before writing | Stale writes in 7 forbidden orders | Writes in 3 permitted orders |
| --- | ---: | ---: |
| Sender only | 7 | 3 |
| Recipient preflight | 3 | 3 |
| Active flag inside the write transaction | 3 | 3 |
| Original issuance and message inside the transaction | **0** | **3** |

The two middle checks fail on different orders. Only one failure overlaps. The [replay](research/commit_guard/results.json) also compares 18 worker terminations, including the interval between a durable write and its receipt. This opt-in receiver requires a cooperating local inbox that shares a SQLite database with the authority.

```sh
# Python 3.12, macOS or Linux, no additional packages
python3 -I -S -B research/commit_guard/run.py --order PRGC
python3 -I -S -B research/commit_guard/run.py --check
```

## Does an empty receipt mean the message will never arrive?

Query an empty inbox and then deliver a delayed message. **Three of 20 event orders** contradict a decision to close on an empty lookup. An optional [recipient protocol](research/receipt_closure/) registers the original request before delivery. It keeps six first queries pending and makes no false closure in these orders.

In a separate rerun of nine interrupted deliveries, the recipient recovered five positive receipts and established that four original requests could no longer commit. The sender still records four unknowns. This requires a trusted SQLite recipient with a permanent grant history and prior registration.

[Try the delayed write](https://bryanxu3.github.io/BryanXu3/?lang=en&query=QD#commit) · [Source](src/agentshield_lab/mainline/receipt_closure.py) · [Crash and race evidence](research/receipt_closure/results.json)

```sh
python3 -I -S -B research/receipt_closure/run.py --order QD
```

## A reply arrived. Why is the ticket still open?

A customer reports a duplicate charge. The agent may read the customer's region and service tier. The recipient stores the reply, but the acknowledgement never reaches the sender. Retrying immediately could send the same message twice.

[![The T-104 replay compares a lost acknowledgement with a successful delivery.](docs/images/t104.png)](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack)

Run the [five paths](scripts/learn_t104.py) against temporary SQLite databases. This example needs only Python 3.12 and the standard library.

```sh
PYTHONPATH=src python3 -S scripts/learn_t104.py
```

| Change to ticket T-104 | First observable difference |
| --- | --- |
| [Baseline](https://bryanxu3.github.io/AgentShield/t104.html#normal) | One delivery, a receipt and a replied ticket |
| [Ask for email](https://bryanxu3.github.io/AgentShield/t104.html#extra-field) | Authorization stops the call before a customer read |
| [Return the wrong customer](https://bryanxu3.github.io/AgentShield/t104.html#misbound) | The read occurs, but the result never enters agent context |
| [Revoke after queue pickup](https://bryanxu3.github.io/AgentShield/t104.html#revoked) | The worker rechecks authorization and sends nothing |
| [Lose the acknowledgement](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack) | Reconciliation finds the original receipt. The ticket still needs a separate update |

## Follow the checks

- **Delegation.** [Per-resource field grants](src/agentshield_lab/platform/delegation.py) keep a field allowed on one resource from carrying over to the next. [Compare policies](https://bryanxu3.github.io/AgentShield/policy-lab.html#case/37).
- **Tool results.** The [MCP gateway](src/agentshield_lab/platform/api.py) exposes `governed_read`. A [per-invocation record](src/agentshield_lab/platform/invocation.py) ties the response to its request and records consumption. [Replay a mix-up](https://bryanxu3.github.io/AgentShield/return-binding.html#swap).
- **Approvals.** A [LangGraph workflow](src/agentshield_lab/platform/workflows.py) pauses for review. The [control plane](src/agentshield_lab/platform/control.py) checks current authority and evidence before execution.

## Run the console

Use Python 3.12 and [uv](https://docs.astral.sh/uv/) on macOS or Linux.

```sh
uv sync --locked --python 3.12
uv run --locked python scripts/control_plane.py --demo
```

Open the [local console](http://127.0.0.1:8770/#platform). Switch between requester and reviewer to approve a synthetic report, execute it, then retrieve the same receipt. The local demo allows role switching without a login. Keep it on loopback and use synthetic inputs only.

```sh
make verify-studies
uv run --locked pytest -q
```

The browser replay shows saved traces. Local tests exercise the gateway and an instrumented recipient. No live refunds, external deliveries or model credentials are required. The saved Rego comparison can be [rerun with OPA](docs/reproduction.md).

[MIT license](LICENSE)
