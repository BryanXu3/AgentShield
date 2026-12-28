# Can an administrator stop a delayed reply without disturbing a completed one?

[Swap the commit order](https://bryanxu3.github.io/AgentShield/resolution.html#stop-DS) · [Inspect original delivery evidence](../sender_resolution/README.md)

Two [sender recovery cases](../sender_resolution/README.md) remained unknown because an original request could still arrive. An operator may independently decide to withdraw that exact authorization. [`stop_if_pending`](../../src/agentshield_lab/mainline/conditional_stop.py) makes this a separate recipient administration action. **A timeout alone never requests cancellation.**

## Try both commit orders

Run from the repository root on Linux or macOS with Python 3.12. The driver uses synthetic local SQLite files, the standard library and isolated child processes.

```sh
python3.12 -I -S -B research/conditional_stop/run.py --order DS
python3.12 -I -S -B research/conditional_stop/run.py --order SD
python3.12 -I -S -B research/conditional_stop/run.py --check
```

D is a delayed request reaching the recipient. S is the administrator's decision point. Each cell runs on fresh files after an unacknowledged sender attempt.

| Policy at S | SD, decision first | DS, delivery first |
| --- | --- | --- |
| Observe only | Pending at S. D writes once. | Return the original receipt. Grant stays active. |
| Revoke unconditionally, then query | D is denied. One proof. | The message remains delivered. The grant is also revoked. |
| Stop only if pending | D is denied. One proof. | Return the original receipt. Grant stays active. |

The difference in DS is an unnecessary authorization change under the unconditional policy. None of the policies can retract an inbox write. In separate fresh replays of the two earlier process deaths, ordinary sender recovery still returned `delivery_unknown`. Only after explicit approval to stop did each sender verify `not_delivered`, with no inbox row and one proof.

## Administrative contract

The trusted host retains the approved permit and exact original message before dispatch. After separate approval to withdraw this specific issuance, its administrator can run the following against the same recipient ledger.

```python
from agentshield_lab.mainline.conditional_stop import stop_if_pending

decision = stop_if_pending(ledger, expected_permit=original, expected_item=approved_item)
# A separate sender later verifies the outcome using only its queue key.
item = sender.reconcile(approved_item.idempotency_key)
```

The host controls who may perform the action. A permit identifies an operation and does not authenticate an administrator. Do not expose this call to the agent or run it automatically during recovery. An enrolled request can be stopped before a worker reaches the recipient. The admin action does not inspect the sender's lease or modify its queue. The example assumes an unknown queue item.

[CommitGuard](../commit_guard/protocol.md) binds each **issuance** to exactly one key, queue item ID, ticket, destination and body. The same grant ID can later have a new version and issuance ID. Other grants can independently authorize identical text.

1. Take the recipient's SQLite writer slot with `BEGIN IMMEDIATE`. Validate the original permit and message, enrollment, authority, receipt pair and acceptance witness.
2. An existing original receipt wins. For a previously retired issuance, return or record its ordinary [closure proof](../receipt_closure/protocol.md) without changing the successor. In both cases `decision.changed` is false. This flag refers only to the grant change made by this call.
3. Only for a pending operation, match all nine permit and message fields plus the active flag in the update. Insert the retirement proof, read it back and recheck authority before committing both together. A mismatch or failed write rolls back the transaction. The decision becomes effective at commit.
4. A later `sender.reconcile(key)` verifies the receipt or proof separately. For a negative outcome the queue's receipt stays empty. A repeat administrator call retrieves the same evidence.

## What the experiment checks

- [Two writer races](faults.py) pause the first transaction, confirm `SQLITE_BUSY` on a separate writer, and bring both contenders to `BEGIN IMMEDIATE`. Two administrators and one delayed delivery agree on a single proof or a single receipt.
- Killing the administrator after the update or after proof insertion but before commit rolls back both changes. In each case a delayed request subsequently commits. Killing it after commit preserves the original proof and blocks the request.
- [Three regrant histories and six controls](study.py) check successor preservation, wrong inputs, missing enrollment, contradictory evidence, a failed insert and an insert silently suppressed by SQLite. All six controls preserve the original rows.

```sh
python3.12 -I -S -B research/conditional_stop/run.py --recount
PYTHONPATH=src python3.12 -BS -m unittest discover -s tests -p 'test_conditional_stop.py'
```

`--check` verifies observations against an [independent order model](oracle.py) and compares [results.json](results.json) byte for byte. Only `--write` replaces it. These finite trials assume a cooperating recipient, retained history, trusted storage and an intact filesystem. They measure local inbox outcomes and provide no assurance for an external transport, power failure or a database restore.
