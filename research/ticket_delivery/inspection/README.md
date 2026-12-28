# Inspect a stopped T-104 delivery

A canceled queue row can coexist with a live recipient permit. Two claimed
rows can also mean different things. The recipient may already have a verifiable
receipt for one of them. This reader keeps the queue stage, permission and
evidence separate.

## Read an existing fixture

Use Python 3.11+ from the repository root. Stop every writer and use a trusted,
stable pair of single-case SQLite files. Never inspect an active database.
The operator supplies the original T-104 grant version (default 1).

```sh
python3 -I -S -B research/ticket_delivery/inspection/run.py --inspect "$STOPPED_CASE"
python3 -I -S -B research/ticket_delivery/inspection/run.py --inspect "$STABLE_COPY" \
  --original-directory "$ORIGINAL_CASE" --source-version 2
```

The second command illustrates a relocated copy and a rotated grant. These
options are independent. The original path is used only for binding checks. The [Python API](../../../src/agentshield_lab/mainline/ticket_inspection.py)
accepts the trusted source grant directly. When available, supply the
independently retained `DeliveryApproval` as `expected` to check the original
issuance and message. The grant identifies the source mapping. Inspection
cannot tell whether that grant still authorizes a new call.

| Observed stage | What to review |
| --- | --- |
| `empty` or `staged` | No recipient permission was observed. Confirm the source history. |
| `issued` | A matching permit exists without enrollment. An active permit warrants administrator review. |
| `enrolled` | Recipient registration exists. The sender binding is absent. |
| `bound` | The original binding exists with zero queue claims. |
| `claimed` | Check who holds the claim. A durable receipt can exist before the lease expires. Resolve only after the original worker has finished or the expired lease has been recovered. |
| `canceled` | Review a live permit separately. After an authorized stop confirms retirement, keep the proof without reopening the canceled queue. |
| `delivery_unknown` | Reconcile using the original operation and evidence. Missing evidence alone cannot settle a case. |
| `delivered` or `not_delivered` | The sender record matches an existing receipt or retirement proof. |
| `review` | Missing, incompatible or conflicting data. Manual review is required. Exit code 2. |

`review_live_permit` calls for a trusted administrator to check an unresolved
issuance. Preserve any successor. `retired` with evidence `none` is insufficient
to certify non-delivery. `review_recovery` means evidence exists for a separate
operator decision. The reader never sends, claims, withdraws, resolves, creates
a proof or expires a lease.

## Reproduce the checks

```sh
python3 -I -S -B research/ticket_delivery/inspection/run.py --case after_issue
python3 -I -S -B research/ticket_delivery/inspection/run.py --check
PYTHONPATH=src python3 -S -B -m unittest discover -s tests -p test_ticket_inspection.py
```

The [study](results.json) uses 15 isolated synthetic cases. A separate writer
exits abruptly after seven different real operations. Controls cover ordinary
delivery, cancellation, pending work, lost acknowledgement, a negative proof,
reissue, a missing file and a different operation sharing the same key. Each
case compares file names, modification times and bytes before and after two
reads. Only the study creates temporary fixtures.

The reader opens existing files with SQLite read-only immutable mode, checks
their shape and rejects visible journals or WAL sidecars. It cannot prove
that a copy is complete, establish cross-file atomicity or detect a coordinated
replacement of every trusted input. Staging alone cannot prove that no permit
ever existed. The interruption points follow completed operations and exclude torn writes or power loss.
