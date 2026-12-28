# Recover one T-104 claim after a worker exits

A worker can disappear just after taking a reply or just after the recipient
commits it. Both queues say `claimed`. Before the deadline both claims belong
to their workers. At the deadline the first becomes unknown and the second
can be confirmed from its original receipt.

[Compare both cut points](https://bryanxu3.github.io/AgentShield/resolution.html#lease-commit_at) or [release the original worker](https://bryanxu3.github.io/AgentShield/resolution.html#lease-late_ack) in the read-only replay.

## Reproduce the comparison

Run from the repository root on macOS or Linux with Python 3.11+ and the
standard library. These commands accept only synthetic scenarios.

```sh
python3 -I -S -B research/ticket_delivery/recovery/run.py --case claim_at
python3 -I -S -B research/ticket_delivery/recovery/run.py --case commit_at
python3 -I -S -B research/ticket_delivery/recovery/run.py --case late_ack
python3 -I -S -B research/ticket_delivery/recovery/run.py --check
PYTHONPATH=src python3 -B -S -m unittest discover -s tests -p test_ticket_recovery.py
```

The [study](study.py) uses fresh temporary SQLite pairs. Eleven senders exit
abruptly after a real claim or inbox commit. A surviving supervisor receives
the approval over a private pipe before binding. Only the harness controls
the clock. It checks one second before, exactly at, and one second after the
stored deadline on independent runs.

| [Recorded case](results.json) | Outcome |
| --- | --- |
| `commit_before` | The claim stays live even with a committed receipt. |
| `claim_at`, `commit_at` | Expire only the selected claim. Keep the first unknown and confirm the second. |
| `revoked_only`, `stopped` | Revocation alone leaves an unknown. An existing administrator proof closes the original. |
| `superseded` | A successor delivers under the same key. The proof still rules out the old issuance. |
| `batch` | Explicit batch expiry changes both expired claims. All 13 targeted cases leave the unrelated row intact. |
| `race` | Four supervisor threads with separate SQLite connections reach the queue writer lock together. One expires the claim. The audit records one unknown and one delivered update in that transaction. |

Three more cases pause a live sender with events. In `late_accept` the original
request can still arrive after expiry. A second observation verifies its receipt.
In `late_stopped` an explicit administrator stop wins and the delayed request
is denied. In `late_ack` the supervisor already confirmed the receipt when
the worker returns. The worker cannot use that result to update the ticket.
Each case includes a repeated submission and observes just one transport call.

## Trusted host integration

Provide independent storage before invoking any business tools. The callbacks
below belong to the trusted application. Keep the approval private, including
the original message. A list inside a worker will disappear with that worker.

```python
from agentshield_lab.mainline.ticket_delivery import TicketDelivery
from agentshield_lab.mainline.ticket_recovery import recover_ticket_claim

pep = TicketDelivery(
    directory,
    principal,
    task,
    grants,
    grant_id,
    retain_approval=supervisor.save_original,
)
# Issue the ordinary evidence reads and claims through pep.call.
# In the surviving supervisor, after a worker interruption
result = recover_ticket_claim(directory, expected=supervisor.load_original())
```

The optional synchronous callback receives a detached copy after issuance
and before binding. Return `None` or `True` only after saving it. An exception
or any other result blocks binding and claiming. The tool reports
`business_rejected:ApprovalRetentionError`. An active recipient permit can
remain with a staged row and requires explicit administrator review.

The [recovery API](../../../src/agentshield_lab/mainline/ticket_recovery.py)
checks the trusted approval and bound attempt under the queue writer lock.
It samples the host clock after acquiring the lock. Only the matching expired
owner and attempt may transition to unknown. Existing recipient evidence is
checked read-only. A mismatch raises and rolls back the queue transaction.
A missing store is never created. Canceled and unclaimed rows cannot restart.

- `state` reports the durable queue state. `expired` tells whether this call
  ended the lease.
- `evidence` is `unchecked` during a live lease. `pending` means the original
  permit is still active without a receipt. `none` means no retained proof
  of retirement was available. Either unknown can be checked again.
- `receipt`, `revoked` and `superseded` identify verified evidence. A repeat
  call verifies the saved outcome again without sending or creating proof.

Recovery never updates the in-memory ticket. A confirmed delivery can coexist
with an open ticket. Use the verified outcome for a separately authorized
business update. There is no automatic ticket repair or resend. The existing
batch API remains explicit. This experiment assumes a trustworthy host clock,
stable local files, retained evidence and a cooperating recipient. It makes
no claim about external transports, cross-file atomicity or power loss.
