# AgentShield

A local authorization gateway for AI agents and MCP tools. It binds a tool call to the user, task, resource and permitted fields, then checks the returned object and any later delivery.

[Replay a support ticket](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack) · [中文](README.zh-CN.md) · [Reproduction guide](docs/reproduction.md) · [Security model](SECURITY.md)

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
