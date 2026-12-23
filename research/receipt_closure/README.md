# When can a missing receipt become a final answer?

A worker sends an approved reply to ticket T-104. The acknowledgement disappears. The recipient has no receipt when the supervisor asks. **Can the original request still take effect?**

In [CommitGuard’s crash study](../commit_guard/README.md), the sender stopped at `delivery_unknown` in four of nine recovery cases. This follow-up replays all nine from fresh databases. An optional recipient ledger verifies five original deliveries and issues four proofs that the original request never committed and cannot commit later. The sender still reports four unknowns. The new evidence lives at the recipient.

## Start with the counterexample

Run these commands from the repository root on Linux or macOS with Python 3.12. They use the standard library, temporary SQLite files and local child processes.

```sh
python3.12 -BS research/receipt_closure/run.py --order QD
python3.12 -BS research/receipt_closure/run.py --check
```

In `QD` the worker has passed its sender check. A barrier holds the request just before the receiver attempts delivery.

| Step | Observed in SQLite | Treat every empty lookup as final | ReceiptClosure |
| --- | --- | --- | --- |
| Q, query | No inbox row or receipt. Original permission active. | Closed | Pending |
| D, delayed delivery | One inbox row and its receipt commit. | The earlier claim was false. | Delivered on the next query |

A negative answer needs evidence about **both past and future**. The recipient registers the exact operation while its original grant is active. A committed receipt leaves a witness in the same transaction. For a registered operation without a committed receipt, the recipient may close only after observing that the original issuance has been revoked or superseded. A later grant for the same text has a different identity.

## Where did the four unknowns go?

[The replay](study.py) kills the sender at each original boundary, restarts from the stored permit and follows the original recovery policy. The runner compares every baseline field with the published [CommitGuard results](../commit_guard/results.json) before accepting the new outcomes.

| Sender killed | Original grant unchanged | Revoked before recovery | Revoked and reissued |
| --- | --- | --- | --- |
| After inbox insertion, before receipt | Delivered on retry | Closed, revoked | Closed, superseded |
| After receipt insertion, before commit | Delivered on retry | Closed, revoked | Closed, superseded |
| After commit, before acknowledgement | Original receipt | Original receipt | Original receipt |

The first two rows lost both uncommitted inserts. The unchanged grant still allowed a retry. In the other four cells, the recipient verified the original identity and recorded its retirement. Each negative proof survived reopening the database. A deliberately late request was refused in all four. The five positive cases returned the same receipt on replay. None of the queries changed the sender’s queue.

**Enrollment is a prerequisite for a negative proof.** The experiment installs the extension before releasing each synthetic request. It cannot reconstruct missing registrations in a historical deployment. An existing, valid CommitGuard receipt can still be read without enrollment.

## How often was the first answer premature?

The worker starts with an approved request in flight. Q is the first query and D is the delivery attempt. The driver places them in every order with no policy change, one revocation R, or R followed by reissue G. This yields 2 + 6 + 12 distinct orders. Barriers fix the order of committed operations. The policies observe the same request.

| First-query policy | Delivered | Closed | Pending or unknown | Closed while delivery was still possible | Later contradicted by a write |
| --- | ---: | ---: | ---: | ---: | ---: |
| Receipt lookup only | 6 | 0 | 14 | 0 | 0 |
| Declare every missing receipt closed | 6 | 14 | 0 | 6 | 3 |
| ReceiptClosure | 6 | 8 | 6 | 0 | 0 |

The three contradictions are `QD`, `QDR` and `QDRG`. In `QRD` the first answer must also stay pending. Revocation eventually wins, but the administrator has not revoked permission at Q. After all events, a second query confirms **9 deliveries and 11 closed original requests**. These are counts over the stated orders, with no frequency weighting or general failure-rate estimate.

## What if writers overlap?

[The contention test](contention.py) pauses the first writer inside SQLite. An independent zero-timeout connection observes `SQLITE_BUSY`. The competing writer and two resolvers each reach `BEGIN IMMEDIATE` before the first writer is released.

| Transaction that commits first | Both resolvers return | Same key under a fresh grant |
| --- | --- | --- |
| Delivery | The original receipt | A conflict preserves that receipt |
| Revocation | The same non-delivery proof | One new delivery succeeds. The old proof still verifies. |

The fresh request in this race uses a separately issued permit directly at the receiver. The supervisor never replaces the permit attached to an uncertain queue entry.

Two additional process kills interrupt proof creation. Before commit, no proof row survives and the next resolution records a new one. After commit, the next resolution recovers the original proof ID. Neither interruption adds a message or finalizes the queue.

## Reproduce and inspect

```sh
python3.12 -BS research/receipt_closure/run.py --recount
PYTHONPATH=src python3.12 -BS -m unittest discover -s tests -p 'test_receipt_closure.py'
```

- `--check` runs the nine sender kills, twenty orders, two writer races and two proof-worker kills. It validates the observations against [an independent event-order model](oracle.py) and compares the regenerated bytes with [results.json](results.json).
- `--recount` checks the saved evidence and totals without starting workers. Only `--write` replaces the new snapshot.
- [The protocol and runnable example](protocol.md) describe the trust assumptions, transaction boundaries and proof verification. [The tests](../../tests/test_receipt_closure.py) cover altered bindings, missing evidence, rollback and the distinction between a new grant and an old receipt.

The protected effect is one row at a cooperating SQLite recipient. The result says nothing about email delivery, external payments or a recipient that can bypass the guard.
