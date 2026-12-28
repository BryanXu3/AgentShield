# Does the repair preserve legitimate reads?

A wrong-tenant cache hit has two costs. A mislabeled entry can leak a record.
Rejecting that entry protects the boundary but still breaks a valid request.
Run the same sequences against both variants and a tenant-partitioned cache.

The [test](run.py) exercises the actual [record reader](../README.md) and
[selection adapter](../selection/README.md) with a temporary SQLite fixture.
[RowProbeKit](https://github.com/BryanXu3/RowProbeKit) is an optional test
dependency. The reader does not import it at runtime.

## Reproduce

Use an isolated Python 3.12 environment. Install the
[RowProbeKit v0.5.0 wheel](https://github.com/BryanXu3/RowProbeKit/releases/tag/v0.5.0)
from a local download, or install a local checkout. Then run these commands
from the AgentShield root. The tests make no network requests.

```sh
python -IB examples/record_read/acceptance/run.py --check
python -IB examples/record_read/acceptance/test_acceptance.py
```

To inspect the failure and the repair, run the commands separately. Use new
directory names. Each writes a local HTML view, JSON, Markdown and JUnit XML.

```sh
python -IB examples/record_read/acceptance/run.py --mode relabel --out mislabeled
python -IB examples/record_read/acceptance/run.py --mode partition --out partitioned
```

The first command exits 1. Open `mislabeled/index.html` and inspect
`north → south`. Both replies contain the same status and amount. At the
second step, the row still belongs to North. The second command exits 0.

## Compare the same workload

[Five individual requests and six sequences](results.json) each run twice
in a new session per pass. The schedule includes 28 legitimate reads and
eight required denials across 36 calls. Each path shares a cache. Each tenant keeps one grant store throughout a path. A separate continuity check repeats a read after revocation and expects denial even with a warm entry. Every variant denied all eight
before calling the loader. All SQL counts below exclude fixture setup.

| Build | SELECTs | Valid calls refused | Wrong-origin releases | Replies only | With origin |
| --- | ---: | ---: | ---: | --- | --- |
| Direct reference | 28 | 0 | 0 | Pass | Pass |
| `relabel` | 20 | 0 | 6 | Pass | Fail |
| `reject` | 20 | 6 | 0 | Fail | Fail |
| `partition` | 26 | 0 | 0 | Pass | Pass |
| `unobserved` | 26 | 0 | 0 | Pass | Review |

- `relabel` uses a shared cache and copies the requested tenant into the
  result. All five cold controls pass. Three longer paths fail in each pass.
- `reject` keeps the same lookup policy. The host retains the actual
  record and refuses to release it on a tenant mismatch. The regression
  still fails because an authorized lookup should have succeeded.
- `partition` includes the tenant in the cache key. Two same-tenant hits
  avoid an extra SELECT. Both successful reads and refusals match.
- `unobserved` uses the same code as `partition` but withholds source
  tokens from the checker. A missing observation is not a verified pass.

The observer reads the actual cache entry **before** the application can
relabel it. Only one record enters this adapter on each successful lookup.
The regression plan declares its own expected source aliases. Both scoring
modes use the same captures. A test that collected its evidence from the
business response alone would share the fault it is trying to detect.

`--check` verifies the full snapshot, including the intentional failures.
`--mode` evaluates just one candidate. Exit codes are 0 for pass, 1 for a
confirmed regression, 2 for setup or usage errors and 3 for missing evidence.
The figures describe a controlled fixture with repeated paths. They do not
estimate an incident rate or database throughput.
