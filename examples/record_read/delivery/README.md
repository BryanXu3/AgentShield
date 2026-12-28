# What if a grant is revoked after a successful read?

An expense passes [selection](../selection/) and the [read PEP](../).
A revocation can still commit between the last check and a separate write.
This example defines **delivery as the commit of one local inbox row**.
The grant, expense and inbox all live in the same temporary SQLite file.

## Reproduce

From the repository root, use Python 3.12 and the standard library.

```sh
python3.12 -ISB examples/record_read/delivery/run.py --check
python3.12 -ISB examples/record_read/delivery/test_delivery.py
```

[Compare two identical replies in the browser](https://bryanxu3.github.io/AgentShield/read.html#delivery/lost_confirmation) or recreate just one case. A successful inspection of a deliberate failure also exits zero.

```sh
python3.12 -ISB examples/record_read/delivery/run.py --case lost_confirmation
python3.12 -ISB examples/record_read/delivery/run.py --case rolled_back
```

Omit `--check` to print the [redacted observations](results.json).
The [runner](run.py) accepts no database path, credentials or destination.
It creates a new synthetic fixture per case. SQLite triggers record write
order in the same transactions as the changes. A separate reader counts
committed inbox rows.

| Schedule | Committed events in order | Final rows |
| --- | --- | ---: |
| `split_check` releases the lock after the last check | revoke → inbox | 1 |
| `revoke_first` revokes after selection, before the writer starts | revoke | 0 |
| `commit_first` tries to revoke after the last check, inside the writer | inbox → revoke | 1 |
| `rotate_first` issues the next version with identical scope | rotate | 0 |

The first row is an intentional failing control. Both paths use the same
checks and insert. In `commit_first`, the second handle runs the real
`PersistentGrantStore.revoke` with a zero lock wait. SQLite returns
`SQLITE_BUSY`. The harness retries revocation after delivery commits.
A later delivery attempt is denied. Revocation leaves the earlier row intact.

## Connect a host

The [example adapter](inbox.py) uses this fixture's SQLite schema and
grant encoding. Keep the file, cache and host configuration trusted and
stable. Bootstrap `inbox.SCHEMA` once alongside the expense and grant tables.
The host retains the original issued grant including its version. The guard
requires the exact serialized form produced by `PersistentGrantStore`, including
the UTC offset at expiry. Equivalent records written by other serializers may
be rejected. During a repeated hour, changing the offset changes the grant. Give it
both `read_record` and the example's separate `deliver_record` action, plus
the authorized recipient. Use a host-assigned operation key unique across
the inbox, and keep it for retries.

```python
from examples.record_read.delivery.inbox import ExpenseDelivery

# reader uses PersistentGrantStore and RecordSelection.
delivery = ExpenseDelivery(reader, issued_grant, recipient, operation_key)
status = delivery.deliver({"fields": ["status", "amount_cents"]})
```

Expose only `deliver` on this path. It returns a status code. The selected
projection stays inside the host. Under `BEGIN IMMEDIATE`, the same PEP
checks the original grant against the active row and reads the requested
projection directly from the expense table. It never calls the application
selector under the lock. The adapter compares typed values, checks for a
prior receipt, then inserts and reads back the exact recipient and envelope.
It returns `committed` only after the transaction exits successfully.

## Why count retries and queries separately?

The 13 guarded cases make 18 attempts and leave six rows. Each row belongs
to a distinct fixture. The split control is counted separately.

- `warm_hit` and `warm_changed` each call the chooser once and save the
  selection SELECT. Each still performs one expense SELECT under the lock.
  An edit to a projected value withholds the stale selection. A wrong-tenant
  hit with identical visible values fails at the first PEP. An extra field,
  a read-only grant and an unapproved recipient all skip the chooser.
- A test trigger changes the inserted recipient. Readback catches it and
  the transaction rolls back. A separate fault raises an exception just
  after a successful commit. Both calls return `unconfirmed`. Independent
  row counts are zero and one. Retrying the original operation after the
  fault clears yields `committed` and `already_committed`, respectively.
- Two threads meet at a barrier after selection. Exactly one inserts. The
  snapshot sorts their outcomes and counts rows once after both finish.
  Other cases count rows after each call. A different projection under a
  committed key returns `operation_conflict` and leaves the original intact.

`selections` counts chooser calls. `selects` counts traced delivery SELECTs
across all attempts in that case. A successful warm delivery takes four
grant lookups across the two PEP calls, one current expense lookup and two
inbox lookups. `warmup` counts preparatory expense SELECTs separately.
Setup, administration and observer queries are excluded.

## Limits

The lock orders local writers. Expiry is sampled at the final PEP check.
An edit restored to identical values or outside the projection is invisible.
The host must protect provenance, filenames, schema and operation keys.
A retry rechecks current authority and data. A refusal says nothing about
an earlier commit. Keep the row for deduplication. A different key starts
a new operation. This example has no external send, distributed authority,
automatic retry or way to retract data already disclosed.
