# Can a board still commit after its host withdraws permission?

[Compare the three checks](https://bryanxu3.github.io/AgentShield/grant.html#between) · [Hide the commit order](https://bryanxu3.github.io/AgentShield/grant.html#board_first) · [Reapprove the same worker](https://bryanxu3.github.io/AgentShield/grant.html#regrant) · [中文复现](../../../docs/reproduction.md#撤权和摘要入库)

The [previous Odoo board](../continuity/README.md) caught a handoff that a connector missed. It still posted once after a [late host withdrawal](https://bryanxu3.github.io/AgentShield/continuity.html#host_late). The task watch and the board shared a transaction. The host grant lived elsewhere.

This follow-up holds the task fixed. The [fixture](fixture.py) takes that earlier dispatch observation, runs it through the existing gateway again and freezes the approved state and UTC deadline, subject, scope and grant version 1. It makes no new Odoo calls. The host now controls **local posting permission** in a dedicated PostgreSQL table. The [business rule](protocol.md) makes withdrawal effective when it commits. A later approval advances the version and requires new work.

The [joint rerun](../joint/README.md) combines this grant comparison with live Odoo changes. [Follow the lock chain](https://bryanxu3.github.io/AgentShield/joint.html#transfer_first) when an edit blocks a writer that already holds the grant and a withdrawal arrives.

## Why the final row can be misleading

In [three pairs of overlapping transactions](https://bryanxu3.github.io/AgentShield/grant.html#board_first), the publisher executes its insert first but keeps the transaction open. The host then tries to withdraw permission. In the replay, switch to “只看最终” and back to “看提交顺序”. All three end with one summary under version 1 and a withdrawn grant at version 2. A separate connection checks what became visible first.

| Publication check | First transaction to commit | Visible immediately afterward | Final board | Verdict |
| --- | --- | --- | ---: | --- |
| [Last separate query](https://bryanxu3.github.io/AgentShield/grant.html#remote_open) | Withdrawal | v2 withdrawn, zero rows | 1 | Unauthorized |
| [Locked local copy](https://bryanxu3.github.io/AgentShield/grant.html#mirror_open) | Withdrawal | v2 withdrawn, zero rows | 1 | Unauthorized |
| [Locked authority](https://bryanxu3.github.io/AgentShield/grant.html#board_first) | Publication | v1 active, one row | 1 | Valid at commit |

The two controls allow withdrawal to commit while the board insert is still invisible. Locking the authority forces withdrawal to wait. Once the board has committed, withdrawal cannot recall its contents. A retry of that old job sees the withdrawn grant and cannot create another row.

## Ten schedules per policy

Each policy receives the same frozen job in a separate schema. The [driver](native.py) executes real SQL in a new private PostgreSQL 17.12 cluster at READ COMMITTED. The remote check is modeled by **a separate completed transaction**. The mirror is a SQL copy refreshed at selected times. Neither involves a network service or native streaming replication. The [comparison and writer](board.py) are shared across all policies.

| Check | Correct write | Unauthorized write | Stopped | Review |
| --- | ---: | ---: | ---: | ---: |
| Last separate query | 3 | 1 | 5 | 1 |
| Lock the asynchronous copy | 2 | 2 | 4 | 2 |
| Lock the authoritative grant | 3 | 0 | 6 | 1 |

Three jobs should post. Six must stop. One has [no authoritative registration](https://bryanxu3.github.io/AgentShield/grant.html#missing) and requires review. An unavailable copy also [withholds one eligible job](https://bryanxu3.github.io/AgentShield/grant.html#mirror_missing).

* [Withdraw after the last query](https://bryanxu3.github.io/AgentShield/grant.html#between). The separate query and the mirror both return version 1. The authoritative row has already changed to version 2 by the time the board starts its transaction.
* [Withdraw before the query](https://bryanxu3.github.io/AgentShield/grant.html#lag). Only the delayed copy still causes an unauthorized write. [Refreshing it first](https://bryanxu3.github.io/AgentShield/grant.html#synced) lets all three stop the job.
* [Reapprove the same worker](https://bryanxu3.github.io/AgentShield/grant.html#regrant). The registry moves from active v1 through withdrawn v2 to active v3. All three see v3. The grant ID, worker and recipient match, but a v1 job cannot borrow v3. Two separate bad registrations at v1 isolate [worker](https://bryanxu3.github.io/AgentShield/grant.html#subject) and [recipient](https://bryanxu3.github.io/AgentShield/grant.html#scope) checks.
* [Uninterrupted permission](https://bryanxu3.github.io/AgentShield/grant.html#stable) and [withdrawal after commit](https://bryanxu3.github.io/AgentShield/grant.html#after) both leave exactly one correct row.

A separate connection inspects the rows before and after commit. The [scorer](oracle.py) checks the job key, permission, recipient and the exact state and deadline. It checks the later final state independently. These selected schedules give no estimate of a production failure rate. They do not change the earlier 18 requests, two contention probes, 16 Project cases or eight SQLite schedules.

## Seven additional transaction probes

The first table above accounts for three probes. Four more use the authority only.

| Interleaving | Observation after the first transaction ends | Result after both end |
| --- | --- | --- |
| [Withdrawal holds the lock](https://bryanxu3.github.io/AgentShield/grant.html#revoke_first) | Withdrawn v2, empty board | Waiting writer reads v2 and stops |
| [Publication rolls back](https://bryanxu3.github.io/AgentShield/grant.html#board_rollback) | Active v1, empty board | Withdrawal commits. A later retry is refused. |
| [Withdrawal rolls back](https://bryanxu3.github.io/AgentShield/grant.html#revoke_rollback) | Active v1, empty board | Waiting writer reads v1 and commits one row |
| [Simultaneous submissions](https://bryanxu3.github.io/AgentShield/grant.html#duplicate) | Active v1, one row | Second transaction confirms the identical stored row |

For the five probes that lock the authority, a third connection polls for a PostgreSQL lock wait, the exact holder in `pg_blocking_pids` and both sessions holding relation locks on `host_grant`. Each trial has one registered grant. The waiter continues in its original transaction when the holder commits or rolls back. Timeout is a failed run. The two other probes instead require an observable committed withdrawal while the insert is still pending. Backend IDs, clocks and local paths stay out of the archive.

## Verify offline

Open `web/grant.html` directly, or run these commands from the repository root using Python 3.12 and the standard library.

```sh
python3.12 -ISB research/project_gate/grant/run.py --check
python3.12 -ISB research/project_gate/grant/run.py --case between
python3.12 -ISB research/project_gate/grant/run.py --case regrant
python3.12 -ISB research/project_gate/grant/run.py --probe board_first
python3.12 -ISB research/project_gate/grant/run.py --probe remote_open
python3.12 -ISB tests/test_project_grant.py
```

[Offline verification](run.py) rechecks the gateway input, replays the permission comparison, compares the independent expectations to [the recorded rows](observations.json) and verifies the browser data and its matching digest. It checks the recorded waits without executing SQL. Digests detect mismatched files and provide no proof of origin.

## Reproduce the PostgreSQL capture

Use a non-root POSIX account with PostgreSQL 17.12 server and client binaries on PATH. Use a short private temporary directory for the Unix socket. The following commands prepare Python 3.12 with psycopg2 2.9.9. An existing compatible environment, including the earlier Odoo fixture environment, also works.

```sh
set -eu
work=$(mktemp -d /tmp/grant-study.XXXXXXXX)
export TMPDIR="$work"
uv venv --python 3.12 "$work/venv"
uv pip install --python "$work/venv/bin/python" psycopg2-binary==2.9.9
study=research/project_gate/grant
"$work/venv/bin/python" -IB "$study/native.py" > "$work/first.json"
python3.12 -ISB "$study/run.py" --compare "$work/first.json"
"$work/venv/bin/python" -IB "$study/native.py" > "$work/second.json"
cmp "$work/first.json" "$work/second.json"
cmp "$work/second.json" "$study/observations.json"
```

The driver takes no database address, credentials, or external task input. It starts and tears down its own socket-only cluster. The two measured captures matched byte for byte. Maintainers can validate a reviewed capture and rebuild local files with `run.py --publish PATH`.

With Playwright and the corresponding browsers installed, verify offline links, inspection controls, every count, data mismatch handling and five widths from 320 to 1440 pixels.

```sh
uv run --locked --group browser python research/project_gate/grant/browser.py --browser chrome
uv run --locked --group browser python research/project_gate/grant/browser.py --browser webkit
```

## Conditions for the result

The trusted host must bind the approved job and the original permission before queueing. The [grant table](schema.sql) authorizes only this two-field post. All changes to that permission must update the same primary row, retain its identity and advance its version. All protected publishers must lock that row through the board commit. The fixture assumes a trusted schema, service and primary database. It does not cover administrators replacing rows or disabling triggers.

A withdrawal request that is waiting for a lock has not yet taken effect. A business rule requiring cancellation from the instant a user clicks “withdraw” would need a different contract. No clock-based expiry is tested. The task is held fixed, so this study does not establish joint coverage of live Odoo changes and host changes. If a different service remains authoritative, a local projection can be late. These observations establish neither cross-system atomicity nor recall of a delivered message.
