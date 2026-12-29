# After an order enters the queue, when does revocation stop delivery?

[Replay a late notification](https://bryanxu3.github.io/AgentShield/delivery.html#PRDFA/D) · [Compare a stale grant after confirmation](https://bryanxu3.github.io/AgentShield/delivery.html#old_grant/D/ack)

An order status passed the read policy and entered the private PostgreSQL queue.
The worker checked again and released the original request. The administrator
then revoked the reader's role. **A separate SQLite recipient still committed
the message.** An independent login got SQLSTATE `42501` at that point.

Moving the role change after a verified stop acknowledgement avoided that
ordering in this experiment. It also left the role usable while the recipient
was unreachable. Whether that trade is acceptable depends on what the
administrator was promised.

The [two-request follow-up](renewal/README.md) adds a fresh approval for
the same order after the stop. [Inspect the receipt that went to the wrong
request](https://bryanxu3.github.io/AgentShield/renewal.html#posted/NAB)
even though both replies had identical contents.

## Follow one request

The [earlier admission study](../../examples/record_read/postgres/handoff/)
ends at the queue commit. [CommitGuard](../commit_guard/) puts the recipient's
own permit and inbox under one SQLite writer. This experiment keeps the
**actual database role** in PostgreSQL and the recipient's **copy of the
decision** in a different store. The recipient cannot include the database
role change in its commit.

| Point in `PRDFA` | Immediate revocation and ordered notifications | Stop the recipient before revoking the role |
| --- | --- | --- |
| Q · admitted | Original version, empty inbox | Same |
| P · preflight | Login reads one row. Packet released. | Same |
| R · administrative request | Role revoked, stop notification pending | Request recorded, further dispatches suspended, role still usable |
| D · original packet arrives | One new row. Login gets `42501`. | One new row. Login can still read. |
| F · recipient commits the stop | Original permit retired | Original permit retired |
| A · source records confirmation | The earlier row remains | Role revoked now. The earlier row remains. |

Move F just before D in [PRFDA](https://bryanxu3.github.io/AgentShield/delivery.html#PRFDA/D).
Both receivers now refuse the original packet. The sender-only control
still writes. The order of the two **recipient commits** matters even
though the same sender recheck succeeded.

## Three possible promises

Each policy runs all ten interleavings preserving P before D and R before F
before A. Each begins after Q with a fresh queue operation and a new recipient
file. D is a scheduled opportunity. If P withholds the packet, D is skipped.
F and A are inert checkpoints in the sender-only control.

The table counts **first inbox writes per ten complete orders**, using each
candidate boundary separately. The columns overlap. A lookup or duplicate
that returns an earlier receipt never counts as another delivery.

| Policy | Visible | After request R | After PostgreSQL REVOKE | After confirmed stop A | Login still reads at R |
| --- | ---: | ---: | ---: | ---: | ---: |
| Recheck only | 4 | 3 | 3 | No confirmation | 0 |
| Apply each notification on arrival | 2 | 1 | 1 | 0 | 0 |
| Advance only to a higher epoch | 2 | 1 | 1 | 0 | 0 |
| Higher epoch and stop before revoking | 2 | 1 | 0 | 0 | 10 |

- **From the request.** Even the last policy misses this promise in
  [PRDFA](https://bryanxu3.github.io/AgentShield/delivery.html#PRDFA/D/request).
  A packet already in flight wins before F.
- **From the actual role change.** The first three policies revoke at R.
  Nine D slots follow that change, but only three carry a packet. The last
  policy revokes at A. Four D slots follow the change and only **one** carries
  a packet. Comparing only the packets that actually arrive after revocation
  gives 3/3, 1/3, 1/3 and 0/1 first writes. The last policy changes the
  revocation time and therefore the set of opportunities.
- **From confirmed stop.** The three notification policies have no late
  writes in the ten ordered schedules. That result alone misses a defect.
  In [old_grant](https://bryanxu3.github.io/AgentShield/delivery.html#old_grant/O/ack),
  a delayed copy of the original enrollment rolls the arrival-order control
  back to epoch 1 **after A**. D then writes once. Both monotonic receivers
  keep epoch 2 and refuse D.

These are schedule counts, with no claim about their relative frequency.
The [13 controls](results.json) below are excluded from the table.

## Failures, retries and availability

| Control | What the independent readers found |
| --- | --- |
| `steady` | All four deliver the authorized packet once. |
| `partition`, `suspended` | The notification path makes no progress. When P precedes R, all four write. When R precedes P, none sends. In both cases the last policy leaves the database role usable and the request pending. |
| `old_grant`, `reordered` | Old grant O can undo a confirmed stop in the arrival-order control. After regrant G and receipt of its notice N, delayed stop L and old grant O move that control from 3 to 2 to 1. Both monotonic receivers stay at 3. |
| `regrant` | The login reads again at epoch 3. A duplicate acknowledgement J of the earlier stop preserves that successor role. All three notified recipients still reject the packet issued under epoch 1. Only the sender-only control inserts. |
| `seal_before`, `seal_after` | At B the worker exits before committing the stop. At C it exits just after commit. D inserts in the first case. All three notified recipients refuse D in the second. Replaying the durable stop event applies it or recovers its matching acknowledgement. |
| `wrong_ack` | Z substitutes the old enrollment's event. All three notification policies refuse to record it as a stop confirmation. Only a matching A completes the last policy's role change. |
| `delivery_before`, `delivery_after` | The worker exits just before delivery commits (U) or just after (V). Both leave the sender at `unknown`. At I a missing receipt leaves the first unresolved. The second recovers its original receipt. A delayed copy D adds no second row. The coordinator deliberately keeps the earlier unknown open if the copy returns only a refusal. |
| `duplicate` | D inserts before R. T reloads and submits the same original packet after A. All four return the original receipt and retain one row. |
| `untracked` | K directly revokes the database role, skipping the control protocol. The actual login loses access while the companion epoch stays at 1. All four accept the in-flight packet. |

The two stop interruptions run only on the three notified policies. The
two delivery interruptions run on all four. These **14 abrupt worker exits**
are part of the controls. The interrupted workers use `os._exit` at a
specified boundary. The coordinator stays alive. No recovery decision uses
the observer's privileged view.

## What the implementation trusts

1. [The source](source.py) uses the pinned AccessRisk fixture, the existing
   `RecordSelection` and `RecordReadPEP`, and the real
   [versioned admission transaction](../../examples/record_read/postgres/handoff/admission.py).
   An [additional trigger](schema.sql) binds the operation ID and original
   revision and epoch to that queue commit. The read grant stays active.
   The trusted fixture host separately approves one fixed synthetic inbox.
   The read grant alone supplies no delivery permission.
2. The host enrolls a digest of the exact operation before Q. The message
   stays in the private queue until P releases it. The binding includes
   the shop, reader, destination, order, region, status, revision, epoch and
   operation ID. Epoch 1 is the original issuance, 2 retires it and 3 is a
   different issuance. Enrollment and queue admission have separate commits.
   Failure between them is outside the schedule domain.
3. R commits the stop intent in PostgreSQL. In the immediate policies the
   cooperating owner's role change and companion epoch advance commit with
   it. For the last policy they commit with A instead. The source correlates
   the acknowledgement with the original operation and event. The event
   identity detects a mix-up. It cannot authenticate a sender.
4. [Each recipient invocation](receiver.py) runs in a fresh local process
   with one request over a pipe. The stop takes effect on SQLite commit.
   The first visible effect is a single inbox row with its receipt, also on
   SQLite commit. Both paths acquire `BEGIN IMMEDIATE`. Existing receipts
   are checked before current eligibility so an exact duplicate can recover
   historical evidence without another write.
5. [The driver](run.py) controls the order without timing sleeps. Seven
   distinct PostgreSQL sessions separate administration, initial read, live
   recheck, queue write, relay, observation and reader audit. Setup checks
   column privileges. The reader cannot read or insert queue rows. The relay
   cannot select order columns, edit the original epoch or insert notifications
   in the source log. After each event the observer checks the committed queue
   and source, performs an actual reader query and opens the SQLite file
   independently. It also compares
   exact private packet and receipt values. The 92 trials yield 580 recorded
   checkpoints, with random identifiers and payloads omitted.

**Visibility means a committed inbox row.** The trusted recipient process
already handles the plaintext packet before deciding whether to store it.
This experiment does not protect that packet from the recipient process.

This is one trusted host, one role path, one operation per trial and two
local stores. The host controls files, clocks and the private pipes. Same-user
processes have no OS isolation. The protocol assumes cooperating writers,
retained history and unique identities. The schedules simulate delay by
withholding calls. They make no claims about network transport, power loss,
restores, arbitrary SQL, dispatch during a preflight, human receipt or
production performance. A missed acknowledgement can delay the last
policy's role change indefinitely.

## Reproduce from the repository root

Python 3.12 and the standard library suffice for the offline checks.

```sh
python3.12 -ISB research/order_delivery/oracle.py
python3.12 -BS -m unittest discover -s tests -p test_order_delivery.py
```

[The independent oracle](oracle.py) lists the order domain and expected
first writes separately from the shuffle generator. It checks every point,
recounts the ten ordered schedules per policy and verifies the static export.
[The tests](../../tests/test_order_delivery.py) change every observation,
check busy writers and rollback, and restart recipient processes on both
sides of real commits. The browser digest catches accidental mismatches
between local assets. It supplies no signature or trust in the host.

For a fresh database replay use an unprivileged macOS or Linux account,
trusted PostgreSQL **17.12** binaries and Python 3.12 with
`psycopg[binary]==3.3.11`. Set `PG17_BIN` to the binary directory and
`ACCESSRISK` to a trusted AccessRisk checkout at
`ef9aa18102eacc161b5ec6c1a802a1d6a646172b`. The
[fixture loader](../../examples/record_read/postgres/fixture.py) checks
17 pinned files first. The runner creates a disposable PostgreSQL cluster
on a private Unix socket with TCP disabled. It accepts no DSN or existing
inbox path.

```sh
python3.12 -IB research/order_delivery/run.py \
  --accessrisk "$ACCESSRISK" --postgres-bin "$PG17_BIN" --case PRDFA
python3.12 -IB research/order_delivery/run.py \
  --accessrisk "$ACCESSRISK" --postgres-bin "$PG17_BIN" --check
```

Replace `PRDFA` with any order or control name. The full check compares
the regenerated [snapshot](results.json) byte for byte. Without either
option the runner prints the validated observations. After a reviewed
snapshot change, `oracle.py --write-web` refreshes the local data and
digest. [The browser test](browser.py) requires Playwright and a matching
browser. It checks every point at four widths, the three boundaries, links,
keyboard navigation and missing or changed evidence.

```sh
uv run --locked --group browser python -IB research/order_delivery/browser.py --browser chrome
uv run --locked --group browser python -IB research/order_delivery/browser.py --browser webkit
```
