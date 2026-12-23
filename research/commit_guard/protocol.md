# Recipient commit protocol

The protected effect is one durable row in a local inbox. The recipient owns both the authoritative grant record and the inbox. A trusted host chooses the tenant and grant, validates the queue entry against an independent approval, and retains the original permit across restarts. The agent has no access to these administration methods or database files.

## What is bound?

| Record | Identity | Invariant |
| --- | --- | --- |
| Authority | Tenant and grant ID | Exactly one current issuance. Reissue requires the revoked predecessor, increments the version and generates a fresh issuance ID. |
| Message | Tenant and idempotency key | A single inbox row binds grant ID, version, issuance ID, queue item ID, ticket, recipient and exact body. |
| Receipt | Same tenant and key | The receipt references the inbox row. A checksum covers the original permit, all message values and the random acknowledgement. |

A delayed revoke addresses a particular issuance. It cannot disable a newer one. A regrant can authorize a new attempt under its own permit if no row exists. It cannot reuse an old receipt. Use a new message key for a distinct business operation. Each queue must maintain its own key namespace since DurableOutbox keys are global within that queue.

## Where is the decision final?

1. For a new delivery, take one immutable snapshot of the message fields. Execute `BEGIN IMMEDIATE` on the recipient database before reading prior effects or permission.
2. Read the inbox and receipt together. Return an existing acknowledgement only for the exact original binding. A lone row, changed value or mismatched checksum raises `ReceiptConflict`. Returning history creates no effect.
3. For an unused key, require the current active authority to match both the original issuance and the snapshot. Failure raises `CommitDenied`.
4. Insert the inbox row and receipt in the same transaction. Return the acknowledgement only after successful commit.

**A new effect linearizes at the recipient's successful COMMIT.** Revocation and reissue take the same SQLite writer slot. If revocation commits first, the old request cannot create a row. If the delivery transaction has the writer slot first and commits, revocation waits and that delivery remains valid. Starting a revocation request alone does not establish its order. Receipt lookup uses a single read snapshot.

Two same-key attempts serialize. A second exact request reads the first receipt. A changed request either lacks permission before the original insert or conflicts with the committed row afterward. If a writer dies before commit, its inbox and receipt inserts roll back together.

## Use with DurableOutbox

Run this synthetic example from the repository root with `PYTHONPATH=src python3.12 -BS`. It deliberately loses the acknowledgement, revokes permission, and recovers the original receipt through a fresh connection.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from agentshield_lab.mainline.commit_guard import CommitGuard
from agentshield_lab.mainline.durable_outbox import DurableOutbox

with TemporaryDirectory() as directory:
    root = Path(directory)
    box = DurableOutbox(root / "queue.sqlite")
    admin = CommitGuard(root / "receiver.sqlite")
    approved = ("T-104:review:v1", "T-104", "internal-case", "Queue a review.")
    key, ticket, recipient, body = approved
    item = box.enqueue(idempotency_key=key, ticket_id=ticket, recipient=recipient, body=body)
    if (item.idempotency_key, item.ticket_id, item.recipient, item.body) != approved:
        raise ValueError("Queue entry differs from approval")

    original = admin.issue("alpha", "support", item)
    receiver = admin.receiver(original)

    def lose_ack(claimed):
        receiver.deliver(claimed)
        raise TimeoutError("The recipient committed before the acknowledgement was lost")

    uncertain = box.dispatch(authorize=receiver.authorize, deliver=lose_ack)
    assert uncertain.state == "delivery_unknown"
    if not admin.revoke(original):
        raise RuntimeError("The grant was already inactive")

    reopened = CommitGuard(root / "receiver.sqlite").receiver(original)
    recovered = DurableOutbox(root / "queue.sqlite").reconcile(key, lookup_receipt=reopened.lookup)
    assert recovered.state == "delivered"
    assert admin.effect_count("alpha", key) == 1
    print("Recovered the original receipt with one committed inbox row.")
```

The example supplies only the synthetic receiver preflight. An application should retain its usual sender checks for task, identity, evidence, lease and business state. A trusted host must store the original permit and its queue association durably before dispatch. DurableOutbox itself does not persist this extra permit. The crash fixture stores it in a separate trusted `original_permit` table in the queue file before starting a worker. Both the worker and the recovery routine reload by the original key and queue item ID. Neither asks for the latest issuance.

When receipt lookup finds nothing, a general outbox must allow for delayed requests. In this experiment the supervisor may explicitly call `receiver.deliver(unknown_item)` with the **original** permit, key and values, then reconcile by lookup. This requires an intact cooperating recipient and continued permission for the operation. Never refresh to the latest permit as a side effect of retry. On conflict, lost binding, storage error or missing evidence, leave the queue unresolved for review.

## Limits

- An external policy change matters here once it commits to this authority. A delayed replica of a different authority cannot provide the same ordering. This grant model has no automatic time expiry or usage budget.
- The recipient already sees the request before deciding whether to store it. This protocol cannot prevent disclosure in transit, logging, or an earlier model response.
- The queue, ticket status and inbox are separate. Reconciliation establishes an acknowledgement. It cannot close a ticket, retract a prior message or make an external email, payment or HTTP call atomic.
- The checksum catches accidental mismatches. A privileged database writer can replace records or roll back the entire database. File protection, backup continuity, authenticated callers and permit retention are trusted assumptions.
- This study measures a finite schedule and specified crashes. It provides no throughput bound or guarantee of progress under permanent failures.
