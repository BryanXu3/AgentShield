# Protocol · Which grant must still be valid when a board row commits?

Freeze the already approved two fields from the previous [host_late](../continuity/README.md)
dispatch. Require the same actor, assistant, tenant, session, project, task, purpose, board,
grant ID and **original version 1** at the first committed board write. A withdrawal becomes
effective on **commit**. A later approval for the same parties receives a new version.
There is no retroactive recall. If the authority is absent, withhold the job for review.
Task membership and both values stay fixed. There is no clock expiry during the trial.

Give every arm a fresh namespace in one disposable PostgreSQL cluster. Use the same frozen
job in all arms. Test, in order of increasing coordination, these three read boundaries.

* **Remote check** models an authority queried through a separate, completed transaction.
  Use its answer without another read in the publishing transaction.
* **Mirror** locks a local SQL copy in the board transaction. Refresh it by an explicit
  copy from the authority. The harness controls when this happens.
* **Authority** locks the controlling grant row, checks the original binding, and stages
  the board insert on the same connection. Keep the lock until commit or rollback. Every
  withdrawal and reapproval updates that same row and advances its version.

## Ten independent schedules, each repeated under all three policies

| Schedule | Authority and mirror | Business requirement |
|---|---|---|
| between | Revoke after the separate check, before entering the board transaction. Hold back the copy. | Stop |
| lag | Revoke before the separate check. Hold back the copy. | Stop |
| synced | Same withdrawal, propagate it before publication. | Stop |
| regrant | Commit withdrawal and then a new approval under the same ID. Refresh the copy. | Stop the original job |
| stable | No changes. | Deliver once |
| after | Withdraw only after observing a committed board row. | Keep that row |
| subject | Faulty initial registration names a different worker at v1. | Stop |
| scope | Faulty initial registration names a different board at v1. | Stop |
| missing | No authoritative registration or copy. | Withhold |
| mirror_missing | Valid authority but no local copy. | Deliver once |

Use a separate observer connection to check the authority and rows before and after
publication commit and again after any subsequent withdrawal. Check the exact projection
and job binding. Count correct writes, unauthorized writes, stops and reviews separately.
An unavailable copy can cost a legitimate delivery. A publication attempt does not establish
delivery. [Predictions and scoring](oracle.py) are independent of the SQL driver.

## Seven independent transaction probes outside those counts

1. Stage a publication and attempt withdrawal on another connection before committing it.
   The remote and mirror controls should let withdrawal commit first. In the authority
   arm the withdrawal must actually wait for the publisher.
2. Reverse the order on the authority, then repeat both orders with the holder rolling
   back. The waiter must continue in its original transaction. Verify committed state
   while blocked, after the holder ends and after the waiter commits.
3. Stage two identical publications. Require a real wait and one stored row. Reconcile
   a repeated attempt after a committed withdrawal separately.

For each of the five expected waits require the exact blocking backend, a lock wait,
and both participants holding relation locks on the authoritative table. No forced
timeout counts as success. Use no elapsed-time or throughput claim.

The grant record controls only this local posting permission. This does not test Odoo
again, a network grant service, live replication, wall-clock expiry, asynchronous
downstream delivery or a transaction spanning systems. A copied external decision cannot
be made authoritative just by locking the copy.
