# AgentShield

AgentShield is a local authorization gateway for AI agents and Model Context Protocol (MCP) tools. It limits which fields an agent can read for a task, checks the record a tool returns and rechecks permission before sending a queued reply.

[Trace the late withdrawal](https://bryanxu3.github.io/AgentShield/joint.html#host_late) · [Inspect a missed handoff](https://bryanxu3.github.io/AgentShield/continuity.html#silent) · [Follow a reassigned Odoo task](https://bryanxu3.github.io/AgentShield/project.html#reassigned) · [Check the intended inbox](https://bryanxu3.github.io/AgentShield/witness.html#relabel) · [Audit receipt scope](https://bryanxu3.github.io/AgentShield/renewal.html#audit/tenant) · [Inspect a mismatched receipt](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB) · [Follow a late reply](https://bryanxu3.github.io/AgentShield/delivery.html#PRDFA/D) · [Replay an order lookup (Chinese UI)](https://bryanxu3.github.io/AgentShield/orders.html#wide_rows) · [Try a blocked read](https://bryanxu3.github.io/AgentShield/t104.html#extra-field) · [简体中文](README.zh-CN.md) · [Reproduction guide](docs/reproduction.md) · [Security model](SECURITY.md)

## Can the board prevent a post after approval is withdrawn?

[Replay the remaining late post](https://bryanxu3.github.io/AgentShield/joint.html#host_late). The worker still owns the inspection. The assistant has approval. The host withdraws permission before the board commits. Locking the task alone leaves one unauthorized summary. So does [querying a second database](https://bryanxu3.github.io/AgentShield/joint.html#host_late/query/3) immediately before the withdrawal.

[![The grant changed from active v1 to withdrawn v2. The joint publication path leaves the board empty.](docs/images/joint.png)](https://bryanxu3.github.io/AgentShield/joint.html#host_late)

We [reran the same 18 synthetic Odoo requests](research/project_gate/joint/README.md) with a host that issues and withdraws posting permission in the Project database. The writer locks that original grant and the task watch through commit. **Only the late post changed.** All ten ineligible requests stopped. Five of eight valid summaries were saved correctly. Three still needed review. If the issuer stays in another database, requiring a common commit costs all five automatic completions.

[Follow the three-way wait](https://bryanxu3.github.io/AgentShield/joint.html#transfer_first) or compare [a withdrawal that commits before the board](https://bryanxu3.github.io/AgentShield/joint.html#split_open). Fourteen separate transaction probes cover ordering and recovery. Seven [read-on-demand controls](https://bryanxu3.github.io/AgentShield/joint.html#after_decision) store only a reference. A withdrawal after the final read decision can still precede the return of the fields. Neither group counts as automatic delivery.

```sh
python3.12 -ISB research/project_gate/joint/run.py --check
python3.12 -ISB research/project_gate/joint/run.py --case host_late
python3.12 -ISB research/project_gate/joint/run.py --probe transfer_first
```

## Can the assistant post after a handoff nobody reported?

[Replay a shift change](https://bryanxu3.github.io/AgentShield/continuity.html#silent). An inspector asks an assistant to post a task’s state and deadline while the inspector remains assigned. A colleague takes over and then hands the task back. Both visible snapshots show the inspector. The connector also reports a complete history of just one event. Should the old request survive?

In [18 local Odoo 18 Project requests](research/project_gate/continuity/README.md), we compared three ways to use the **same gateway decision**. The third adds a small watch table and triggers in PostgreSQL. They record the first interruption even when the connector misses it. The [board adapter](src/agentshield_lab/mainline/project_publication.py) locks the watch, checks the exact approved values and writes in that same database. A separate connection reads back the rows.

| Board policy | Current | Stale | Outside delegation | Stopped | Review |
| --- | ---: | ---: | ---: | ---: | ---: |
| Use the last gateway check | 6 | 1 | 9 | 1 | 1 |
| Also check a simulated event stream | 5 | 1 | 3 | 6 | 3 |
| Check the watch and write in PostgreSQL | 5 | 0 | 1 | 9 | 3 |

**Eight requests were eligible.** The PostgreSQL board completed five and held three for review, including a [deadline changed after approval](https://bryanxu3.github.io/AgentShield/continuity.html#late_deadline). Of ten ineligible requests, one still slipped through when the [host revoked its grant after the last check](https://bryanxu3.github.io/AgentShield/continuity.html#host_late). That grant lives outside PostgreSQL. Two additional lock-order trials show why a later transfer cannot recall an earlier committed row.

Open `web/continuity.html` offline or check the saved evidence with Python 3.12. The [native run](research/project_gate/continuity/README.md#run-with-odoo) uses a disposable database, ordinary Odoo accounts and a custom local board. No external messages are sent.

```sh
python3.12 -ISB research/project_gate/continuity/run.py --check
python3.12 -ISB research/project_gate/continuity/run.py --case silent
python3.12 -ISB research/project_gate/continuity/run.py --locks
```

## Which committed first, withdrawal or the summary?

[Compare three commit orders](https://bryanxu3.github.io/AgentShield/grant.html#board_first) or open `web/grant.html` locally. Each ends with a withdrawn grant and one stored summary. An independent read between commits shows the difference. With a separate final query or a locked copy, withdrawal committed first. When the board locked the authoritative grant, its write committed first and the later withdrawal could not recall it.

In [10 separate PostgreSQL schedules per policy](research/project_gate/grant/README.md), the last query allowed one unauthorized write and the asynchronous copy allowed two. Locking the authority through commit delivered all three eligible summaries, stopped six and held one missing registration. [Reapproving the same worker](https://bryanxu3.github.io/AgentShield/grant.html#regrant) did not revive the old job. Seven concurrency probes are counted separately. The task stayed fixed. This requires the host to make withdrawal effective on the same database row that the board locks. The two controls model a remote check and delayed propagation locally.

```sh
python3.12 -ISB research/project_gate/grant/run.py --check
python3.12 -ISB research/project_gate/grant/run.py --probe board_first
```

## A colleague took over. Can the assistant still post the shift summary?

[Reassign a quality inspection](https://bryanxu3.github.io/AgentShield/project.html#reassigned). The original worker can still open the shared Odoo task. The assistant was asked to post its state and deadline to that worker’s board only while they remained assigned. [Adding a second assignee](https://bryanxu3.github.io/AgentShield/project.html#paired) keeps the request valid.

| Check before posting | Correct | Stale | Outside delegation | Stopped | Review |
| --- | ---: | ---: | ---: | ---: | ---: |
| Use the queued result | 4 | 2 | 10 | 0 | 0 |
| Refresh if the account can read the task | 5 | 0 | 9 | 1 | 1 |
| [Recheck the original job](src/agentshield_lab/mainline/project_gate.py) | 4 | 0 | 2 | 8 | 2 |

In [16 synthetic schedules on local Odoo 18 Project](research/project_gate/README.md), six jobs were eligible. Rechecking the job refreshed two stale answers but [withheld two valid jobs](https://bryanxu3.github.io/AgentShield/project.html#missing) for missing evidence. Two unauthorized writes still reached the simulated board. One [assignment interruption went unrecorded](https://bryanxu3.github.io/AgentShield/project.html#untracked). Another [transfer came after the final read](https://bryanxu3.github.io/AgentShield/project.html#late).

[Eight separate SQLite replays](https://bryanxu3.github.io/AgentShield/project.html#board/returned) add a simulated assignment history at the receiver. It can catch both failures when the changes arrive before the write. [A producer that silently omits changes](https://bryanxu3.github.io/AgentShield/project.html#board/silent) still fools it. Only the local board shares a transaction with the event log.

Open `web/project.html` directly or rerun the checks offline without signing in.

```sh
python3.12 -ISB research/project_gate/run.py --check
python3.12 -ISB research/project_gate/run.py --case untracked
python3.12 -ISB research/project_gate/run.py --board silent
```

## Can a receipt prove that a reply reached North?

[A connector relabels South’s receipt as North’s](https://bryanxu3.github.io/AgentShield/witness.html#relabel). Asking it again confirms the wrong delivery. The [host-side review](src/agentshield_lab/mainline/receipt_witness.py) checks the receipt it already has, then uses the original approval to select a read-only inbox. North has **no matching row** at the time of inspection. That leaves delivery unresolved and gives the agent no authority to resend.

| Replay | Receipt content | Observation at the registered inbox |
| --- | --- | --- |
| [The reply committed but its receipt was lost](https://bryanxu3.github.io/AgentShield/witness.html#lost) | Missing | B committed. Keep the existing delivery. |
| [North assigned 1 to A and 2 to B](https://bryanxu3.github.io/AgentShield/witness.html#renumber) | Wrong local number | B committed under its own number. |
| [Both tenants assigned 1 to B](https://bryanxu3.github.io/AgentShield/witness.html#twins) | Consistent | B committed in North. The receipt’s origin remains unproven. |
| [The host registered a mislabelled copy](https://bryanxu3.github.io/AgentShield/witness.html#shadow) | Consistent | **False confirmation.** North is empty. |

Across [16 synthetic SQLite cases](research/order_delivery/witness/README.md), the new review made 13 read-only open attempts and no calls back to the reporting connector. Prior revocation and two known cases of shared custody stopped before opening a database. The original guarded audit made 15 connector calls. These counts cover reconciliation only. The offline replay at `web/witness.html` shows the experimenter’s inventory separately from the two statuses returned to the host.

```sh
python3.12 -ISB research/order_delivery/witness/run.py --check
python3.12 -ISB research/order_delivery/witness/run.py --case relabel
```

## Both IDs match. Did the right inbox receive the reply?

[The North help desk gets a receipt from South](https://bryanxu3.github.io/AgentShield/renewal.html#audit/tenant). Both tenants can use operation B and local receipt 1. Matching those two IDs alone confirms delivery even though an independent reader finds **zero entries** in North. The same error occurs [across two systems in North](https://bryanxu3.github.io/AgentShield/renewal.html#audit/connector).

The [read-only audit function](src/agentshield_lab/mainline/receipt_audit.py) compares the actual record with the host's original approval. It also checks the reviewer's separate permission before and after lookup. [Revoke it first](https://bryanxu3.github.io/AgentShield/renewal.html#audit/revoked) and the connector gets zero calls. [Rotate it during lookup](https://bryanxu3.github.io/AgentShield/renewal.html#audit/rotated) and the result is withheld after one call.

The [ten local cases](research/order_delivery/renewal/README.md#cross-system-receipt-audit) include a failure. When [the connector labels South's entry as North's](https://bryanxu3.github.io/AgentShield/renewal.html#audit/relabel), all three methods accept it. This check depends on trustworthy origin metadata. It never resends a reply or updates a ticket.

```sh
python3.12 -ISB research/order_delivery/renewal/audit.py --check
```

## Can two identical replies share a receipt?

A support agent gets “shipped” twice for the same order. Request A was approved before a stop. B has a new approval. [Let the old message arrive first](https://bryanxu3.github.io/AgentShield/renewal.html#pending/NAB). A receiver checking only whether it is open writes A and can then give A's receipt to B.

[Start with A already delivered](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB). Checking the grant generation prevents late first writes of A. Deduplicating by body still leaves B missing in six of twelve schedules. [Keep receipts separate by operation](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB/epoch_operation/B) and both requests retain their own evidence. These [48 local SQLite trials](research/order_delivery/renewal/README.md) assume each approval requires its own inbox entry.

```sh
python3.12 -ISB research/order_delivery/renewal/run.py --check
```

## Can a queued answer arrive after revocation?

The worker checks an order, releases the reply and then loses its PostgreSQL role. The login now gets `42501`. [The independent recipient still writes the reply](https://bryanxu3.github.io/AgentShield/delivery.html#PRDFA/D). [Move its stop signal one step earlier](https://bryanxu3.github.io/AgentShield/delivery.html#PRFDA/D) and the result changes.

| Policy · ten orderings each | First inbox writes after the request | After the database revokes the role |
| --- | ---: | ---: |
| Sender recheck | 3 | 3 |
| Apply notifications as they arrive | 1 | 1 |
| Accept only increasing versions | 1 | 1 |
| Stop the recipient before revoking | 1 | 0 |

The last policy delays the role change. The login still worked at the moment of all ten requests. The columns overlap. The [92 local trials](research/order_delivery/README.md) measure durable SQLite inbox writes, including controls for restarts and [an older grant arriving late](https://bryanxu3.github.io/AgentShield/delivery.html#old_grant/D/ack). The trusted receiving process can see the packet before committing.

```sh
python3.12 -ISB research/order_delivery/oracle.py
```

## The order status is correct. What else can the login read?

A support agent asks for one order status in East China. Change the database grants and watch what stays the same in the reply.

| Compare two configurations | Task query | Independent check under the same login |
| --- | --- | --- |
| [Broad vs. required regions](https://bryanxu3.github.io/AgentShield/orders.html#wide_rows/vs/matched) | Both return the correct status | The login can read 24 cells in one case and only the approved six in the other. |
| [Partial vs. complete revocation](https://bryanxu3.github.io/AgentShield/orders.html#residual/vs/revoked) | Both return `42501` (insufficient privilege) | Group membership still exposes six cells in the first case. All 28 are unreadable in the second. |

[AccessRisk](https://github.com/BryanXu3/AccessRisk) checked four regions and seven fields in a separate session. The agent returned the right status in seven of [ten synthetic PostgreSQL configurations](examples/record_read/postgres/README.md). **Five of those seven failed the audit.** Three granted excess access, one lacked the service column and one showed the wrong phone suffix.

[Revoke database access and try the cached copy](https://bryanxu3.github.io/AgentShield/orders.html#control/cache_after_db_revoke). The application grant still allows the reply without a query. Revoking that grant blocks the next call.

[Compare three cache strategies](examples/record_read/postgres/freshness/README.md). An existing repeatable-read transaction missed an update. A new transaction saw it. Both rechecks withheld two valid replies when the reader timed out or went offline. Permission can still change between the check and delivery.

The demo replays saved observations. Check both studies offline with Python 3.12 from the repository root.

```sh
python3.12 -ISB examples/record_read/postgres/verify.py
python3.12 -ISB examples/record_read/postgres/freshness/verify.py
```

## What if access changes after the last check?

[Revoke and grant the same role again](https://bryanxu3.github.io/AgentShield/orders.html#handoff/regrant). The order status and permission look unchanged at queue time. Comparing the original grant generation also catches the interruption.

In [ten PostgreSQL schedules](examples/record_read/postgres/handoff/README.md), a fresh query still let a stale reply and a reply with revoked access enter the queue in two separate races. Checking both versions under the queue transaction's row lock withheld both. [A grant change outside the protocol](https://bryanxu3.github.io/AgentShield/orders.html#handoff/untracked) fooled all four methods. The experiment ends at queue insertion, before external delivery.

```sh
python3.12 -ISB examples/record_read/postgres/handoff/verify.py
```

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

[Compare two blocked requests](https://bryanxu3.github.io/AgentShield/t104.html#misbound/vs/extra-field). Neither contributes a record to context. Only the mismatched customer case reads the backend. Use `--scenario misbound --against extra-field --json` to reproduce this pair in separate fixtures. All 20 ordered pairs expose the first differing checkpoint and 11 outcomes.

### Use a different business record

[Wire a read-only expense lookup](examples/record_read/README.md). The host chooses the tenant, dataset and record. The agent supplies only the requested fields. Two tenants have an R17 for exactly ¥4,200. A cache hit from the other tenant is withheld even when both visible fields match. A callback that replaces the real origin with the requested one defeats this check. The example keeps that failure as a control.

```sh
python3.12 -ISB examples/record_read/quickstart.py
python3.12 -ISB examples/record_read/run.py --check
```

[Follow the two reads from North to South](https://bryanxu3.github.io/AgentShield/read.html#relabel-cross). What does it cost to keep the records in the host and let the application choose only from [this call’s candidates](examples/record_read/selection/README.md)?

[Replay 36 calls with RowProbeKit](examples/record_read/acceptance/README.md). Of 28 legitimate reads, relabeling released six wrong records. Rejecting cache mismatches blocked those six valid requests. [Partitioning by tenant](https://bryanxu3.github.io/AgentShield/read.html#partition-cross) served all 28 from the correct source. All three variants refused the other eight requests before lookup.

### Can a revoked read still reach the inbox?

[Place the revocation before the insert](https://bryanxu3.github.io/AgentShield/read.html#delivery/revoke_first). Releasing the lock after the final check lets one receipt land after revocation. The [local inbox](examples/record_read/delivery/README.md) reads the grant and current expense again inside the write transaction. Revocation first leaves zero rows. Delivery first leaves one.

[Lost confirmation](https://bryanxu3.github.io/AgentShield/read.html#delivery/lost_confirmation) and [rollback](https://bryanxu3.github.io/AgentShield/read.html#delivery/rolled_back) both return `unconfirmed`. The first attempt leaves one row or zero. Retrying the same operation leaves one in either case. This ordering requires a shared SQLite database.

## Test the MCP gateway

The [MCP server](src/agentshield_lab/platform/api.py) exposes `governed_read` at `/mcp/`. The [integration test](tests/test_platform_integrations.py) starts a local HTTP server and calls it with a standard MCP client. A request without credentials gets HTTP 401. With a delegated token, a read of the same two fields returns `{"segment":"plus","region":"west"}` in `object.content`.

Install [uv](https://docs.astral.sh/uv/) and run from the repository root.

```sh
uv sync --locked --python 3.12
uv run --locked pytest tests/test_platform_integrations.py
```

- **Which resource owns the field?** Set an explicit [task scope](src/agentshield_lab/platform/delegation.py) to allow titles from A and full text from B. The gateway denies full text from A. Older clients that omit `scope` get broader grants. [Compare the two policies](https://bryanxu3.github.io/AgentShield/policy-lab.html#case/37).
- **Which call produced the result?** Two reads can return identical content. A direct integrity check accepts a valid object from either read. The [ContextForge adapter](src/agentshield_lab/platform/contextforge.py) adds a [per-call identifier](src/agentshield_lab/platform/invocation.py) so the gateway can reject a swapped or repeated result. [Replay the swap](https://bryanxu3.github.io/AgentShield/return-binding.html#swap).

[Disconnect an MCP client](https://bryanxu3.github.io/AgentShield/resolution.html#mcp-after_commit) at three points in a reply. The client gets the same connection error. In two cases the recipient already has the message. Even [a refused result](https://bryanxu3.github.io/AgentShield/resolution.html#mcp-reply_mismatch) can follow a committed send. The [stdio replay](research/ticket_delivery/mcp_handoff/README.md) checks both processes using the locked SDK and a local SQLite recipient.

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

## Can a reply still arrive after the agent loses access?

[Compare two runs of T-104](https://bryanxu3.github.io/AgentShield/resolution.html#ticket-pep_only). A support agent has checked a reply and handed it to the transport. Now revoke the agent’s grant. A fresh ticket read fails in both runs.

| Before the delayed request arrives | Inbox writes | Evidence available after restart |
| --- | ---: | --- |
| Revoke at the gateway alone | 1 | Original receipt |
| Also retire the recipient permit | 0 | Proof that the original permit was revoked |
| Replace that permit with a new issuance | 0 | Proof that the old issuance was superseded |

The [ticket adapter](research/ticket_delivery/README.md) runs the actual field checks, evidence validation, queue and recipient on synthetic data. In 17 local cases, 8 stopped before transport, 2 succeeded immediately and 7 timed out. On reopening the files without resending, the sender confirmed 3 deliveries and ruled out 3. One authorized request could still arrive. Even a recovered receipt can leave the ticket open.

```sh
python3.12 -ISB research/ticket_delivery/run.py --case pep_only
python3.12 -ISB research/ticket_delivery/run.py --case propagated
python3.12 -ISB research/ticket_delivery/inspection/run.py --case after_commit
```

The first two commands use controlled timeouts. The third [interrupts a local worker](research/ticket_delivery/inspection/README.md) after the inbox commit. Inspect the stopped pair of databases to see how a receipt can coexist with a queue still marked `claimed`.

## The worker disappears. Can another process take over?

[Move the clock by one second](https://bryanxu3.github.io/AgentShield/resolution.html#lease-commit_at). Before the lease expires, the queue preserves the worker’s claim even if the recipient has already committed. At expiry, [targeted recovery](research/ticket_delivery/recovery/README.md) checks the retained approval and updates only the matching attempt.

| Worker stopped | One second before expiry | At expiry | Original inbox rows |
| --- | --- | --- | ---: |
| After claiming | Claimed | Unknown | 0 |
| After the inbox commit | Claimed | Delivered | 1 |

In [the late receipt case](https://bryanxu3.github.io/AgentShield/resolution.html#lease-late_ack) the returning worker cannot mark the ticket as replied. The recipient saw one delivery. Updating the ticket still needs separate authorization. These cases use a controlled clock, a trusted host and local SQLite files.

[Restart the entire application](https://bryanxu3.github.io/AgentShield/resolution.html#handoff-after_commit). Two fresh processes independently check the saved approval and delivery records. A matching receipt lets the first recover a lost acknowledgement. [Substitute a second issuance](https://bryanxu3.github.io/AgentShield/resolution.html#handoff-mismatch) with the same text and request key and the queue stays unchanged. In [15 controlled cases](research/ticket_delivery/handoff/README.md), eight need human review.

## Optional recipient experiments

These studies use a cooperating local SQLite recipient outside the demo console. They address different decisions.

- **Which authority counts?** [Commit-time validation](research/commit_guard/README.md) binds a grant issuance to an exact message. Checking only an active flag admitted 3 stale writes in 7 forbidden event orders. The bound check blocked all 7 and retained all 3 permitted deliveries.
- **Is an empty lookup final?** In [3 of 20 orders](research/receipt_closure/README.md) the message arrived later. Advance enrollment lets the recipient distinguish a pending request from one that can no longer commit.
- **What survives a crash?** [Replay nine process interruptions](https://bryanxu3.github.io/AgentShield/resolution.html#before_commit-regrant). With no new send, [receipt and retirement checks](research/sender_resolution/README.md) resolve 7 cases, versus 3 for receipt lookup alone. The two pending cases stay open.
- **Can an operator stop just the pending operation?** [Swap the commit order](https://bryanxu3.github.io/AgentShield/resolution.html#stop-DS). An explicit [conditional stop](research/conditional_stop/README.md) retires a pending permit. A completed delivery returns the original receipt and leaves the grant unchanged.

Run `make verify-studies` to compare fresh results with saved evidence, including controlled interruptions of local test workers. Run `uv run --locked pytest -ra` for the test suite. These results depend on the trusted host and local storage model. External services would need their own authorization, revocation and receipt contracts.

[MIT license](LICENSE)
