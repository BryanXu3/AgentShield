# Did a reply arrive when the MCP client got no answer?

Three local clients received the same SDK error, `CONNECTION_CLOSED`.
One sender had only taken the job, another had already written the inbox,
and a third had completed the business request. The client needed an
independent observation in each case.

## Run the comparison

From the repository root, use the locked Python 3.12 environment on macOS
or Linux. The [snapshot](results.json) records MCP Python SDK 2.1.1 and
the negotiated protocol version. The scripts use local stdio and temporary
SQLite files. They accept only named synthetic cases.

```sh
.venv/bin/python -I -B research/ticket_delivery/mcp_handoff/run.py --case reply_mismatch
.venv/bin/python -I -B research/ticket_delivery/mcp_handoff/run.py --case after_commit
.venv/bin/python -I -B research/ticket_delivery/mcp_handoff/run.py --check
.venv/bin/python -I -B research/ticket_delivery/mcp_handoff/test_mcp_handoff.py
```

| Interruption during `submit_reply` | Queue at exit | Fresh verification | Inbox rows |
| --- | --- | --- | --- |
| `after_claim` | claimed | Expired claim, delivery unknown | 0 |
| `after_commit` | claimed | Expired claim, original receipt verified | 1 |
| `before_response` | delivered | Receipt verified again, no expiry | 1 |

The [worker](worker.py) exits abruptly after a real SQLite claim or inbox
commit, or after the SDK handler constructs its success result but before
it reaches the client. Only the first two senders use a fixture clock to
make their leases old. Recovery uses host time. The runner requires both
the SDK connection error and a marker at the selected cut. It never retries
a disconnected submission.

**A refusal can also arrive after delivery.** In `refresh_mismatch`, the
customer lookup returns a different record on refresh. The PEP rejects
the result and invalidates the previous evidence. The old candidate gets
`missing_evidence` until a successful reread. In `reply_mismatch`, the
underlying business call completes and the fixture changes the returned
ticket reference. The client sees the same `tool_return_binding_mismatch`
code. This time the inbox already contains one reply, the ticket reads
`replied`, and a second submission is refused.

In `revoked`, the trusted host revokes the source grant after a successful
submission. A retry and a live ticket read are denied while the historical
receipt still verifies. In `lost_approval`, the client received success but
the private approval file was removed. The new host returns `review` even
with a final queue row. Missing evidence alone proves neither outcome.

## Connect the existing host

The [gateway](gateway.py) has two factories. In the sending process, create
the [private store](../handoff/) and pass `store.retain` to
`TicketDelivery`. Pass that PEP to `submission_server(pep)` and run the
result over the SDK's `stdio_server()`. The host selects the principal,
grant, task and directories. The generic free-text PEP server has a
different submission contract. This adapter passes a private candidate
through the existing verified-claims checks.

| MCP tool | Client input | Information returned |
| --- | --- | --- |
| `get_ticket` | None | Open or replied |
| `query_customer` | `fields` list | Whether the projection was accepted |
| `search_policy` | None | Whether the search was accepted |
| `submit_reply` | `action` | Submission result |
| `delivery_status` | None, observer only | Startup classification, evidence type and lease transition |

The [client](run.py) uses `stdio_client` and `ClientSession`. It requests
`segment`, `region` and `service_status`, then asks for `review`. The
customer record, policy text, reply, approval and receipt stay private.
Tool schemas disallow extra properties and the handler checks the keys
again. Six separate calls adding a grant, principal, path, approval, body
or claims are rejected. A wrong host subject prevents reading. Requesting
an extra field fails the actual PEP projection check. Business denials
use fixed result codes. Unknown tools and malformed arguments use the MCP
tool error channel.

In a fresh process, the trusted host calls
`ApprovalStore.reopen(private, delivery=delivery).recover()` **once before
serving**. Pass the resulting observation to `status_server(snapshot)`,
or `None` for a refusal. Only startup can update a matching expired claim.
The observer exposes one tool. Each session tries two status reads, a
ticket read, a submission and a status request supplying the earlier
client result as approval. The last three kinds of request are refused.
`expired` describes startup. Repeated reads of this snapshot do not
revalidate storage. A [separate test](test_mcp_handoff.py) removes the
approval after startup and observes the previous success until a fresh
process reports `review`.

## Cost and scope

The 11 cases use 22 tool processes, each with one initialize and one tool
listing. Server counters confirm 118 tool calls, including three interrupted
calls and 55 observer probes. The normal path uses four business calls.
The experiment adds a duplicate submission, a reread and five observer
probes. Seven receiver calls before deduplication match seven inbox rows
across independent fixtures. Six deliveries can be confirmed after restart.
The runner compares the original receipts and SQLite rows privately. It
checks process cleanup using SDK context exit, lifecycle markers and
release of an exclusive file lock. `closed` includes the three abrupt exits.

This is a single serial operation per trusted local host. The harness
controls process launch and can inspect the private files. There is no OS
isolation between same-user processes. The observer is for a trusted
operator with access to a historical classification. It offers no live
authorization, ticket repair or resend. No external transport, network
listener, real customer or live credential is used.
