# Evidence for one retired delivery

[ReceiptClosure](../../src/agentshield_lab/mainline/receipt_closure.py) is an optional extension to [CommitGuard](../../src/agentshield_lab/mainline/commit_guard.py). It answers a question about one exact authorized operation. The same tenant and message key can later refer to a separately authorized request if the first one never committed.

## Contract

| Result | Meaning | Evidence returned |
| --- | --- | --- |
| `delivered` | The original operation committed. | Its existing positive receipt |
| `pending` | No matching receipt exists and the original issuance is active. A delayed write remains possible. | None |
| `closed` | The registered original never committed and its issuance can never authorize another write. | A locally verifiable `NonDeliveryProof` |

A missing registration, mismatched claim, incomplete receipt pair, inconsistent witness or regressing authority requires review. Storage failures propagate. A failed lookup or verification supplies no terminal answer. A non-delivery proof must never be passed to `DurableOutbox.reconcile` as a successful receipt.

## Preconditions

1. The trusted host checks its intended action and chooses the tenant, grant and recipient. It retains the exact original permit and message identity across restarts. The host enrolls before releasing the worker.
2. The same trusted SQLite file holds authoritative grants, inbox entries, positive receipts and closure evidence. Every write uses CommitGuard. A revoked issuance stays revoked, and each successor has a strictly higher version and fresh issuance ID.
3. Enrollment and acceptance history are retained. There is no unobserved database replacement, rollback, bypass writer or privileged tampering. The file and the administrative API are private to the trusted service.

The operation digest covers the tenant, grant ID, version, issuance ID, idempotency key, queue item ID, ticket ID, recipient and exact body. A checksum detects accidentally mismatched evidence. Verification requires the trusted recipient database. The proof carries no portable signature.

## Transaction order

**Enrollment.** Under `BEGIN IMMEDIATE`, verify that the exact operation is currently authorized and has no existing positive receipt. Commit its digest in `closure_enrollment`. A valid older receipt can be read directly. A retired but unregistered request cannot acquire a negative proof retroactively.

**Delivery.** CommitGuard writes the inbox and receipt. The extension installs an `AFTER INSERT` trigger on the receipt table. For an enrolled operation the trigger records the receipt ID in `closure_acceptance` in that same transaction. If the witness write fails, delivery rolls back. A surviving witness can expose the later loss of both original rows. It cannot substitute for a missing receipt.

**Resolution.** Acquire the same writer slot and inspect the inbox, receipt, enrollment, witness and prior proof. An exact positive receipt takes precedence over any later grant change. Conflicting evidence causes an error. If the original operation has no positive record and its permission is active, return `pending` without writing a proof.

For a registered absent operation, require either the same issuance marked inactive or a later version with a different issuance ID. Insert one proof with the observed authority state and return it only after commit. Concurrent resolvers read back the same ID. The negative outcome becomes durable at this commit. Retirement itself took effect at the earlier authority commit.

**Verification.** Reopen the recipient using a read-only SQLite connection and one read snapshot. Check the original binding, receipt history, stored proof ID, checksum and monotonic authority state. A valid receipt belonging to another issuance stays with that issuance. Verification cannot issue a new proof.

## Why the negative claim holds

If the original delivery had committed, the atomic acceptance witness and original receipt would agree on that operation. A valid positive record returns `delivered`. Missing or contradictory positive evidence blocks closure. Otherwise an exact enrollment plus the retained absence of a committed write establishes the past condition under the stated assumptions.

A delivery already holding the writer slot must finish or roll back before the resolver obtains it. A later delivery must acquire that slot and match its original issuance to the current active authority. Once that issuance is retired, no allowed future transition can restore it. A regrant may succeed under its own permit. The proof applies only to the predecessor.

## Runnable example

Run this shell block from the repository root. The synthetic transport times out before the recipient gets the message. The sender cannot tell whether a delayed request is still in flight.

```sh
PYTHONPATH=src python3.12 -BS - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory

from agentshield_lab.mainline.commit_guard import CommitGuard
from agentshield_lab.mainline.durable_outbox import DurableOutbox
from agentshield_lab.mainline.receipt_closure import ReceiptClosure


def missing_ack(_):
    raise TimeoutError("No acknowledgement")


with TemporaryDirectory() as directory:
    root = Path(directory)
    queue = DurableOutbox(root / "sender.sqlite")
    admin = CommitGuard(root / "receiver.sqlite")
    ledger = ReceiptClosure(admin.path)
    item = queue.enqueue(
        idempotency_key="T-104:review:v1",
        ticket_id="T-104",
        recipient="internal-case",
        body="Queue a review.",
    )
    original = admin.issue("alpha", "support", item)
    ledger.enroll(original, item)
    receiver = admin.receiver(original)
    uncertain = queue.dispatch(authorize=receiver.authorize, deliver=missing_ack)
    print("Before revocation", ledger.resolve(original, uncertain).status)

    if not admin.revoke(original):
        raise RuntimeError("Expected the original active grant")
    result = ledger.resolve(original, uncertain)
    reopened = ReceiptClosure(admin.path)
    print("After revocation", result.status, result.proof.reason)
    print("Verified on restart", reopened.verify(original, uncertain, result.proof))
    print("Sender queue", queue.get(item.idempotency_key).state)
PY
```

The four observations are `pending`, `closed revoked`, `True` and `delivery_unknown`. The example uses a synthetic approval and keeps the permit in memory for brevity. The crash study stores the original association on disk. Applications retain their normal sender checks and decide separately how to present recipient evidence alongside the queue.

## Operational limits

The ledger adds a write to each enrolled receipt transaction and serializes resolution with writers. Those costs are unmeasured. A permanently active grant with no receipt can remain pending indefinitely. An external revocation matters here only after it commits in the shared authority. The protocol cannot detect rollback of the entire trusted file or a separate side effect outside this transaction.
