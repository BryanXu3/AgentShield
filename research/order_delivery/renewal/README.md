# Can two identical replies share a receipt?

A support agent asks for the status of order E-17 twice. The answer is
“shipped” both times. A was approved under the original grant. After a stop,
B gets a separate approval for the same destination. The business requires
**one inbox entry for each independently authorized request**. A retry must
recover its own earlier receipt without writing another row.

The [cross-store experiment](../README.md) tracks one original packet. Its
[regrant control](https://bryanxu3.github.io/AgentShield/delivery.html#regrant/D)
checks whether that packet is still eligible. Here a second legitimate request
can be lost even when the first is correctly refused or already delivered.

## Two ways to lose B

1. [A was in flight at the stop](https://bryanxu3.github.io/AgentShield/renewal.html#pending/NAB).
   The renewal notice arrives, then A, then B. A receiver checking only
   whether the inbox is open accepts A. If it also treats matching bodies as
   duplicates, it gives A's receipt to B. Checking the original grant
   generation would have refused the first write of A.
2. [A was already delivered](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB).
   Waiting for the correct grant generation no longer helps. A's old row is
   legitimate. B still gets A's receipt under body-based deduplication.
   [Change only the deduplication rule](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB/epoch_operation/B).
   B receives a separate entry, and A's retry recovers its original receipt.

The visible answer, order, reader, shop and destination are held constant.
The trusted host approves two different operation IDs and binds each one to
its original grant generation. The [receiver](recipient.py) checks the
complete approved envelope before any lookup. Every method first returns an
existing receipt for an exact retry. For a new write the two factors are:

- **Eligibility.** Check whether receiving is enabled, or additionally
  require the original generation to match the current grant.
- **Deduplication.** Reuse a receipt for a matching body, or only recognize
  the exact operation. The body-based control deliberately models a system
  that mistakes two independent approvals for duplicate sends.

## Results

Each row covers the same 12 schedules. Each column counts affected schedules
once, even if the retry repeats the error. Columns overlap.

| Eligibility and deduplication | First write of retired A | B absent after both retries | A receipt belongs to the other request |
| --- | ---: | ---: | ---: |
| Enabled + body | 4 | 10 | 12 |
| Enabled + operation | 6 | 0 | 0 |
| Generation + body | 0 | 6 | 6 |
| Generation + operation | 0 | 0 | 0 |

Why does the first row have fewer retired writes than the second? In
[two orders where B wins](https://bryanxu3.github.io/AgentShield/renewal.html#pending/NBA/active_body/A)
with an empty inbox, the body match suppresses A by giving it B's receipt.
Counting only writes would hide that error. Only six schedules start with
no A, so those six are the opportunities for a retired first write. All
twelve schedules require B to obtain its own entry.

## Procedure and evidence

A host starts a fresh temporary SQLite file per trial. It can commit A
before stopping (**H**, posted), or leave A in flight (pending). Stop **S**
retires generation 1 and registers B's independently approved envelope in
the fixture. The new grant is still inactive at this receiver. The driver
permutes all six orders of **N** (enable generation 3), **A** and **B**,
then retries A and B once in that fixed order (**a**, **b**). A request
arriving before N with no prior receipt is refused. A later retry is a new
opportunity to write. See [B before its notice](https://bryanxu3.github.io/AgentShield/renewal.html#pending/BAN/epoch_operation/b).

The driver runs **48 trials with 312 checkpoints**. The [driver](run.py)
opens a separate read-only connection after each transaction, checks the
committed rows and resolves opaque receipt IDs against those rows. It
exports only operation aliases and outcomes. The UI exposes all five
post-stop steps per trial and includes the initial checkpoints in the raw
records. A separate [truth table](oracle.py) specifies every expected write,
receipt owner and refusal without importing the receiver. The
[tests](../../../tests/test_order_renewal.py) also exercise wrong envelopes,
write contention, invalid transitions, receipt mismatch and rollback.

This is a single trusted local recipient with retained history and
cooperating writers. It exercises real SQLite transactions and scheduled
calls. The host supplies the approvals. It does not rerun PostgreSQL,
authenticate a remote sender, model network transport, explore all retry
orders or establish distributed exactly-once delivery. Body-level grouping
could be a valid product choice for a single shared notification. Here the
explicit requirement is a separate fulfillment record per approval.

## Reproduce from the repository root

Python 3.12 and the standard library suffice. The first command regenerates
the observations and compares the [snapshot](results.json), browser payload
and embedded digest. The digest detects stale files without authenticating
their publisher.

```sh
python3.12 -ISB research/order_delivery/renewal/run.py --check
python3.12 -ISB research/order_delivery/renewal/run.py --case NAB
python3.12 -BS -m unittest discover -s tests -p test_order_renewal.py
```

Use `--write` only to refresh the exported files after reviewing a deliberate
change to the experiment and its independent expectations. The
[browser check](browser.py) needs Playwright with a matching local browser.
It verifies all 240 selectable observations at each of four widths, the
summary links, keyboard navigation and altered evidence.

```sh
uv run --locked --group browser python -IB research/order_delivery/renewal/browser.py --browser chrome
uv run --locked --group browser python -IB research/order_delivery/renewal/browser.py --browser webkit
```

## Cross-system receipt audit

The original receiver has a unique private UUID. A help desk or customer
system may expose only its own ticket sequence. The [audit fixture](audit.py)
adds a transactionally allocated number to each local inbox. The first
commit is number 1 everywhere. North's help desk has a claim for receipt 1.
Which system supplied the evidence, and can this reviewer still inspect it?

The driver runs three methods on the same quiescent inboxes, with fresh
reviewer grants for each method. The first compares operation and local
number. The second also checks the full approval and commit epoch. Both
controls intentionally ignore inspection permission. The third runs the
[host audit function](../../../src/agentshield_lab/mainline/receipt_audit.py).
An independent connection reads the physical scope and intended row count.
The driver checks that every database file remains byte-identical after
the three lookups or refusals.

| Fixture | Local IDs | Full binding | Full binding with inspection permission | Guarded lookups |
| --- | --- | --- | --- | ---: |
| [Different tenant](https://bryanxu3.github.io/AgentShield/renewal.html#audit/tenant) | Verified | Conflict | Conflict | 1 |
| [Different system](https://bryanxu3.github.io/AgentShield/renewal.html#audit/connector) | Verified | Conflict | Conflict | 1 |
| New B at generation 3 | Verified | Verified | Verified | 1 |
| [A arrived before the stop](https://bryanxu3.github.io/AgentShield/renewal.html#audit/historical) | Verified | Verified | Verified | 1 |
| [A first arrived at generation 3](https://bryanxu3.github.io/AgentShield/renewal.html#audit/retired) | Verified | Conflict | Conflict | 1 |
| Inspection permission revoked | Verified | Verified | Denied | 0 |
| Inspection permission rotated during lookup | Verified | Verified | Withheld | 1 |
| No matching row | No observation | No observation | No observation | 1 |
| Exclusive lock over a committed row | Unavailable | Unavailable | Unavailable | 1 |
| [South relabelled as North](https://bryanxu3.github.io/AgentShield/renewal.html#audit/relabel) | Verified | Verified | Verified in error | 1 |

The last case deliberately overrides the true origin with the requested
one. Compare `source` with `reported` in the [saved evidence](audit.json).
Even the guarded method accepts the wrong record. A connector can already
have read another tenant's data by the time a mismatch is found. Enforce
tenant isolation at the source and preserve the original provenance.
These ten cases exercise 13 temporary databases. They make no claim about
error rates, production integrations or network identity.

### Check the intended inbox independently

[Replay the same relabelling failure](https://bryanxu3.github.io/AgentShield/witness.html#relabel) with a host that keeps the incoming receipt separate from its read-only connection to North. The [follow-up study](../witness/README.md) also includes two indistinguishable local receipts and a negative control in which the host itself trusts a mislabelled copy.

### Using the read-only interface

The host retains the approved connector, tenant, inbox, operation, sender,
generation and SHA-256 digest of the exact approved body. It separately
retains the claimed local receipt ID. Bind a current `Grant` to the reviewer,
agent, task and session, with purpose `delivery_audit`, action
`inspect_receipt`, field `receipt_status` and resource
`receipt_resource(approval)`. The grant for sending cannot substitute for it.
A concrete [host and connector](audit.py) can be run from the repository root.

```sh
python3.12 -ISB research/order_delivery/renewal/audit.py --check
python3.12 -ISB research/order_delivery/renewal/audit.py --case relabel
PYTHONPATH=src python3.12 -BS -m unittest discover -s tests -p test_receipt_audit.py
```

To try one inspection interactively, start `PYTHONPATH=src python3.12 -BS`
from the repository root. Here the reviewer can first verify a real local
commit. Revoking only the inspection grant leaves the inbox intact.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from agentshield_lab.mainline.receipt_audit import audit_receipt
from research.order_delivery.renewal.audit import host, lookup_inbox, provision

with TemporaryDirectory() as directory:
    path = Path(directory) / "north.sqlite"
    provision(path, "desk", "north", "match", post=True)
    settings = host("B")

    def lookup(route):
        return lookup_inbox(path, route)

    assert audit_receipt(**settings, lookup=lookup) == "verified"
    settings["grants"].revoke(settings["grant_id"])
    assert audit_receipt(**settings, lookup=lookup) == "denied"
```

The callback receives only a frozen `ReceiptRoute`. It should use read-only
access, scope the query to the selected system, tenant, inbox and operation,
and return a tuple of up to two `CommittedReceipt` records. Return both
matches when there are duplicates. Never derive returned origin fields
from the request. The local adapter reads one system, tenant and inbox per
file. File selection stays with the host.

Only `verified` confirms the evidence. `conflict` and `ambiguous` require
review. `not_observed` and `unavailable` leave delivery unresolved.
`denied` stops before lookup and `authorization_changed` suppresses the
outcome after lookup. The two authorization reads depend on a trusted
versioned store. They cannot detect a change restored to the same version
between checks or guarantee atomicity with later disclosure. No result
authorizes retry, cancellation or a ticket update. The exported observations
include synthetic ground truth that the status-only interface never returns.

The [independent table](oracle.py) checks all three outcomes, physical rows,
reported origin and permission versions. The [browser replay](browser.py)
also covers all ten audit routes at each of the four widths above. The new
snapshot has its own digest, so a damaged audit file leaves the earlier
renewal routes usable.
