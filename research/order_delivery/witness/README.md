# Did the approved inbox commit this reply?

Open `web/witness.html` from the checkout or [start with the relabelled receipt](https://bryanxu3.github.io/AgentShield/witness.html#relabel). The interface is in Chinese. [中文复现说明](../../../docs/reproduction.md#直查收件箱)

A support agent sent “shipped” for order E-17. North expects a record of operation B. South also has a B and numbers its first receipt 1. In the [earlier audit](../renewal/README.md#cross-system-receipt-audit), a connector copied the requested tenant onto South's receipt. Even the method checking the entire approval and the reviewer's permission reported success.

The [host review](../../../src/agentshield_lab/mainline/receipt_witness.py) answers two separate questions.

1. Does the retained receipt agree with the original approval? Check the envelope locally. Compare its local number with the recipient's number when a valid commit is available.
2. Did the registered inbox commit that approved operation? Select the database from the host's original approval, then look up the operation without using any field from the receipt.

This separation matters when a receipt disappears after commit. A connector can return no record while North still has B. A missing receipt gives the agent no reason to submit B again. The review has no send capability and makes no changes to an outbox or ticket.

## Read the evidence

The [driver](run.py) runs the previous permission-aware audit and the new review against the same fixtures with fresh, equivalent inspection grants. The observer separately inventories the intended North file. A record in the table gives the operation and its local number. A was approved at generation 1 and B at generation 3.

| Case | North inventory | Previous audit | Retained claim | Registered inbox |
| --- | --- | --- | --- | --- |
| [South labelled North](https://bryanxu3.github.io/AgentShield/witness.html#relabel) | Empty | Verified | Consistent | No observation |
| [South labelled North, both have B](https://bryanxu3.github.io/AgentShield/witness.html#twins) | B 1 | Verified | Consistent | Committed |
| [South labelled North, A took 1](https://bryanxu3.github.io/AgentShield/witness.html#renumber) | A 1, B 2 | Verified | Wrong number | Committed |
| [South reported honestly](https://bryanxu3.github.io/AgentShield/witness.html#foreign) | B 1 | Conflict | Conflict | Committed |
| [Ordinary commit](https://bryanxu3.github.io/AgentShield/witness.html#match) | B 1 | Verified | Consistent | Committed |
| [ACK lost](https://bryanxu3.github.io/AgentShield/witness.html#lost) | B 1 | No observation | Missing | Committed |
| [Both empty](https://bryanxu3.github.io/AgentShield/witness.html#empty) | Empty | No observation | Missing | No observation |
| [Exclusive lock](https://bryanxu3.github.io/AgentShield/witness.html#locked) | B 1 | Verified | Consistent | Unavailable |
| [Inspection revoked before review](https://bryanxu3.github.io/AgentShield/witness.html#revoked) | B 1 | Denied | Withheld | Denied |
| [Permission rotated before release](https://bryanxu3.github.io/AgentShield/witness.html#rotated) | B 1 | Withheld | Withheld | Withheld |
| [A committed before the stop](https://bryanxu3.github.io/AgentShield/witness.html#historical) | A 1 | Verified | Consistent | Committed |
| [A first committed at generation 3](https://bryanxu3.github.io/AgentShield/witness.html#retired) | A 1 | Conflict | Conflict | Conflict |
| [Hard link to reporting store](https://bryanxu3.github.io/AgentShield/witness.html#alias) | Empty | Verified | Consistent | Shared source |
| [Same administrative domain](https://bryanxu3.github.io/AgentShield/witness.html#domain) | Empty | Verified | Consistent | Shared source |
| [South copy registered by mistake](https://bryanxu3.github.io/AgentShield/witness.html#misroute) | Empty | Verified | Consistent | Conflict |
| [South copy also relabelled](https://bryanxu3.github.io/AgentShield/witness.html#shadow) | Empty | Verified | Consistent | **Committed in error** |

**Two limits are visible in the data.** Compare `twins` with `match`. Both return precisely the same statuses, even though the physical source of the receipt differs. The direct observation establishes a matching commit at the selected inbox. It cannot authenticate the receipt's origin. Compare `misroute` with `shadow`. Both registrations point to a copy of South. Only the latter copy also claims to be North. In that case even the direct observation gives a false confirmation.

## Run the study

From the repository root, Python 3.12 and the standard library suffice for the replay and the focused tests.

```sh
python3.12 -ISB research/order_delivery/witness/run.py --check
python3.12 -ISB research/order_delivery/witness/run.py --case relabel
python3.12 -ISB research/order_delivery/witness/run.py --case shadow
PYTHONPATH=src python3.12 -BS -m unittest discover -s tests -p test_receipt_witness.py
```

The case command provisions and checks only the selected scenario. The full check compares all records with the [independent expectations](oracle.py), [saved observations](results.json), [browser data](../../../web/witness-data.js) and the digest embedded in the HTML. Use `--write` to refresh those files only after reviewing any intentional change. The digest catches a mismatched snapshot. It does not authenticate its publisher.

The [browser checks](browser.py) use a local installation of Chrome or a matching Playwright WebKit browser. At each of four widths they exercise all 16 selections, reload all 16 deep links and test the old entry point, keyboard navigation, clipboard fallback, unknown routes and altered evidence. All page resources load from local files.

```sh
uv run --locked --group browser python -IB research/order_delivery/witness/browser.py --browser chrome
uv run --locked --group browser python -IB research/order_delivery/witness/browser.py --browser webkit
```

## Use the host interface

Launch `PYTHONPATH=src python3.12 -BS` from the repository root. This example uses isolated local stores in the [renewal recipient's schema](../renewal/recipient.py) with the [local sequence and origin tables](../renewal/audit.py). The host retains the original approval independently of any tool output. A separate inspection grant binds the reviewer, agent, task, session, tenant and approval resource.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from agentshield_lab.mainline.receipt_audit import CommittedReceipt
from agentshield_lab.mainline.receipt_witness import (
    InboxBinding,
    LocalStore,
    ReceiptReview,
    RecipientRegister,
)
from research.order_delivery.renewal import audit
from research.order_delivery.witness.run import provision

with TemporaryDirectory() as directory:
    north, reports, _ = provision(Path(directory), "relabel")
    settings = audit.host("B")
    settings.pop("receipt_id")  # Only the earlier audit needs a separate claimed number.
    approval = settings["approval"]
    register = RecipientRegister(
        InboxBinding(approval, LocalStore(reports, "reporting"), LocalStore(north, "recipient"))
    )
    claim = CommittedReceipt(approval, 3, "1")  # The connector's untrusted claim.
    assert register.review(**settings, claim=claim) == ReceiptReview("consistent", "not_observed")
    settings["grants"].revoke(settings["grant_id"])
    assert register.review(**settings, claim=claim) == ReceiptReview("withheld", "denied")
```

Register the stores before receiving a claim. Only trusted host code constructs this configuration. A tool supplies data through the host's retained `CommittedReceipt` or the host supplies `None` when the receipt is missing. The tool has no argument for a file, connector callback or administrative domain. The public result consists of two status strings. The file names, message, approval, grant details, provider errors, local number and the experimenter's inventory stay outside that result.

The review checks for the `delivery_audit` purpose, `inspect_receipt` action, `receipt_status` field and exact `receipt_resource(approval)`. It takes a second grant snapshot before returning. Prior denial prevents any inbox access. A changed or unavailable second snapshot masks both outcomes, including failed or empty reads.

For an authorized call, `claim` can be `consistent`, `conflict`, `invalid`, `missing` or `number_mismatch`. The number is checked against the inbox only after validating a commit. A consistent claim alone is insufficient. `target` reports one of the following outcomes.

| Target status | Meaning |
| --- | --- |
| `committed` | The selected inbox has a matching approval, body, origin, original generation and commit generation. |
| `conflict` or `ambiguous` | The evidence conflicts with the approval or several joined rows prevent a unique answer. |
| `not_observed` or `unavailable` | No matching operation was visible, or a reliable read failed. Delivery remains unresolved. |
| `unbound` or `shared_source` | No exact registration exists, or both stores share a known domain or file. No database is opened. |
| `denied` or `authorization_changed` | Inspection authority failed at entry or changed before disclosure. The claim status is `withheld`. |

## What the counts measure

Each case starts with a new North database and a separate connector projection. The projection is a local copy for ordinary North reports, an empty store for a lost acknowledgement, or a separately provisioned South store for the wrong-origin cases. The driver captures the incoming claim before either review. The original audit requests receipt 1 for the approved operation. The new review examines the claim already in hand. Both methods use the same permission schedule. When modelling rotation, the store changes version immediately before the second authorization read. In the lock case the experimenter observes North before taking the exclusive lock.

The previous audit made 15 connector lookups. The new review made **zero connector lookups and 13 read-only open attempts**, including the locked case. Three cases stopped before opening a database. The [tests](../../../tests/test_receipt_witness.py) trace a successful read and verify a single scoped SQL statement, a read-only connection and no send. The driver compares each fixture directory byte for byte before and after reconciliation. These counts exclude setup, incoming receipt generation, file metadata checks, authorization reads and independent observations. They do not estimate performance, incidence or a production error rate.

Each registered inbox represents one tenant and destination. The host pins the resolved path, device and inode at setup. It verifies the target's identity again before opening SQLite in read-only mode. The query starts at the file's own origin, restricts the join to the approved connector, tenant and operation, and limits the result to two rows. An empty matching inbox remains distinguishable from a wrong origin or missing metadata. The code reconstructs the approved envelope from the actual record, verifies the stored body and checks the observed commit generation.

The directory, files, approval archive, domain assignment and grant provider must be trustworthy. This model assumes stable files during inspection. It cannot defend against path substitution between checking and opening, hidden common control, a misleading copy, rollback or a corrupted trusted host. Grant snapshots cannot ensure atomic disclosure or detect changes restored to the same version between checks. These synthetic local observations say nothing about remote identities, client reads or exactly-once delivery.
