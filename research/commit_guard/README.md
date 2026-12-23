# Can an approved reply still be stopped?

A support agent queues a reply to ticket T-104. The worker rechecks permission and starts delivery. An administrator revokes the grant, then approves exactly the same text again. Should the recipient store the request already in flight?

**The old request belongs to the first grant.** A recipient that checks only the current on/off bit accepts it under the new one. [CommitGuard](../../src/agentshield_lab/mainline/commit_guard.py) checks the original issuance and exact message while it holds the SQLite writer slot. The local inbox write and its receipt commit together.

This is an opt-in receiver for [DurableOutbox](../../src/agentshield_lab/mainline/durable_outbox.py). The experiment uses synthetic data and a cooperating SQLite recipient. The existing console and other receivers keep their own behavior.

## Run the counterexample

From the repository root on Linux or macOS, use Python 3.12 and the standard library.

```sh
python3.12 -BS research/commit_guard/run.py --order PRGC
python3.12 -BS research/commit_guard/run.py --check
```

The first command runs four policies against the same sequence. The second runs all schedules, kills 18 isolated child processes at controlled boundaries, runs a concurrent retry test, checks each observation against a separate model and compares the output byte for byte with [results.json](results.json). All databases live in temporary directories. No credentials, server or package installation are needed.

| Event | What happens in PRGC |
| --- | --- |
| P | The sender has already rechecked version 1. A recipient with a separate preflight reads version 1. |
| R | Revocation commits. |
| G | The authority reissues the same permission as version 2, with a new issuance ID. |
| C | The original request reaches the inbox write. Only the version-bound transaction refuses it. |

Try `--order PRC` to isolate revocation after preflight. Try `--order RGPC` to see how a check of the active bit accepts an obsolete request even when the regrant precedes preflight. In `--order PCRG` delivery wins the race. A later revocation leaves that original receipt valid.

## Which orders allow a stale write?

[orders.py](orders.py) holds the worker just after its final sender check. Barriers then interleave the recipient's two ordered steps `PC` with no policy change, `R` or `RG`. There are 1 + 3 + 6 legal orders. The worker and authority use separate SQLite connections. P is a synchronization point for policies that skip preflight. C is the opportunity to write, including the case where an earlier check refused the operation.

| Policy | Unauthorized writes in 7 forbidden orders | Delivered in 3 permitted orders | Rejections | Queue still unknown |
| --- | ---: | ---: | ---: | ---: |
| Sender check and existing LocalReceiver | 7 | 3 | 0 | 0 |
| Recipient checks the version at P | 3 | 3 | 4 | 4 |
| Recipient checks the active bit inside C | 3 | 3 | 4 | 4 |
| CommitGuard checks the issuance and values inside C | 0 | 3 | 7 | 7 |

The two middle rows share only one failing order. Preflight misses `PRC`, `PRCG` and `PRGC`. The active-bit check misses `RGPC`, `RPGC` and `PRGC`. All policies deliver the allowed orders `PC`, `PCR` and `PCRG` exactly once. These counts describe this finite model. They give no estimate of how frequently any order occurs in use.

[The observer](trials.py) records the authority at insertion in the same transaction, then reads committed rows from a fresh connection. For LocalReceiver, the row containing the accepted payload and receipt is the local effect. For CommitGuard, the inbox row is the effect. The `bound` flag requires the stored values and the authority’s issuance ID to match the original request. A later revocation cannot turn a valid historical delivery into a violation.

The last two columns answer different questions. A receiver can explicitly refuse the write. DurableOutbox conservatively treats **any** exception during delivery as `delivery_unknown` because a transport can fail after commit. An empty receipt lookup leaves that state unchanged.

## What survives a process death?

[recovery.py](recovery.py) spawns a sender, waits for a pipe notification at the requested boundary, sends it SIGKILL and waits for process exit. It reopens both databases, reloads the original permit from disk and advances the queue's lease recovery clock. Before attempting recovery it keeps the original grant, revokes it, or revokes and reissues it.

| Stop point | Separate append and receipt transactions | CommitGuard transaction |
| --- | --- | --- |
| `after_effect`, before receipt insertion | One committed append, no receipt | Neither row survives |
| `before_commit`, just after receipt insertion | One committed append, no receipt | Neither row survives |
| `after_commit`, before the sender receives the acknowledgement | Both rows survive | Both rows survive |

Each of the nine stop point and grant combinations runs once per storage design. The lookup-only result is the first reconciliation of the guarded database, observed before an explicit retry. It shares the same nine executions as CommitGuard.

| Recovery choice | Missed delivery in 3 unchanged grants | Extra writes in 9 cases | Effect with no receipt after recovery | Queue still unknown |
| --- | ---: | ---: | ---: | ---: |
| Stop after guarded receipt lookup | 2 | 0 | 0 | 6 |
| Retry a separate append and receipt | 0 | 2 | 4 | 4 |
| Retry the original operation through CommitGuard | 0 | 0 | 0 | 4 |

For example, after `after_effect` with an unchanged grant, the split receiver restarts with one append and no receipt. Replaying produces **two appends and one receipt**. The queue reports success. The guarded receiver restarts with neither row and finishes with one of each.

The four unknown guarded cases are the two pre-commit stops crossed with revocation or reissue. Their obsolete retries were rejected and no inbox rows survived. All three post-commit stops recover the original receipt without replay, including after revocation. A synthetic process kill tests crash recovery on a functioning filesystem. It does not simulate storage loss or a power cut.

## Independently check the evidence

- [contention.py](contention.py) releases two legitimate retries and four altered requests at one barrier. The changed ticket, recipient, body and queue item ID are each rejected. Both legitimate callers obtain the same receipt. A successor grant cannot inherit it.
- [oracle.py](oracle.py) lists the order domain independently of the shuffle generator, models the expected writes and surviving rows, checks exact fields and types, then recounts every summary. The snapshot excludes random IDs, timestamps and machine paths.
- [The tests](../../tests/test_commit_guard.py) also hold open a real writer transaction, check that another connection encounters SQLite contention, inject receipt failures and verify that incorrect or incomplete evidence fails validation.

```sh
python3.12 -BS research/commit_guard/run.py --recount
PYTHONPATH=src python3.12 -BS -m unittest discover -s tests -p 'test_commit_guard.py'
```

`--recount` checks the saved observations without running the workers. Only `--write` regenerates the snapshot. See [the protocol and integration example](protocol.md) for the trust boundary, commit point and retry conditions.

## Related questions

[Zanzibar](https://www.usenix.org/conference/atc19/presentation/pang) asks how
authorization decisions respect changes to policies and objects across a
distributed system. This experiment deliberately uses a single local
transaction boundary. The counterexample survives even with a fresh read
of the active flag because the approval itself has changed.

[Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)
discusses how a service recognizes repeated intent. Here the same message key
can recover its completed receipt only when tenant, original issuance and
message all match. A later grant does not establish that match.

[Explore the schedules](https://bryanxu3.github.io/BryanXu3/?lang=en#commit) · [中文交互实验](https://bryanxu3.github.io/BryanXu3/?lang=zh#commit)
