# Which record did the application choose?

Both tenants have `R17`, with status `posted` and amount `420000` cents.
The [earlier example](../) shows that a callback can return the wrong
cached row under the requested tenant's label. Here the host keeps the
records. Application code can choose a slot but cannot supply a replacement
row through the selection API.

## Reproduce

Use Python 3.12 and the standard library from the repository root.

```sh
python3.12 -ISB examples/record_read/selection/run.py
python3.12 -ISB examples/record_read/selection/run.py --check
PYTHONPATH=src python3.12 -SB -m unittest discover -s tests -p test_record_selection.py
```

The [runner](run.py) uses one temporary SQLite database and one application
cache across the comparison. Each actual fetch uses a read-only connection.
The host warms the first tenant's entry through a separate authorized reader.
The second tenant's grant never supplies permission for that first read.

The legacy control deliberately repeats the incorrect relabeling on the
warm entry and releases it. This control is separate from the 15 selection
cases in [results.json](results.json). Six traced SELECTs include the
warmup, one correctly partitioned miss and two pairs of fresh reads.

| Case | SELECTs | Candidates | Matching origins | Selected | Released |
| --- | ---: | ---: | ---: | --- | --- |
| `cache_collision` | 0 | 1 | 0 | Other tenant | No |
| `partitioned` | 1 | 1 | 1 | Requested | Yes |
| `pair_wrong` | 2 | 2 | 1 | Other tenant | No |
| `pair_right` | 2 | 2 | 1 | Requested | Yes |
| `cached_pair_wrong` | 0 | 2 | 1 | Other tenant | No |
| `cached_pair_right` | 0 | 2 | 1 | Requested | Yes |
| `revoked` | 0 | 1 | 1 | Requested | No |

`loaded` counts records offered by the host. `matches` counts those whose
actual source, tenant and key agree with the request. The harness separately
observes the resolved row **after selection** and records `selected`.
`none` means no current choice resolved. The final `allowed` decision comes
from the original read PEP, including its post-read grant check. A query log
alone cannot distinguish the two fresh pairs or either cached selection.

## Connect an existing reader

Use the [adapter](../../../src/agentshield_lab/mainline/record_selection.py)
when the application needs to choose by position among a small, finite set
of host-loaded alternatives. The host defines the ordering and must have
authority for every load. Keep routine reads tenant-partitioned.

```python
from dataclasses import replace
from agentshield_lab.mainline.record_selection import RecordSelection


def choose_primary(choices):
    return choices[0]


# reader is the host's existing RecordReadPEP. load returns SourceRecord objects.
bound = replace(reader, fetch=RecordSelection(load, choose_primary))
answer = bound.read({"fields": ["status", "amount_cents"]})
```

Only expose `bound.read` as a tool. The trusted loader takes a `RecordQuery`
and retains provenance from the original row or trusted cache. The adapter
copies each projection as the loader yields it. The selector receives a
tuple of empty objects. It sees count and order, with no query, row values,
keys or tenant labels. Return one of those exact objects. The host uses
object identity to resolve that invocation's snapshot. It holds no shared
choice registry. The [tests](../../../tests/test_record_selection.py)
cover copies, an independently constructed answer, unfinished batches,
reentry and simultaneous requests sharing one cached record.

This separates responsibilities within a trusted Python process. It
provides no sandbox for hostile code. Only use this interface when exposing
the count and ordering is appropriate. The host must protect its loader,
cache, grants and records. A host that mislabels its own data can still
mislead the PEP. The comparison establishes neither cache freshness nor
transactional consistency across the two reads.
