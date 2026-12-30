# Can a board commit safely while both the task and the grant change?

[Replay the late withdrawal](https://bryanxu3.github.io/AgentShield/joint.html#host_late) · [Follow three competing transactions](https://bryanxu3.github.io/AgentShield/joint.html#transfer_first) · [Inspect a read after withdrawal](https://bryanxu3.github.io/AgentShield/joint.html#after_decision) · [中文复现](../../../docs/reproduction.md#工单与授权联合提交)

A asks an assistant to post the state and deadline of inspection Q-17 to A’s personal board. A must remain assigned and the **original posting permission** must still hold when that row commits. In the [earlier Odoo experiment](../continuity/README.md), the task stayed unchanged as the host withdrew permission. A post slipped through. The [next experiment](../grant/README.md) studied the grant alone, with the task held fixed.

Here we ran **all 18 original requests again** on a fresh Odoo 18 Project installation. We also created 14 separate tasks for transaction ordering and recovery, and seven for a different, read-on-demand contract. The 39 synthetic tasks share a display alias, with distinct native IDs. No external system received a message.

## The one changed result

The earlier three policies reproduced their archived task reads, edits, simulated feeds, gateway decisions and stored rows for all 18 requests. The first line below is the earlier task-only board. Each new policy uses those same ordinary-account observations and an independent database-backed posting grant at the gateway.

| Board policy | Current | Stale | Outside delegation | Stopped | Review |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lock the task watch, keep the last gateway approval | 5 | 0 | 1 | 9 | 3 |
| Query a second database, then lock the task watch | 5 | 0 | 1 | 9 | 3 |
| Withhold otherwise valid posts without a common commit | 0 | 0 | 0 | 10 | 8 |
| Lock the issuing record and the task watch through one commit | 5 | 0 | 0 | 10 | 3 |

Only [withdrawal after approval](https://bryanxu3.github.io/AgentShield/joint.html#host_late) changed between the first and last rows. The host had committed withdrawal at version 2 before the publication transaction started. Both the old approval and the [completed query](https://bryanxu3.github.io/AgentShield/joint.html#host_late/query/3) still indicated permission. The local writer acquired the controlling record, read version 2 and stopped before consulting the task.

Eight requests qualified. Five succeeded, including a [deadline revised before approval](https://bryanxu3.github.io/AgentShield/joint.html#deadline) and a [duplicate submission](https://bryanxu3.github.io/AgentShield/joint.html#duplicate) that left one row. Three still required review because the [date changed after approval](https://bryanxu3.github.io/AgentShield/joint.html#late_deadline), a [watch was missing](https://bryanxu3.github.io/AgentShield/joint.html#missing) or the [adapter omitted the assignees](https://bryanxu3.github.io/AgentShield/joint.html#incomplete). An external-only host with the strict commit requirement loses all five automatic completions. These selected schedules cannot estimate an error rate.

## Which record controls publication?

1. The [fixture](native.py) starts a private Unix-socket-only PostgreSQL 17.12 cluster. It installs the [task watch](../continuity/watch.sql), registers each native task, responsible user, project and recipient before the first read, and creates two independent [posting registers](authority.sql). One lives in the Project database. The other lives in a **second database** in that cluster. Both receive the same lifecycle under separate transactions. Neither is a replica.
2. A distinct SQL account owns the grants. The board account can lock a permit through a restricted function and has no permission to update it. The approval binds the original grant ID and generation to the worker, assistant, tenant, session, project, logical task, purpose and board. The registration also binds the native task ID. All changes advance the version, including reapproval of the same worker.
3. Ordinary users A and B read and edit via the [in-process Odoo fixture](../native.py). The [study driver](study.py) requires identical dispatch decisions from the old in-memory host and both SQL-backed hosts. The inspector’s later read never supplies the candidate. A gateway refusal produces no summary.
4. The [local writer](board.py) locks the authoritative permission **before** the task watch. A fresh READ COMMITTED statement checks active membership, project, cancellation, the first interruption, the approved fields and any existing row. The caller keeps both locks until transaction end. A controlled Odoo change updates the watch in its own transaction. Withdrawal takes effect on commit, even when the request arrived earlier and had to wait.
5. A separate connection reads back the rows before and after commit. The [independent scorer](oracle.py) checks the job, grant, version, recipient, state, deadline and the inventory of all saved keys. The [offline replay](run.py) compares the original arms against their unchanged archive and re-executes the decisions. Hashes detect inconsistent files. They do not authenticate the source.

## Fourteen transaction and recovery probes

Compare [rollback of a reassignment](https://bryanxu3.github.io/AgentShield/joint.html#transfer_abort) with [a post open during withdrawal in the other database](https://bryanxu3.github.io/AgentShield/joint.html#split_open). Both end with A assigned, a withdrawn v2 permission and one summary. In the first, an observer saw the row under active v1. In the second, the observer saw withdrawn v2 **before** the summary became visible. Only the latter is a late post.

| Schedules | Observation |
| --- | --- |
| [Transfer wins](https://bryanxu3.github.io/AgentShield/joint.html#transfer_first), transfer rolls back, [deadline changes](https://bryanxu3.github.io/AgentShield/joint.html#deadline_first) | The writer holds the permit while waiting for an ordinary ORM edit to release the watch. Withdrawal waits for that writer. A completed transfer stops the post, rollback permits it and a revised deadline requires review. |
| [Post commits](https://bryanxu3.github.io/AgentShield/joint.html#post_first) or [rolls back](https://bryanxu3.github.io/AgentShield/joint.html#post_abort) | Both withdrawal and reassignment wait for the same writer. Only the commit leaves a row. Retrying after withdrawal adds nothing. |
| [Withdrawal commits](https://bryanxu3.github.io/AgentShield/joint.html#withdraw_first) or [rolls back](https://bryanxu3.github.io/AgentShield/joint.html#withdraw_abort) | The waiting writer sees withdrawn v2 or active v1, respectively. |
| [Two simultaneous submissions](https://bryanxu3.github.io/AgentShield/joint.html#concurrent) | The second checks the exact saved row after waiting and reports a duplicate. |
| [Timeout, host rollback](https://bryanxu3.github.io/AgentShield/joint.html#timeout_abort) or [timeout, host commit](https://bryanxu3.github.io/AgentShield/joint.html#timeout_commit) | Both first attempts hit the 750 ms lock budget and roll back with SQLSTATE 55P03. A fresh transaction saves one valid row only after host rollback. |
| [Reapproval](https://bryanxu3.github.io/AgentShield/joint.html#regrant), [lost acknowledgement](https://bryanxu3.github.io/AgentShield/joint.html#lost_ack), [same alias on another task](https://bryanxu3.github.io/AgentShield/joint.html#wrong_task) | Version 3 cannot revive a v1 request. A suppressed commit acknowledgement is reconciled by a read-only receipt query after withdrawal. A mismatched native task requires review even with identical visible values. |
| [Separate-database control](https://bryanxu3.github.io/AgentShield/joint.html#split_open) | The writer has executed INSERT. The issuer can still commit withdrawal before the board commits. |

The [harness](probes.py) observed 15 wait dependencies across ten of the probes. Each one requires a PostgreSQL lock wait, the exact blocking backend from `pg_blocking_pids` and granted relation locks on the expected table for both participants. The harness holds transactions at known boundaries while inspecting committed records. The two deliberate timeouts have separate rollback and retry observations. This measures ordering, with no throughput or latency claim.

## Seven read-on-demand controls

The queue has one column, a random handle. A trusted in-process mapping resolves it to the original request. Opening the handle requires authentication and a fresh ordinary-account check. The service locks the task watch and consults the separate issuer before returning fields. No post is inserted.

* [A normal retrieval](https://bryanxu3.github.io/AgentShield/joint.html#available) returned both fields.
* Withdrawal, reapproval, the wrong reader, a handoff and return, and a deadline change after reading all withheld the content.
* [Withdrawal after the last decision](https://bryanxu3.github.io/AgentShield/joint.html#after_decision) **still allowed the function to return the fields**. That response was authorized at the decision, already obsolete at return. A handle does not grant access, and a successful read does not count as automatic delivery.

## Verify offline

Open `web/joint.html` or use Python 3.12 from the repository root. These commands require only the standard library. They check [normalized observations](observations.json) and the browser snapshot without starting Odoo or PostgreSQL.

```sh
python3.12 -ISB research/project_gate/joint/run.py --check
python3.12 -ISB research/project_gate/joint/run.py --case host_late
python3.12 -ISB research/project_gate/joint/run.py --probe transfer_first
python3.12 -ISB research/project_gate/joint/run.py --probe split_open
python3.12 -ISB research/project_gate/joint/run.py --pull after_decision
python3.12 -ISB tests/test_project_joint.py
```

## Run the native capture

Use the [shared bootstrap](../README.md#reproduce-the-native-capture) with a non-root POSIX account, PostgreSQL 17.12 binaries and trusted Odoo 18.0-20261229 sources. Stop after installing the Python dependencies and keep `work`, `src` and `TMPDIR`. The runner accepts only that local source directory. It creates and tears down its own cluster.

```sh
set -eu
study=research/project_gate/joint
"$work/venv/bin/python" -IB "$study/native.py" --source "$src" > "$work/first.json"
python3.12 -ISB "$study/run.py" --compare "$work/first.json"
"$work/venv/bin/python" -IB "$study/native.py" --source "$src" > "$work/second.json"
cmp "$work/first.json" "$work/second.json"
cmp "$work/second.json" "$study/observations.json"
```

Both fresh captures matched byte for byte. Odoo logged two docutils formatting diagnostics during setup. After reviewing a new capture, maintainers can use `run.py --publish PATH` to rebuild the local artifacts. With Chrome and Playwright WebKit installed, check all views, keyboard navigation, exact step links, every count and invalid input at five widths from 320 to 1440 pixels.

```sh
uv run --locked --group browser python research/project_gate/joint/browser.py --browser chrome
uv run --locked --group browser python research/project_gate/joint/browser.py --browser webkit
```

## Trust and scope

This is a [controlled experiment](protocol.md) with a custom board and trusted publisher. The local guarantee requires the host to **issue and withdraw posting permission on the row the writer locks**. All protected writes must go through that writer. Its database role can insert board rows, so the fixture assumes the publisher follows the protocol. It trusts the watch triggers and registration, including uninterrupted capture of all relevant changes. This does not cover privileged database changes, every Odoo access-rule transition, natural expiry during publication, cancellation at click time, cross-database atomicity, a remote message service or recall of an already delivered copy. The acknowledgement loss is injected at the function boundary. The handle mapping is transient. Do not install this schema in an existing business database.
