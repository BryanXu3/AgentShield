# AgentShield

AgentShield is a local authorization gateway for AI agents and Model Context Protocol (MCP) tools. It checks which fields an agent can read for a task, validates the tool’s response and rechecks permission before sending a queued reply.

[Replay a blocked read (中文)](https://bryanxu3.github.io/AgentShield/t104.html#extra-field) · [简体中文](README.zh-CN.md) · [Reproduction guide](docs/reproduction.md) · [Security model](SECURITY.md)

## What happens if the agent asks for an email address?

A support agent investigating a duplicate charge on ticket **T-104** needs the customer’s service tier and region. The [grant](src/agentshield_lab/mainline/contracts.py) ties those permissions to a user, agent, task and session. The agent calls `query_customer` with these arguments.

```json
{"customer_ref": "C-0000001", "fields": ["segment", "region"], "purpose": "support"}
```

| Scenario | Decision code | Record read? | Context objects |
| --- | --- | :---: | :---: |
| [Original request](https://bryanxu3.github.io/AgentShield/t104.html#normal) | `projection_accepted` | Yes | 1 |
| [Add `email`](https://bryanxu3.github.io/AgentShield/t104.html#extra-field) | `field_out_of_scope` | No | 0 |
| [Wrong ID returned](https://bryanxu3.github.io/AgentShield/t104.html#misbound) | `tool_return_binding_mismatch` | Yes | 0 |

Adding `email` makes the [policy](src/agentshield_lab/mainline/contracts.py) reject the entire call (`backend_read=false`). A wrong customer ID is caught [after the read](src/agentshield_lab/mainline/pep.py) (`backend_read=true`). Both paths leave the agent’s context and the reply queue empty.

### Run the five ticket scenarios

Use Python 3.12 on macOS or Linux. The [script](scripts/learn_t104.py) calls the policy layer directly with synthetic records and temporary SQLite databases. It needs only the standard library.

```sh
git clone https://github.com/BryanXu3/AgentShield.git
cd AgentShield
PYTHONPATH=src python3.12 -BS scripts/learn_t104.py
PYTHONPATH=src python3.12 -BS scripts/learn_t104.py --scenario extra-field --json
```

The replay and terminal summary are in Chinese. Use `--json` for English field names and reason codes. The [regression tests](tests/test_learn_t104.py) compare all five runs with the [saved browser trace](web/t104-data.js).

## Test the MCP gateway

The [MCP server](src/agentshield_lab/platform/api.py) exposes `governed_read` at `/mcp/`. The [integration test](tests/test_platform_integrations.py) starts a local HTTP server and calls it with a standard MCP client. A request without credentials gets HTTP 401. With a delegated token, a read of the same two fields returns `{"segment":"plus","region":"west"}` in `object.content`.

Install [uv](https://docs.astral.sh/uv/) and run from the repository root.

```sh
uv sync --locked --python 3.12
uv run --locked pytest tests/test_platform_integrations.py
```

- **Which resource owns the field?** Set an explicit [task scope](src/agentshield_lab/platform/delegation.py) to allow titles from A and full text from B. The gateway denies full text from A. Older clients that omit `scope` get broader grants. [Compare the two policies](https://bryanxu3.github.io/AgentShield/policy-lab.html#case/37).
- **Which call produced the result?** Two reads can return identical content. A direct integrity check accepts a valid object from either read. The [ContextForge adapter](src/agentshield_lab/platform/contextforge.py) adds a [per-call identifier](src/agentshield_lab/platform/invocation.py) so the gateway can reject a swapped or repeated result. [Replay the swap](https://bryanxu3.github.io/AgentShield/return-binding.html#swap).

## What if permission changes while a reply is queued?

The last two T-104 runs follow the [outbox](src/agentshield_lab/mainline/durable_outbox.py) after a successful read.

- [Revoke after enqueue](https://bryanxu3.github.io/AgentShield/t104.html#revoked). The worker picks up the reply, rechecks the grant and cancels delivery before contacting the recipient.
- [Lose the acknowledgement](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack). The recipient stores the reply, but the sender times out. The queue blocks a second send. Reopening SQLite and finding the original receipt changes the queue from `delivery_unknown` to `delivered`. The ticket stays `open` until a separate update.

[![T-104 compares a lost acknowledgement with normal delivery. Both send once, but only the normal path updates the ticket.](docs/images/t104.png)](https://bryanxu3.github.io/AgentShield/t104.html#lost-ack)

## Try the approval console

```sh
uv run --locked python scripts/control_plane.py --demo
```

The [approval workflow](src/agentshield_lab/platform/workflows.py) uses a separate sample report. Open the [local console](http://127.0.0.1:8770/#platform), switch to the reviewer (复核人) and approve the report under 审批与处置. Switch back to the requester (申请人), execute the report (复核后执行) and retrieve the receipt (查询原回执). Both actions should return the same receipt ID.

**Keep the demo on loopback.** Anyone with access to the demo port can switch roles without signing in. Use synthetic data only. The demo makes no model calls, sends no external messages and issues no refunds.

## Optional recipient experiments

These experiments require a cooperating recipient that stores grants, inbox entries and receipts in the same SQLite database. They run separately from the console and the five ticket scenarios.

- [**Revocation and reissue**](research/commit_guard/). Checking only the active flag allowed 3 stale writes in 7 forbidden event orders. Checking the original grant and message in the write transaction blocked all 7 and preserved all 3 permitted deliveries.
- [**Missing receipts**](research/receipt_closure/). In 3 of 20 event orders, a message arrived after an empty lookup. With advance registration the recipient kept 6 queries pending and made no premature closures. In 9 separate crash scenarios, it confirmed 5 deliveries and ruled out 4. The sender still showed those 4 as unknown.

```sh
python3.12 -I -S -B research/commit_guard/run.py --order PRGC
python3.12 -I -S -B research/receipt_closure/run.py --order QD
```

Run `make verify-studies` to compare fresh results with the saved evidence, including controlled interruptions of local test workers. Run `uv run --locked pytest -ra` for the full test suite. The results cover the listed event orders and local storage model. They give no guarantee of exactly-once delivery to external services.

[MIT license](LICENSE)
