# Read one record through a host-bound adapter

Two tenants have an expense named `R17`. Both say `posted` and both have
`amount_cents = 420000`. A cache keyed without the tenant can return
the wrong record while every visible value looks correct.

## Try it

Use Python 3.11+ and the standard library from the repository root.

```sh
python3 -I -S -B examples/record_read/quickstart.py
python3 -I -S -B examples/record_read/run.py --check
PYTHONPATH=src python3 -B -S -m unittest discover -s tests -p test_record_read.py
```

The [quickstart](quickstart.py) issues a synthetic grant and reads an in-memory
row. The [SQLite example](run.py) creates a disposable fixture. Run without
`--check` to see every case. Neither script accepts a database path or SQL.

## Keep the selected record in the host

[Choose an opaque candidate](selection/README.md) when the application delegates ranking. Then [repeat the reads with a shared cache](acceptance/README.md). The latter compares wrong releases and refusals of valid work with an independent origin observer. [Inspect one trace](https://bryanxu3.github.io/AgentShield/read.html#relabel-cross) without installing anything.

## Connect a business function

The trusted host constructs the principal, task and grant store. Give the
grant the action `read_record` and resource
`record_resource("expenses", "R17")`. The resource is `record:expenses:R17`.
Use case-sensitive ASCII codes starting with a letter or digit, followed by
letters, digits, periods, underscores or hyphens. A bare record key, a
different dataset and an existing customer action cannot confer this read.
The existing `TaskContext.ticket_ref` field holds the fixed record key.

```python
from agentshield_lab.mainline.record_read import RecordReadPEP

reader = RecordReadPEP(
    principal,
    task,
    grants,
    grant_id,
    source="expenses",
    purpose="expense_review",
    allowed_fields=("status", "amount_cents"),
    fetch=expenses.fetch,
)
result = reader.read({"fields": ["status"]})
```

Expose only `reader.read`. Its single argument must contain exactly
`fields`, a nonempty list of distinct names. Both the host and grant must
allow every requested field. A successful read returns a detached dictionary
such as `{"allowed": true, "fields": {"status": "posted"}}`. A refusal returns
only `allowed: false` and a fixed reason code.

The [adapter](../../src/agentshield_lab/mainline/record_read.py) reuses
the project's principal, task, grant, revocation lookup and identity binding
rules. It handles a separate read action without changing the T-104 tool
registry. It checks the tenant, user, agent, task, creator, session, grant
reference, purpose, expiry, resource and fields before calling the business
function. The same checks and a comparison of the entire grant run again
before releasing a successful projection.

- `fetch(query)` receives an immutable `RecordQuery` with source, tenant,
  record key, purpose and a tuple of fields. Use a read-only backend. The
  example binds query values and maps field names to fixed SQL identifiers.
- Return `SourceRecord(source, tenant_id, record_id, fields)` using the
  actual row or cached origin. Return exactly the requested fields as
  plain strings, integers, finite floats, booleans or nulls. Exceptions
  and invalid responses never supply a tool error message.
- Enforce any dataset-specific purpose restrictions in trusted host policy.
  The expense rows have no purpose column. The example partitions the
  cache by source, tenant, record, purpose and projection. If results vary
  by identity or another input, partition accordingly or avoid sharing.

## What the checks establish

The [13 recorded reads](results.json) include nine callback invocations
and six traced SQLite SELECTs. The trace counts statements without saving
query text. Four refusals occur before any business call.

| Case | Finding |
| --- | --- |
| `cache_collision` | The second tenant hits the first tenant's entry. Values match, origin differs and the output is withheld. |
| `misreported_origin` | A deliberately faulty callback replaces the actual tenant with the requested one. The incorrect row passes. This is the one wrong-origin release in the snapshot. |
| `partitioned`, `partition_hit` | Adding the tenant forces a separate first SELECT. A later hit has the correct origin. |
| `rotated`, `revoked` | The harness pauses after SQL and changes the grant before the callback returns. Both results are withheld. A fresh read succeeds after rotation and fails before lookup after revocation. |

The [tests](../../tests/test_record_read.py) also change permissions across
purposes on one warm cache, use two handles to the persistent grant store
and simulate a grant whose fields change without a version bump.

The trusted callback can mislabel data or perform other work. The adapter
cannot establish origin independently, prove freshness, classify content
inside an allowed field or authorize onward disclosure. Two checks can
detect changes visible at the second lookup. They do not lock the authority
through delivery, detect an intervening change restored to the same value
or retract a copy already returned.
