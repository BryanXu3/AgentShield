# Can a reply arrive after the caller loses access?

[Compare the two revocation paths](https://bryanxu3.github.io/AgentShield/resolution.html#ticket-pep_only) · [Inspect a stopped fixture](inspection/README.md)

Yes, in this local T-104 fixture. Both `pep_only` and `propagated` revoke the
subject grant while a checked request is in flight. Both reject a fresh ticket
read. Only `propagated` also retires the recipient permission before arrival.

| Intervention | Late request | Inbox rows | Evidence after reopening |
| --- | --- | ---: | --- |
| `pep_only` | Accepted | 1 | Original receipt |
| `propagated` | Denied | 0 | Revocation proof |
| `reissued` | Denied under the old permit | 0 | Supersession proof |
| `stop_first` | Denied after an administrator stops the issuance | 0 | Revocation proof |
| `delivery_first` | Accepted before the stop, which changes nothing | 1 | Original receipt |
| `pending` | Held | 0 | Still unknown |

Run from the repository root with Python 3.11+ and the standard library.

```sh
python3 -I -S -B research/ticket_delivery/run.py --case pep_only
python3 -I -S -B research/ticket_delivery/run.py --case propagated
python3 -I -S -B research/ticket_delivery/run.py --case lost_ack
python3 -I -S -B research/ticket_delivery/run.py --check
PYTHONPATH=src python3 -S -B -m unittest discover -s tests -p test_ticket_delivery.py
```

`--json` prints the regenerated report. `--check` reruns all cases, checks their
expected outcomes and compares the bytes of [results.json](results.json).
`--write` intentionally replaces the snapshot.

## Where authority changes hands

[TicketDelivery](../../src/agentshield_lab/mainline/ticket_delivery.py) extends
`VerifiedReplyPEP`. A trusted host supplies the principal, task, `GrantStore`
and grant ID. Expose only `call` to the requester. The [worker](worker.py) reads
the ticket, customer projection and active policy through the gateway, then
proposes claims. The gateway checks the evidence and renders the reply.
The business service checks the ticket and recipient.

The adapter stages that message and runs the genuine business and PEP
authorization callback before issuing a local permit. The recipient grant
name is a digest of the source tenant, user, agent, task, session, grant ID
and version. The recipient has a separate issuance and version counter.

`SenderResolution` enrolls the permit, releases the queue row and reruns the
callback on the claim. `GuardedReceiver` checks the permit in the inbox
transaction. On immediate success the business callback reads the verified
receipt and updates the in-memory ticket without sending another copy.

## What the counts establish

Eight of 17 cases stop before transport. Six cover a wrong task, forbidden
field, mismatched customer return, wrong recipient, unproven refund and
stale reads after grant rotation. Fresh reads after rotation work. Revocation
or rotation between binding and claiming cancels two more sends. Both
recipient permits remain active. `attempts` counts claims, `sent` counts calls
at the sender transport boundary and `effects` counts actual inbox rows.

Seven queues are unknown when their sender exits. `lost_ack` times out after
the real inbox commit. The six delayed cases time out before commit. Each
released call uses its captured message and permit once. The recipient
records any retirement proof before exit.

The parent reopens the two temporary SQLite files and reconciles twice with
transport disabled. It compares original SQL receipt or proof IDs and checks
that recipient rows and attempt counts stay unchanged. Three cases recover
receipts, three recover non-delivery proofs and one remains unknown. Two
immediate successes bring the total to five inbox rows.

`reply` is the original tool result. A generic rejection alone cannot establish
non-delivery. `ticket` records the in-memory status at exit. Recovery addresses
only the durable queue, so a recovered receipt can coexist with an open ticket.

## Opening existing files

[SenderResolution.reopen](../../src/agentshield_lab/mainline/sender_resolution.py) checks both existing schemas before reconciliation. It never creates a missing store, installs the ledger or recreates the receipt trigger. `recover_delivery` uses this path. A valid reconciliation can still persist a new proof and update an unknown queue. Use [the stopped-file inspector](inspection/README.md) for a read-only assessment.

The setup constructors initialize new stores or explicitly install the protocol. Keep setup separate from incident analysis. Ordinary reads use existing connections in read-only mode and writes require an existing file. Neither file can stand in for the other.

## Limits

The host is serial and trusted. Keep the original administrator approval
separate from later queue reads. A failure between issuance and binding can
leave an active permit needing operator review. There is no automatic retry,
stop or revocation propagation. These ordered synthetic cases use controlled
timeouts and ordinary process exit. They exercise no network, real customer
data, remote delivery, distributed transaction or crash timing model.
