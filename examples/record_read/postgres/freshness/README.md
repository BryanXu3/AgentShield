# Does one more query refresh a cached order?

After an update committed, the older `REPEATABLE READ` transaction read the
previous state again. A separate idle reader got the current state for the
same cost of one task statement. The trade-off appeared when the reader
timed out or was unavailable. Both rechecks withheld two otherwise valid
answers. The retained copy happened to be correct in those two controls.

## Use the host adapter

The trusted host has already created a reader with the AgentShield
`status.status_reader` fixture and retained the selected `SourceRecord` from
a successful call. Keep the existing grant store. A new grant on a cache
hit would invalidate this comparison.

```python
from examples.record_read.postgres.freshness.refresh import refreshed

task = refreshed(reader, retained_record, dedicated_reader)
answer = task.read({"fields": ["state"]})
```

[The adapter](refresh.py) replaces only the trusted loader. It rejects a
different source, tenant or order key before touching the database and
requires an idle psycopg autocommit connection. It fetches the current
state and actual key together with the original login, effective role,
region and row-security checks. The existing `RecordSelection` and
`RecordReadPEP` still select and validate the row and check the grant again.
No error path falls back to the stored value.

Use an exclusive, read-only connection to the same authoritative database
under the same bound login. The fixture uses `READ COMMITTED` and a new
transaction for each statement. The host owns the connection, provenance
and cache partitioning. The idle test assumes exclusive use. It cannot
identify a lagging replica or protect a shared handle from another caller.

## Reproduce

Run both commands from the AgentShield repository root. The offline tests
use only Python 3.12, AgentShield and a controlled cursor.

```sh
python3.12 -ISB examples/record_read/postgres/freshness/verify.py
```

For the replay use Python 3.12 with `psycopg[binary]==3.3.11`, an
unprivileged macOS or Linux account and trusted PostgreSQL 17.12 binaries.
Set `PG17_BIN` to their directory and `ACCESSRISK` to the trusted checkout at
`ef9aa18102eacc161b5ec6c1a802a1d6a646172b`. AgentShield checks the listed
AccessRisk inputs before loading fixture code. Run in a dedicated process.

```sh
python3.12 -IB examples/record_read/postgres/freshness/run.py \
  --accessrisk "$ACCESSRISK" --postgres-bin "$PG17_BIN" --check
```

Each replay creates a new synthetic cluster on a private Unix socket with
TCP disabled. It starts from the original six-column approval and row
policy. The script accepts no existing database. Omit `--check` to print
the observations in [results.json](results.json). The report keeps reason
codes and equality flags and omits raw keys, states and connection details.

## What the counts mean

| Method | Task statements across 12 calls | Stale returns | Returned without current access | Valid requests withheld |
| --- | ---: | ---: | ---: | ---: |
| Retained candidate | 0 | 1 | 2 | 0 |
| Existing repeatable-read transaction | 9 | 1 | 0 | 2 |
| Independent fresh transaction | 9 | 0 | 0 | 2 |

The last three columns cover the nine cases with stable facts throughout
the call. Each method runs the same schedule separately. Before each call
the owner reads the committed row, another session with the task login
attempts the lookup, and the host checks the grant store and cached origin.
The harness repeats those checks after the call. It requires identical
facts across methods. `valid_denials` counts availability costs when the
origin matched, the grant was active and the independent login read the
target. A wrong-order copy is deliberately ineligible even at equal value.

- The retained copy survived both a role revocation (`42501`) and a missing
  row policy (zero rows). Both rechecks refused. This PostgreSQL run
  observed the changed access even under the older data snapshot.
- The old transaction usually warms the cache itself. For the missing-policy
  and timeout controls it pins a snapshot with `pg_current_snapshot()`
  while a separate session warms the cache, leaving the table free for the
  owner to lock. An exclusive lock reliably triggers a task statement
  timeout (`57014`). A closed handle yields no query. Both produce
  `source_unavailable`. The actual adapter also refuses an active old
  transaction without querying or ending it.
- Each task attempts at most one bound SELECT. The counts include timed-out
  and denied attempts. They exclude one checked cache warm-up, four
  independent observation attempts, session setup and owner changes per
  trial. A wrong key, prior application revocation or a closed reader
  consumes zero task statements.
- A value changed and changed back compares equal. The seven-column source
  has no trusted revision. If one exists, validate the full origin and
  revision together under current access. This experiment measures only
  value equality and access at the observed points.

The final three cases change one fact after candidate selection and before
the PEP returns. All three methods withheld a reply on application grant
revocation. All three returned the prior state after a database update and
returned a value after a database revocation in that interval. The report
keeps those two gaps separate from the stable cases. A fresh read offers
neither atomic delivery nor automatic synchronization between grants.
