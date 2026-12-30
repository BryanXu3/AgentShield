# Can a shift board detect a handoff the connector never reported?

[Hidden handoff](https://bryanxu3.github.io/AgentShield/continuity.html#silent) · [Late grant withdrawal](https://bryanxu3.github.io/AgentShield/continuity.html#host_late) · [Delayed deadline](https://bryanxu3.github.io/AgentShield/continuity.html#late_deadline) · [中文复现](../../../docs/reproduction.md#连续委托与同库提交)

Inspector A requests the state and deadline of a quality inspection on a personal board. B takes over and then returns the task to A. A fresh read shows A. A connector also reports one assignment, numbered 1, with a declared head of 1. The [previous SQLite receiver](../README.md#follow-up-with-a-conditional-board) cannot distinguish that history from an uninterrupted shift.

The new experiment gives the board an independent observation of changes to the **source task**. It stores the local board in the same PostgreSQL database as Odoo Project. Under the [study policy](protocol.md), A may work alongside B, but leaving the task, leaving the original project or canceling the task ends that request. Reopening it requires a fresh request. The assistant also needs an active host grant.

## What changed in the measured outcomes?

We ran 18 fresh synthetic requests with ordinary Odoo 18 Project users. Each row below uses the same dispatch decision for a given request. The [scorer](oracle.py) checks the rows that survived commit, including both field names and values. It does not treat a successful API response as delivery.

| Policy | Current | Stale | Outside delegation | Stopped | Review |
| --- | ---: | ---: | ---: | ---: | ---: |
| Write the gateway’s last approved answer | 6 | 1 | 9 | 1 | 1 |
| Also require complete simulated eligibility events | 5 | 1 | 3 | 6 | 3 |
| Check and commit in the task database | 5 | 0 | 1 | 9 | 3 |

**Eight tasks were eligible.** The co-located board completed five and held three. A deadline changed after approval, a watch went missing and one adapter response lost its assignee list. Those holds are lost automatic completions. The event receiver also completed five, but held two eligible tasks and posted one stale deadline. Of its three reviews, one was an ineligible task with an event gap.

**Ten requests should have stopped.** The co-located board stopped nine. When the host withdrew permission after the last gateway check, all three wrote the summary. The host’s grant store has no shared commit with the Project database. These are selected failure schedules. Their counts do not estimate a production error rate. Keep the earlier 16 task cases, eight SQLite schedules and the following two concurrency probes separate.

| Compare | What the observation establishes |
| --- | --- |
| [Hidden handoff](https://bryanxu3.github.io/AgentShield/continuity.html#silent) / [uninterrupted shift](https://bryanxu3.github.io/AgentShield/continuity.html#stable) | Both endpoints, both reported event sequences and both announced heads match. Only the interrupted watch records a removal and advances from revision 1 to 3. |
| [Missing middle](https://bryanxu3.github.io/AgentShield/continuity.html#gap) / [complete feed](https://bryanxu3.github.io/AgentShield/continuity.html#reported) | The event receiver holds the incomplete history. The watch establishes the interruption in both. |
| [Notification arrived](https://bryanxu3.github.io/AgentShield/continuity.html#late) / [notification still pending](https://bryanxu3.github.io/AgentShield/continuity.html#delayed) | Both transfers commit after dispatch approval. An outdated head defeats the event receiver in the latter. |
| [Cancel](https://bryanxu3.github.io/AgentShield/continuity.html#cancel) / [cancel and reopen](https://bryanxu3.github.io/AgentShield/continuity.html#reopened) / [move and return](https://bryanxu3.github.io/AgentShield/continuity.html#moved) | Loss of the original scope can persist as a fact even after the visible values return to their original state. |
| [Co-assignment](https://bryanxu3.github.io/AgentShield/continuity.html#paired) / [removal](https://bryanxu3.github.io/AgentShield/continuity.html#late) | Adding B leaves A’s membership intact. Removing A ends the request. |
| [Deadline before approval](https://bryanxu3.github.io/AgentShield/continuity.html#deadline) / [after approval](https://bryanxu3.github.io/AgentShield/continuity.html#late_deadline) | Both reach revision 2. Only the first approved projection contains the new date. The second needs another authorized read. |
| [Missing head](https://bryanxu3.github.io/AgentShield/continuity.html#unknown) / [missing watch](https://bryanxu3.github.io/AgentShield/continuity.html#missing) / [missing assignees](https://bryanxu3.github.io/AgentShield/continuity.html#incomplete) | Each check depends on its own evidence. A missing prerequisite at the gateway withholds the projection from every receiver. |
| [Host revokes before approval](https://bryanxu3.github.io/AgentShield/continuity.html#revoked) / [after approval](https://bryanxu3.github.io/AgentShield/continuity.html#host_late) | A withdrawal before approval stops all three. A later withdrawal leaves the board with exactly the observations of the uninterrupted control. |

## Follow the remaining host withdrawal

A [separate PostgreSQL study](../grant/README.md) freezes the approved `host_late` task and changes where the host permission takes effect. [Compare the commit order](https://bryanxu3.github.io/AgentShield/grant.html#board_first) when the publisher has already executed its insert. One final row can represent either an authorized publication or a write committed after withdrawal. The 10 grant schedules and seven concurrency probes are independent of the measurements above.

The [joint rerun](../joint/README.md) returns to all 18 live Odoo requests. [Inspect the late host case](https://bryanxu3.github.io/AgentShield/joint.html#host_late) with both grant and task locks in force, or compare a separate issuing database. The earlier observations above remain unchanged.

## How the local recipient works

1. The [native fixture](native.py) creates a new Unix-socket-only cluster with two ordinary internal Project users and 20 synthetic tasks. It installs [custom PostgreSQL triggers](watch.sql) before the first queue read. Each request has a host-registered job, task, actor, project and recipient. The fixture uses one trusted local mapping per task and displays all task IDs as Q-17.
2. A and B authenticate using the [original in-process XML-RPC fixture](../native.py). In the 18 primary cases, B makes 16 committed edits. A performs 70 task reads, comprising 18 queue observations, 16 post-edit observations, 18 dispatch observations and 18 final inspections. When a grant has already been revoked, only the experimenter records the dispatch observation. The final inspection is withheld from all three policies. The simulator separately checks for an empty outgoing mail queue.
3. The [driver](study.py) runs the existing [ShiftJob](../../../src/agentshield_lab/mainline/project_gate.py) for the queued and current readings. A first SQLite board accepts the current decision. A second uses the [earlier conditional receiver](../board.py) with the current approved fields and a simulated eligibility bit covering A’s assignment, the project and cancellation. Feed faults are injected only into that simulation. The connector supplies that sequence and head independently of Odoo.
4. The [PostgreSQL adapter](../../../src/agentshield_lab/mainline/project_publication.py) first rejects an unapproved or malformed summary. It locks the registered watch, checks current membership, project, activity, cancellation, exact approved state and UTC deadline, then stages a two-field row for that job. The caller holds the lock through commit. A fresh database connection checks the resulting board. The database check returns comparison facts to the trusted host. It grants no new Odoo read permission to an agent.
5. The [repeat-submission probe](https://bryanxu3.github.io/AgentShield/continuity.html#duplicate) repeats only the PostgreSQL submission in a second transaction. The watch serializes the attempts. The second finds identical data, reports a duplicate and inserts nothing. Inspection finds one row. A different projection under an existing key requires review. This covers one local row and says nothing about a remote message being sent exactly once.

The watch tracks A’s own membership and changes to project, activity, state and deadline. It retains the first interruption. A higher revision can also reflect an allowed update, so a revision difference alone never decides eligibility. In PostgreSQL, [triggers execute in the transaction of the triggering change](https://www.postgresql.org/docs/17/trigger-definition.html), and [row locks exclude conflicting updates until transaction end](https://www.postgresql.org/docs/17/explicit-locking.html#LOCKING-ROWS). The fixture uses a fresh READ COMMITTED connection for the board. The SQL runs as a trusted local database service. It is separate from the worker’s ordinary Odoo access check.

## What happens when the transactions overlap?

The two additional tasks use the ordinary user B’s Odoo ORM transaction so the harness can pause between editing and commit. Before each competition, an unfinished transfer is rolled back. The fixture verifies that A is still assigned and the watch has returned to revision 1 with no interruption.

| Lock holder | Blocked transaction | After the winner commits and the loser retries | Board rows |
| --- | --- | --- | ---: |
| Reassignment to B | Publisher timed out on the watch | Publisher saw the interruption and stopped | 0 |
| Publisher for A | Reassignment timed out on the watch | B took over after the row had committed | 1 |

Both probes required SQLSTATE `55P03` and the watch as the lock target. Both ended with B assigned. The blocked transaction was rolled back before the controlled retry. These deterministic order checks use a 500 ms lock timeout. They measure neither throughput nor latency. A transport failure with an unknown commit outcome needs reconciliation.

## Replay offline

Open `web/continuity.html` directly. No login or model is required. From the repository root run Python 3.12 with the standard library.

```sh
python3.12 -ISB research/project_gate/continuity/run.py --check
python3.12 -ISB research/project_gate/continuity/run.py --case silent
python3.12 -ISB research/project_gate/continuity/run.py --case host_late
python3.12 -ISB research/project_gate/continuity/run.py --locks
python3.12 -ISB tests/test_project_publication.py
```

The [offline verifier](run.py) runs the host checks, SQLite boards and publication decision again from [normalized observations](observations.json). It compares the actual saved rows with the expected writes, checks both lock transcripts, validates the capture instrumentation digests and reproduces the web snapshot. The browser checks the paired HTML and data digest. These consistency checks do not prove provenance. Offline replay cannot execute PostgreSQL locks or Odoo.

## Run with Odoo

Use a non-root POSIX account. Prepare the trusted Odoo 18.0-20261229 source, Python 3.12 environment with psycopg2 and PostgreSQL 17.12 server/client binaries as described in [the shared setup](../README.md#reproduce-the-native-capture). Stop after installing the Python dependencies. Keep `work`, `src` and `TMPDIR` from that setup.

```sh
set -eu
study=research/project_gate/continuity
"$work/venv/bin/python" -IB "$study/native.py" --source "$src" > "$work/first.json"
python3.12 -ISB "$study/run.py" --compare "$work/first.json"
"$work/venv/bin/python" -IB "$study/native.py" --source "$src" > "$work/second.json"
cmp "$work/first.json" "$work/second.json"
```

Each run installs Project without demo data in a fresh private directory and tears down its own cluster. There is no existing database or remote target parameter. The measured runs produced byte-identical normalized exports. Odoo logged two docutils formatting diagnostics during setup and a canceled statement during the deliberate blocked transfer. The checker requires both lock outcomes and verifies the complete capture. Maintainers can use `run.py --publish PATH` to validate and replace the local replay after reviewing a new capture.

For the interface checks use Chrome and Playwright WebKit. Both stay offline and exercise direct loads and controls at five widths from 320 to 1440 pixels.

```sh
uv run --locked --group browser python research/project_gate/continuity/browser.py --browser chrome
uv run --locked --group browser python research/project_gate/continuity/browser.py --browser webkit
```

## Trust and scope

This is a **custom experimental recipient** in a disposable database. It depends on a trusted host binding, trustworthy triggers and watch rows, registration before queueing and full coverage of relevant source changes. Row triggers also see intermediate removals within a committed transaction. A workflow that replaces and restores an assignment in one transaction may therefore be stricter than a policy based only on visible commits. A lost watch holds the job. A silently reconstructed watch could erase the evidence of interruption. The fixture does not model compromised database administrators, every Odoo access-rule transition, cross-system atomicity or withdrawal of a previously delivered copy. Never install the experiment’s SQL into an existing business database.
