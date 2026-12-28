# Can the sender settle a lost acknowledgement without sending again?

[Step through a lost acknowledgement](https://bryanxu3.github.io/AgentShield/resolution.html#before_commit-regrant) · [Follow one ticket](../ticket_delivery/README.md)

A worker disappears during a reply to T-104. The supervisor knows only the queue key. [SenderResolution](../../src/agentshield_lab/mainline/sender_resolution.py) reloads the original approval and asks the cooperating SQLite recipient for evidence. A valid receipt confirms delivery. A verified retirement proof closes the **original attempt** as `not_delivered`. An active grant with no receipt leaves the queue at `delivery_unknown`.

## Reproduce the comparison

Run from the repository root with Python 3.12 on Linux or macOS. The study uses temporary files, synthetic data and the standard library.

```sh
python3.12 -I -S -B research/sender_resolution/run.py --case before_commit regrant
python3.12 -I -S -B research/sender_resolution/run.py --check
```

[The driver](study.py) kills the sending process after inbox insertion, after receipt insertion but before commit, or after commit but before acknowledgement. For each stop it keeps the original grant, revokes it, or revokes and reissues it for identical text. It runs the earlier policy and the new sender on separate fresh files for each pair.

| Sender policy across nine cases | Delivered | Not delivered | Unknown | Explicit retries | Inbox writes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stop after receipt lookup | 3 | 0 | 6 | 0 | 3 |
| [Earlier experiment](../commit_guard/recovery.py) with one retry after an empty lookup | 5 | 0 | 4 | 6 | 5 |
| Resolve from enrolled evidence | 3 | 4 | 2 | 0 | 3 |

The first row is an intermediate observation of the second. The earlier supervisor explicitly called the recipient again with the original permit on six misses. Two still-authorized retries added one inbox row each. The other four were refused. Ordinary `DurableOutbox` recovery never initiates that retry.

The new sender verifies the three original receipts and records two revocations and two supersessions. **Two replies remain unresolved and absent.** The authority still permits a delayed original request in both cases. A policy that only observes evidence cannot guarantee progress here.

## Try the API

This example simulates a timeout before the inbox write. The host checks the intended message independently and retains its own business checks in `authorize`.

```sh
PYTHONPATH=src python3.12 -BS - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agentshield_lab.mainline.commit_guard import CommitGuard, GuardedReceiver
from agentshield_lab.mainline.durable_outbox import DurableOutbox
from agentshield_lab.mainline.receipt_closure import ReceiptClosure
from agentshield_lab.mainline.sender_resolution import SenderResolution

approved = dict(idempotency_key="review:1", ticket_id="T-104",
                recipient="internal-case", body="Queue a review.")

def authorize(item):
    return all(getattr(item, name) == value for name, value in approved.items())

with TemporaryDirectory() as directory:
    root = Path(directory)
    admin = CommitGuard(root / "recipient.sqlite")
    queue = DurableOutbox(root / "queue.sqlite")
    sender = SenderResolution(queue, ReceiptClosure(admin.path))
    item = sender.stage(**approved)
    key = item.idempotency_key
    if not authorize(item):
        raise ValueError("Approval mismatch")
    original = admin.issue("alpha", "support", item)
    sender.bind(key, original)
    with patch.object(GuardedReceiver, "deliver", side_effect=TimeoutError):
        sender.dispatch(key, authorize=authorize)

    resumed = SenderResolution.reopen(queue.path, admin.path)
    print(resumed.reconcile(key).state)  # delivery_unknown
    if not admin.revoke(original):
        raise RuntimeError("Expected the original active grant")
    final = resumed.reconcile(key)
    print(final.state, final.receipt, resumed.proof(key).reason)  # not_delivered None revoked
PY
```

## What survives a restart?

1. **Before sending.** `stage` allocates an item ID in `awaiting_permit`. Under the queue writer lock, `bind` enrolls the approved operation with [ReceiptClosure](../receipt_closure/protocol.md), then saves the original permit and releases the row as `guarded_queued` in one queue transaction. A failed release leaves the item staged. Enrollment can be repeated with the same active permit. Ordinary workers cannot claim either state. Existing unknown rows cannot enroll retroactively.
2. **At dispatch.** The binding covers the recipient file path, tenant, grant ID, version, issuance ID, key, item ID, ticket, destination and exact body. The worker reloads it, checks the host decision, verifies enrollment and sends through [CommitGuard](../commit_guard/protocol.md). A failed preflight cancels the unsent claim. After a worker dies, use `queue.recover_expired()` once its lease expires.
3. **At reconciliation.** The sender takes the queue writer lock first, then obtains the recipient decision. It rechecks terminal evidence against a fresh read-only recipient snapshot. The queue transaction stores the outcome and its receipt or separate proof together. A repeat call verifies the saved evidence. A missing or conflicting record raises an error for review. A generic receipt callback cannot settle a protected row.

## Inspect the evidence

[results.json](results.json) records four more process kills around the queue commit. Before commit neither local outcome nor witness survives. After commit both survive. All four recover the same recipient evidence. Four callers race on each of four outcomes. They agree and make one terminal update, or zero while pending. In the supersession race the new grant actually commits the same text under the same key. The old operation still has zero inbox writes.

Six invalid inputs or recovery paths leave the sender unknown, including a damaged receipt with **one real inbox write**. [Tests](../../tests/test_sender_resolution.py) also exercise a delayed worker, failed local commits, missing evidence and a substituted recipient file.

```sh
python3.12 -I -S -B research/sender_resolution/run.py --recount
PYTHONPATH=src python3.12 -BS -m unittest discover -s tests -p 'test_sender_resolution.py'
```

`--check` compares fresh observations with [the finite model](oracle.py), both earlier baselines and the saved bytes. `--recount` checks the stored data. Only `--write` replaces this snapshot.

The adapter adds one nullable column and a binding table to the opted-in queue. Keep both database files private, intact and at stable paths. The recipient must enforce monotonic grants and retain its enrollment, inbox and proof history. Checksums cannot detect an administrator replacing that history. The two files commit separately. The study covers local process death on a functioning filesystem. It provides no external delivery guarantee and makes no ticket changes.

## Related work

The [AWS Builders’ Library discussion of idempotent requests](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/) explains why a caller-provided request ID also needs a check for changed intent. [RIFL](https://web.stanford.edu/~ouster/cgi-bin/papers/rifl.pdf) stores completion records atomically with operations so a retry can recover an outcome. This fixture binds one issuance to one exact delivery and retains a local receipt with an inbox row. Its additional question is when an absent receipt can be paired with proof that the original operation can no longer commit. It does not implement RIFL’s distributed protocol, migration or garbage collection.
