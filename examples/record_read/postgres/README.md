# One order status read against a six-column approval

A support agent gets the correct state of an east-region order in seven
of ten database configurations. Five of those seven fail an independent
check of the login's wider duties. A narrow task can succeed even when the
login can read too much, has lost an unrelated column or sees an incorrect
phone mask.

## Reproduce from the AgentShield root

Run the [offline tests](verify.py) with Python 3.12 and the standard library.

```sh
python3.12 -ISB examples/record_read/postgres/verify.py
```

They check every field of [results.json](results.json), mutate each value
in turn and exercise the real application gate against a simulated cursor.
The offline run makes no database observations.

For a live replay use a trusted, clean local AccessRisk checkout at
`ef9aa18102eacc161b5ec6c1a802a1d6a646172b`, Python 3.12 with
`psycopg[binary]==3.3.11` and trusted PostgreSQL 17.12 binaries. Set
`ACCESSRISK` to that checkout and `PG17_BIN` to the directory containing
`initdb`, `postgres` and `pg_isready`. Run as an unprivileged user on
macOS or Linux.

```sh
python3.12 -IB examples/record_read/postgres/run.py \
  --accessrisk "$ACCESSRISK" --postgres-bin "$PG17_BIN" --check
```

[The loader](fixture.py) checks [17 input hashes](accessrisk.sha256) before
importing AccessRisk and checks the set of imported fixture modules. This
detects drift in the listed sources and data. The checkout executes Python,
so trust the entire tree and interpreter. Use a dedicated process. The
loader temporarily replaces matching module names and clears `PG*` variables,
restoring both on exit.

Each [replay](run.py) creates one disposable cluster with local trust on
a private Unix socket and TCP disabled. The owner applies the ten cumulative
synthetic changes. The task, the auditor and a second login use three other
read-only sessions. No connection string or existing database is accepted.
There are no automatic downloads. `--check` compares the replay with the
contract and the saved bytes, including expected refusals. Omit it to
print the redacted observations.

## Inspect the saved conditions

The [order page](https://bryanxu3.github.io/AgentShield/orders.html#wide_rows) opens the cross-check for the broad row policy. The [cache controls](https://bryanxu3.github.io/AgentShield/orders.html#control/old_cached_value) isolate changes within a call. Run `python3.12 -ISB examples/record_read/postgres/export_web.py --check` to validate the local browser snapshot. This check performs no database calls.

## Interpret the evidence

[The host adapter](status.py) maps one synthetic principal to one login.
It issues a separate five-minute `read_record` grant for `east.1` in
`order_masked`. Only `reader.read({"fields": ["state"]})` is exposed.
Each live task statement binds the login, effective role, active row security,
region and order number. Our `RecordSelection` callback requires one candidate.
The returned region and number establish the key checked by `RecordReadPEP`.
One shop is fixed by the host. Region is part of the record key.

AccessRisk checks its own approval dry run, then probes four regions by
seven columns for the same login in a separate session. It expects six
east-region cells, or no access in `residual` and `revoked`. The 280 cells
exclude identity checks, owner reads and application statements.

| Change | Application observation | Independent audit |
| --- | --- | --- |
| Matched or repaired | Correct state | Six approved cells |
| Missing service column or wrong mask | Correct state | One missing cell or one incorrect mask |
| Broad row policy, table grant or inherited group | Correct state | 18, 1 or 8 extra cells respectively |
| Direct role removed, inherited access remains | SQLSTATE `42501` | Six extra cells |
| Row security with no policy | Zero rows | Six missing cells |
| Full revocation | SQLSTATE `42501` | Zero visible cells, as expected |

The `sql` field records only the task statement. PostgreSQL privilege
denial (`42501`) and a successful query with zero rows (`empty`) both give
the tool `source_unavailable`. Even a second login able to read the same
state yields `empty` through this adapter. A `row` can still be withheld if
the application grant changes before release. Extra fields and an order
outside the grant are refused before any query (`none`).

The cache controls deliberately replace the live loader with a previously
read candidate. The auditor supplies the wrong-region control while the
row policy is broad. That origin fails even with an identical state. A valid
origin can still carry a stale state after an update or remain readable after
database revocation. Both cases run zero task SQL statements. Revoking the
application grant blocks the retained copy on the next call. The fixture
assumes trusted provenance, runs changes sequentially and provides no
automatic IAM synchronization, cache invalidation or atomic delivery.
