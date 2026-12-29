# Can the original order status still enter the queue?

A support task reads one order. The database owner revokes its reader role
and grants the same role again. At queue time the status still matches and
the login can read it. Should the host accept the original result?

[Step through the revocation](https://bryanxu3.github.io/AgentShield/orders.html#handoff/regrant/revoke)
and select the next two points. An independent session first got SQLSTATE
`42501` and later read one row. A transaction checking the current value and
an active flag accepted the old result. Checking the original permission
generation as well withheld it. [Changing and restoring the order](https://bryanxu3.github.io/AgentShield/orders.html#handoff/restored)
isolates the other counter, the status revision.

This experiment measures **one committed row in a private PostgreSQL queue**.
The host retains the candidate internally. No worker sends it to a user.
[Freshness](../freshness/) studies what a reader can return.
[CommitGuard](../../../../research/commit_guard/) studies recipient receipts
and retries. Here the question is whether the source and its authority
stayed continuous up to the first queue commit.

## Results

[Ten schedules](results.json) each run once per method, with the same
starting facts and separate resets. Eight schedules use cooperating writers
and complete the decision. Two boundary controls appear below the table.

| Method | Queued out of 8 | Stale state | Reader lost access | Same value and access, superseded version |
| --- | ---: | ---: | ---: | ---: |
| Insert the first result | 8 | 2 | 2 | 2 |
| Replace it with a fresh read | 7 | 1 | 1 | 2 |
| Lock and check value and active flag | 4 | 0 | 0 | 2 |
| Also require both original counters | 2 | 0 | 0 | 0 |

The last three columns classify committed rows in order, at most once per row.
The last column matters when the application requires uninterrupted authority
and an unchanged revision. A service that only needs the latest value under
current access may deliberately accept those two rows. These finite counts
do not estimate incident rates.

- Move an update [before](https://bryanxu3.github.io/AgentShield/orders.html#handoff/early_update)
  or [after](https://bryanxu3.github.io/AgentShield/orders.html#handoff/late_update)
  the fresh query. The recheck replaced the old state only in the first order.
  Both locking methods kept the original candidate and withheld it in both
  orders. They sacrificed a possible refresh in the first one.
- Move a revocation across the same point. An early revocation caused the
  fresh read to return `source_unavailable`. A later one let the already
  selected result enter the queue. The original login could no longer read it.
- With no change all four methods queued a row. In
  [the reverse order](https://bryanxu3.github.io/AgentShield/orders.html#handoff/queue_first)
  both locking methods also challenged a cooperating revoker between the
  final check and the insert. That writer failed to acquire the protocol
  lock (`change_wait = 55P03`). After the queue committed, revocation
  succeeded and the existing row remained.

**Boundary controls.** When a [different transaction holds the lock](https://bryanxu3.github.io/AgentShield/orders.html#handoff/busy),
the two locking methods return `unresolved` for `queue_wait = 55P03`.
An independent session counted zero rows in each trial. Access was still
active. The two methods without a lock inserted a row each.

When an owner [revokes the role outside the protocol](https://bryanxu3.github.io/AgentShield/orders.html#handoff/untracked),
**all four methods admit a row** even though an actual lookup gets `42501`.
The companion flag and generation cannot detect an administrator who
changes role membership independently.

## How the experiment works

1. [The runner](run.py) starts with the matched AccessRisk fixture. Six
   distinct sessions handle changes, initial read, fresh read, queue write,
   committed-state inspection and independent reader lookup. The task's
   application grant stays active throughout. Only database membership
   changes. All connections use READ COMMITTED.
2. [Capture](admission.py) wraps the original task query with a join to a
   single version row. The source key, projected state and two counters come
   from one statement snapshot. The existing `RecordSelection` and
   `RecordReadPEP` check the source and grant. Only the host retains the
   counters. Only the refresh arm runs [the existing recheck](../freshness/refresh.py)
   at the `check` checkpoint, on a different idle read-only connection.
3. [The schema](schema.sql) increments the revision in a trigger on each
   actual state change. The cooperating owner locks the companion row,
   executes a real PostgreSQL `REVOKE` or `GRANT` and updates the active
   flag and epoch in the same transaction. The epoch advances on each change.
   Each change commits before the next checkpoint. The harness uses explicit
   calls and `FOR UPDATE NOWAIT` for contention, with no timing sleeps.
4. The two locking methods lock that same companion row, read the current
   state and compare inside the queue transaction. One additionally checks
   both counters. A cooperating state writer must update the locked row in
   its trigger before its change can commit. A cooperating role writer must
   acquire that row first. The trusted queue account has separate access
   and the task login cannot insert. The checks are host code, so a caller
   with arbitrary SQL on the writer connection could bypass them.
5. The observer and original login sample committed facts at each step and
   on both sides of the queue attempt. The runner requires identical facts
   across methods, checks the actual persisted key and value, then checks
   the final queue contents again after any later revocation. Timeline
   `same_value` compares the source with the initial read. A run's
   `same_value` compares its committed row with the queue-time source.

The model fixes one shop, login, order, status projection and role path.
Within a trial, the counters must never reset or repeat. The isolated test
resets counters and clears the queue only between trials, with no retained
requests. Other columns, key replacement, deletion, policy edits, inherited
access paths and application-grant changes need their own coverage. This
fixture supplies no general PostgreSQL permission monitor, remote handoff,
retry protocol or guarantee about the eventual recipient.

## Reproduce from the AgentShield root

Check the saved observations, every single-field mutation, the browser
snapshot and the host logic with Python 3.12 and the standard library.

```sh
python3.12 -ISB examples/record_read/postgres/handoff/verify.py
```

For the database replay use Python 3.12, `psycopg[binary]==3.3.11`, an
unprivileged macOS or Linux account and trusted PostgreSQL 17.12 binaries.
Set `PG17_BIN` to their directory. Set `ACCESSRISK` to a trusted checkout
at `ef9aa18102eacc161b5ec6c1a802a1d6a646172b`. The [fixture loader](../fixture.py)
checks [17 pinned inputs](../accessrisk.sha256) before importing code.
Use a dedicated process. The replay accepts no existing database or DSN and
creates a disposable cluster with a private Unix socket and TCP disabled.

```sh
python3.12 -IB examples/record_read/postgres/handoff/run.py \
  --accessrisk "$ACCESSRISK" --postgres-bin "$PG17_BIN" --check
```

The command validates the independent truth table, compares the redacted
JSON byte for byte and prints the recount. Omit `--check` to print the
observations. Any unexpected database error fails the replay.

[The browser test](browser.py) requires Playwright and Chrome. It checks the
local page offline at four widths, every schedule and selectable checkpoint,
fragment navigation, copied links, totals and malformed evidence. After a
reviewed snapshot change, `verify.py --write-web` refreshes the inert JSON in
[the order replay](https://bryanxu3.github.io/AgentShield/orders.html#handoff/steady) and runs the offline tests.

```sh
python3.12 -IB examples/record_read/postgres/handoff/browser.py --browser chrome
```
