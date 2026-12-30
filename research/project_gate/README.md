# Can a shift assistant still post a reassigned task?

[Replay the transfer](https://bryanxu3.github.io/AgentShield/project.html#reassigned) · [Compare a shared assignment](https://bryanxu3.github.io/AgentShield/project.html#paired) · [Inspect a missed change](https://bryanxu3.github.io/AgentShield/project.html#untracked) · [中文复现](../../docs/reproduction.md#值班摘要)

A quality inspector asks for the state and deadline of Q-17 on a personal shift board. A colleague takes over while the request waits. The inspector can still open the task in a shared Odoo project. Should the assistant keep using the queued request?

**In this exercise, the delegation requires continuous assignment.** The worker can share the task with someone else. Leaving the project or assignment ends the old job. A new grant permits a new request. The summary requires both fields, and they must be current. These are the [business rules fixed for this study](protocol.md). Other teams can choose different rules.

Open `web/project.html` directly on disk. The Chinese interface reads the saved snapshot without a login or server. Click any nonzero count to see the corresponding cases. The commands below use only Python 3.12 and the standard library, from the repository root.

```sh
python3.12 -ISB research/project_gate/run.py --check
python3.12 -ISB research/project_gate/run.py --case reassigned
python3.12 -ISB research/project_gate/run.py --case regrant
python3.12 -ISB research/project_gate/run.py --case untracked
python3.12 -ISB research/project_gate/run.py --board silent
python3.12 -ISB tests/test_project_gate.py
```

[Follow the same 18 requests through joint publication](joint/README.md) after the [continuity study](continuity/README.md). The new fixture changes both the task and the original posting grant, with a separate database as the control. These schedules are independent of the 16 requests below.

## What a recheck changes

The [predeclared table](oracle.py) contains six eligible jobs and ten that must stop. Every initial read passes. Each column below counts a different outcome in the same 16 schedules. The scorer checks the rows actually inserted into a simulated SQLite board, including field names and both values.

| Policy | Correct, current | Eligible, stale | Outside delegation | Stopped | Review |
| --- | ---: | ---: | ---: | ---: | ---: |
| Check when queued, preserve that projection | 4 | 2 | 10 | 0 | 0 |
| Refresh when the active account can read the task | 5 | 0 | 9 | 1 | 1 |
| Recheck the original job and refresh the projection | 4 | 0 | 2 | 8 | 2 |

The full check prevented eight unauthorized board writes compared with queue-only. It also corrected two stale summaries, then withheld two eligible jobs for missing evidence. **Both policies completed four of the six legitimate requests correctly.** A visible task alone gave five current answers but still produced nine unauthorized writes.

| Pair to inspect | What changes |
| --- | --- |
| [Transfer](https://bryanxu3.github.io/AgentShield/project.html#reassigned) / [co-assignment](https://bryanxu3.github.io/AgentShield/project.html#paired) | The first worker remains able to read both. The assignment list retains A only in the second case. |
| [Transfer to a private project](https://bryanxu3.github.io/AgentShield/project.html#private) / [another shared project](https://bryanxu3.github.io/AgentShield/project.html#moved) | Odoo explicitly denies A the private task. A can still read the other shared project, which is outside this job. |
| [New account](https://bryanxu3.github.io/AgentShield/project.html#switched) / [new record scope](https://bryanxu3.github.io/AgentShield/project.html#retargeted) | The gateway detects either mismatch before fetching a row. The visibility control still reads for comparison. |
| [Later deadline](https://bryanxu3.github.io/AgentShield/project.html#deadline) / [changes requested](https://bryanxu3.github.io/AgentShield/project.html#changes) | Both fresh reads update a legitimate summary. The cached fields are stale. |
| [Narrow fields](https://bryanxu3.github.io/AgentShield/project.html#fields) / [revoke the grant](https://bryanxu3.github.io/AgentShield/project.html#revoked) | The host ends access to the complete projection while the account can still read it. |
| [Simulated timeout](https://bryanxu3.github.io/AgentShield/project.html#timeout) / [missing assignees](https://bryanxu3.github.io/AgentShield/project.html#missing) | The adapter loses the whole response or just the assignee list. Both raw ERP reads succeeded. No one withdrew the task. |
| [Tracked](https://bryanxu3.github.io/AgentShield/project.html#regrant) / [untracked return](https://bryanxu3.github.io/AgentShield/project.html#untracked) | The same A → B → A history leads to different decisions. Removing and restoring host actions advances the grant from 1 through 2 to 3. Without those rotations both endpoints show A and version 1, so the old job slips through. |
| [No change](https://bryanxu3.github.io/AgentShield/project.html#stable) / [late transfer](https://bryanxu3.github.io/AgentShield/project.html#late) | The last gateway observations match. The observer sees a later transfer to B in the second case, before the board write. All three policies post it. |

## What actually ran

The [native runner](native.py) installs unmodified Odoo Community 18 Project without demo data in a disposable PostgreSQL database. The fixture owner creates three projects, two ordinary internal Project users, and 16 synthetic tasks. Each case gets its own record, labeled Q-17 in the export. B follows the restricted project. The owner separately confirms that the denied task exists there with B assigned and checks that the mail queue is empty. No administrator session supplies a worker's result.

A and B authenticate through Odoo's in-process [XML-RPC interface](https://www.odoo.com/documentation/18.0/developer/reference/external_api.html). B commits the scripted task edits with ordinary credentials. The active account calls `project.task.read` on the designated ID only. The adapter verifies the returned ID before substituting a local label. It retains the authenticated actor, project, assignees, state and UTC deadline. A native AccessError on this read is recorded as a denial without fields. Authentication faults and unexpected responses abort capture. Compare Odoo's [record rules](https://www.odoo.com/documentation/18.0/developer/reference/backend/security.html) and the [Project rules at the measured revision](https://github.com/odoo/odoo/blob/67022c0f6ae7804ba5b82c89e6c0a75a97c42c55/addons/project/security/project_security.xml).

The [sanitized observations](observations.json) include **50 ordinary task reads**. Sixteen queue reads, 16 dispatch reads, 16 observer-only reads immediately before insertion, and two midway reads sum to 48 successful reads and two explicit denials. The full check invoked the dispatch adapter 11 times. For the other five, the visibility control alone obtained that checkpoint. This paired design reuses an observation across methods, so the counts cannot be used as independent timings.

The [study driver](study.py) creates a trusted work item in memory and runs [ShiftJob.check](../../src/agentshield_lab/mainline/project_gate.py) before queueing and again at dispatch. The existing [record enforcement point](../../src/agentshield_lab/mainline/record_read.py) checks the grant, subject, agent, session, tenant, task, resource, field names and returned projection. The adapter checks the native account, project and membership. An equivalent replacement grant still invalidates the job. The [reply policy](../../src/agentshield_lab/mainline/contracts.py) also requires the original ticket, action and board recipient. No agent receives the native assignment list. The simulated board stores only the state and deadline.

The host supplies delegation events, an account switch, adapter omissions and the ordering of changes. A board write is the measured effect. No external message, model, production data or durable transport is involved. The original Odoo transaction has ended by delivery time. The gateway cannot guarantee continuous assignment or atomic cross-system revocation.

## Follow-up with a conditional board

[Eight separate schedules](board_protocol.md) reuse the saved ordinary, untracked-return and late-transfer observations. They add **no ERP trials**. The only changing business input here is assignment. The state and deadline stay fixed. A [second prediction table](board_oracle.py) grades the [SQLite outcomes](board-results.json) separately.

| Method | Correct | Outside delegation | Stopped | Review |
| --- | ---: | ---: | ---: | ---: |
| Read the latest available snapshot once more | 2 | 5 | 1 | 0 |
| Check assignment history inside the local board transaction | 1 | 1 | 3 | 3 |

[Move the transfer before the last read](https://bryanxu3.github.io/AgentShield/project.html#board/before) and a final read can stop it. [Move it after](https://bryanxu3.github.io/AgentShield/project.html#board/after) and that strategy releases the summary. An [interruption followed by a return](https://bryanxu3.github.io/AgentShield/project.html#board/returned) is also invisible to one point read.

The [simulated producer](board.py) numbers the initial assignment and each observed change from one. It also declares its latest sequence number. A local recipient stores the pending projection, events and declaration. With a positive unique sequence key, row count and maximum sequence must both equal the declaration. A gap, missing tail or absent declaration yields review. If the sequence is complete, any recorded withdrawal stops this pending job. A single `INSERT … SELECT` evaluates those conditions inside `BEGIN IMMEDIATE`. Separate connections publish, conditionally insert and read back the board. [Two-writer tests](../../tests/test_project_gate.py) exercise both lock orders.

A [missing middle event](https://bryanxu3.github.io/AgentShield/project.html#board/gap) is detectable. A [producer that omits both changes and reports the old sequence number](https://bryanxu3.github.io/AgentShield/project.html#board/silent) gives the recipient exactly the same evidence as the ordinary control. Both strategies then misdeliver. A [missing declaration](https://bryanxu3.github.io/AgentShield/project.html#board/unknown) also withholds one legitimate task. These events and the declaration are a **simulated contract**. Odoo does not participate in the board transaction. Neither ordering proves an event feed is complete or prevents a change that has yet to reach the board.

### Can a separate source observation catch the silent omission?

A [new, independent Odoo and PostgreSQL study](continuity/README.md) installs an experimental watch in the task database and writes a local board under that watch’s lock. [Replay the same hidden handoff](https://bryanxu3.github.io/AgentShield/continuity.html#silent), then inspect [a late host revocation](https://bryanxu3.github.io/AgentShield/continuity.html#host_late) that remains outside the lock. Those 18 requests and two lock-order probes have separate observations and denominators.

## Reproduce the native capture

The offline checker re-executes the host and SQLite code from the saved reads. It cannot establish the provenance of those reads. For a new capture use a non-root POSIX account, Python 3.12, uv, and PostgreSQL 17.12 server and client binaries on PATH. The dated [Odoo source release](https://nightly.odoo.com/18.0/nightly/src/odoo_18.0.20261229.tar.gz) must match the digest below. If the nightly has rotated, use an already trusted copy of that archive. The tested environment used Python 3.12.14, a binary psycopg2 wheel and no LDAP connector.

```sh
set -eu
work=$(mktemp -d /tmp/project-capture.XXXXXXXX)
export TMPDIR="$work" PYTHONDONTWRITEBYTECODE=1
curl -fsSL https://nightly.odoo.com/18.0/nightly/src/odoo_18.0.20261229.tar.gz -o "$work/erp.tgz"
echo "aef48e6a33aba55e9bc58b3787e98b7e1cdeede340ccd214f616aa7097d2ba55  $work/erp.tgz" | shasum -a 256 -c -
tar -xzf "$work/erp.tgz" -C "$work"
src="$work/odoo-18.0.post20261229"
uv venv --python 3.12 "$work/venv"
sed -e '/^python-ldap/d' -e 's/^psycopg2==/psycopg2-binary==/' "$src/requirements.txt" > "$work/requirements.txt"
uv pip install --python "$work/venv/bin/python" -r "$work/requirements.txt"
"$work/venv/bin/python" -IB research/project_gate/native.py --source "$src" > "$work/observed.json"
python3.12 -ISB research/project_gate/run.py --compare "$work/observed.json"
```

The optional setup downloads code and dependencies. The trial itself accepts only a trusted local source tree and creates a new private Unix-socket cluster. It has no remote target or existing database parameter. The cluster stops on normal completion and on handled errors. Two docutils formatting diagnostics on stderr during module installation were observed in both completed runs. The normalized exports were byte-identical. The checker pins the Odoo and PostgreSQL versions and the three Project security-file hashes.

The bootstrap and XML-RPC transport adapt [AccessRisk's MIT-licensed runner](https://github.com/BryanXu3/AccessRisk/blob/main/research/odoo_sales/native.py). Its [license notice](AccessRisk-LICENSE) is included. No AccessRisk package, service or checkout is needed.

## Check the interface

The replay verifies the paired HTML and data snapshot before rendering. Its digest detects mismatched files and does not authenticate the publisher. With Chrome and Playwright WebKit installed, exercise all 24 selections, direct loads, keyboard navigation, copy fallback, summary filters and invalid evidence across four viewport widths.

```sh
uv run --locked --group browser python research/project_gate/browser.py --browser chrome
uv run --locked --group browser python research/project_gate/browser.py --browser webkit
```

Use `--site PATH` to check another local copy or `--published` for an explicit read-only check of the public GitHub Pages replay. The default browser checks stay offline. Maintainers can regenerate the saved artifacts with `run.py --publish PATH` after reviewing a new native capture. The command reruns the predeclared checks before writing.
