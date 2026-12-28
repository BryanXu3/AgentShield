# What survives the loss of the sending application?

The [earlier lease experiment](../recovery/) keeps a supervisor alive to receive
an approval over a pipe. Here the sending application exits completely. A new
process has only the trusted locations of the original three SQLite files.
It can confirm a lost acknowledgement after the claim expires. Even a saved
approval cannot turn an unsent reply into a delivery attempt.

## Reproduce the handoff

From the repository root, use Python 3.11+ on macOS or Linux with the standard
library. The runner accepts only fixed synthetic examples.

```sh
python3 -I -S -B research/ticket_delivery/handoff/run.py --case during_save
python3 -I -S -B research/ticket_delivery/handoff/run.py --case after_commit
python3 -I -S -B research/ticket_delivery/handoff/run.py --check
PYTHONPATH=src python3 -B -S -m unittest discover -s tests -p test_approval_store.py
```

Each case uses fresh temporary directories. The [sender](actor.py) performs
the ordinary T-104 reads and submission. It exits abruptly at a specific
operation in 13 cases. Two controls finish normally. The [runner](run.py)
waits for exit, then starts two recovery interpreters in succession. Neither
receives an approval in arguments, environment, or a pipe. Only the sender's
test clock is adjusted to place claims before or after their deadlines.
Recovery uses the host clock.

| [Recorded case](results.json) | What the operator can conclude |
| --- | --- |
| `before_save`, `during_save` | Issuance has happened. The first has an empty slot. The second exits after the update, before commit, leaving a journal. Both need review. |
| `after_save`, `after_enroll`, `after_bind` | The approval survives. Enrollment and binding progress separately. No worker has claimed the item. Review the active permission. |
| `after_claim`, `after_commit` | The same expired queue state yields either an unknown with no receipt or confirmation using the original receipt. |
| `active` | A receipt already exists. The live lease keeps the queue claimed. |
| `source_expired` | The sender used a historical fixture clock. A separate fresh PEP read with that expired grant is denied. The original receipt still verifies. |
| `superseded` | An explicit administrator action retires the original and records its proof before a successor delivers under the same key. Only the successor has an inbox row. |
| `lost`, `unsafe`, `mismatch` | Missing approval file, excess file permissions or another delivery pair at the same location each block recovery, even with a receipt. |
| `normal`, `concurrent` | Both confirm an existing delivery. Four simultaneous saves of the same approval through separate SQLite connections commit one update. |

`review` is the runner's disposition for a refusal. The queue stays at
`initial`. `expired` records whether this invocation ended the lease.
`effects` counts the inspected inbox rows. `original_rows` counts those with
the original issuance. In `mismatch` the runner substitutes a second real
synthetic submission with identical key and body but different identifiers.
The runner compares receipt or proof identities privately. It checks that
the recipient rows, private files and a second expired queue item remain
unchanged, and that a repeat recovery leaves the queue unchanged.

## Wire the trusted host

Use two new sibling paths under a trusted private parent. Keep the paths and
all approval values out of tool arguments, logs and reports. The host supplies
the same source grant that it issued to the PEP.

```python
from agentshield_lab.mainline.approval_store import ApprovalStore, handoff_paths
from agentshield_lab.mainline.ticket_delivery import TicketDelivery

private, delivery = handoff_paths(trusted_parent)
store = ApprovalStore.create(private, delivery=delivery, source_grant=grant)
pep = TicketDelivery(
    delivery, principal, task, grants, grant.grant_id, retain_approval=store.retain
)
# Run the ordinary reads and submission through pep.call.

# In a fresh process, import ApprovalStore and supply the same trusted paths.
private, delivery = handoff_paths(trusted_parent)
reader = ApprovalStore.reopen(private, delivery=delivery)
result = reader.recover()
```

The [adapter](../../../src/agentshield_lab/mainline/approval_store.py)
accepts one original copy between issuance and binding. On first save it
checks the source mapping, staged message and current recipient permit.
A failed callback blocks binding and claiming. A permission may still be
active. Route failures to administrator review. Do not bootstrap replacement
files or reconstruct an approval from the queue.

Reopen after the writer has finished. The reader refuses journal sidecars
and checks SQLite header bytes 18 and 19 for rollback format before opening.
This avoids creating WAL files even on a clean checkpoint. The reader keeps
ordinary SQLite locks and opens the private file read-only. Its `recover()`
delegates to
[claim recovery](../../../src/agentshield_lab/mainline/ticket_recovery.py),
which may update the matching queue attempt. `load()` returns a detached
private copy. The approval records a past decision and grants no new
permission. Recovery cannot send, revoke, create a missing proof or update a
ticket. Any business correction needs a separate authorized action.

Use stable, trusted local storage. Use `handoff_paths` on the existing trusted
parent before constructing either component and again at restart. This handles
an ancestor such as a temporary directory alias when a worker uses its current
working directory. The approval and sender both bind the exact absolute paths
supplied to them. Do not change their spelling or redirect either leaf.
The directory and file must belong to the
current user with modes `0700` and `0600`. The private SQLite file contains
the original message and permit in plaintext. Checksums and path bindings
detect accidental mix-ups. They provide no authentication against a host
that can replace or roll back all files. This experiment covers process exit
only. It assumes a reliable host clock and makes no cross-file transaction,
power-loss or remote delivery guarantee.
