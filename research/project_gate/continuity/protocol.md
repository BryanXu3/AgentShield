# Protocol · Can a worker lose and regain a task without reviving a queued request?

One ordinary Odoo Project user, A, queues a two-field shift summary. B can edit
the shared inspection task. Each schedule has its own synthetic task, its own
watch and its own board key. Install the experimental watch before the first
read. The original project and A's assignment must persist throughout the
request. Cancellation ends it even if someone reopens the task. Adding B is
allowed. A new deadline can be used only if the gateway read and authorized
it. A separate host grant must still exist at insertion. Judge the persisted
state and UTC deadline, with **one row at most per request**.

Use the same ordinary XML-RPC reads and host gate for all three policies.

1. Write the last approved projection to a local test board.
2. Also require a continuous, complete event sequence at a SQLite board. Replay
   the earlier receiver algorithm with a synthetic eligibility bit for membership,
   project and cancellation. Number each change in that bit. There is no
   independent authority for its announced head. Drop or delay events only in
   this simulated stream. Unrelated deadline changes do not change the bit.
3. Lock a watch in the same PostgreSQL database as the task. Trigger updates
   record relevant changes and remember the first interruption. Verify the
   registered binding, current scope and exact two-field projection. Insert only
   that projection. Keep the lock through commit. Unavailable evidence requires
   review. A repeated submission after a lost acknowledgement must leave one row.
   Read back through a different connection.

[Predictions](oracle.py) are separate from the [schedule driver](study.py).
The scorer uses the inspector's observations and board rows. No policy receives
the inspector's eligibility labels. Measure current, stale, unauthorized, stopped
and held for review separately. Report lost legitimate completions and residual
failures. Keep the original 16 Project and eight SQLite trials separate.

Run two additional lock-order probes on separate tasks outside those counts.
An uncommitted ordinary ORM reassignment must block a competing publisher.
An uncommitted board write must block a competing reassignment. Require a
PostgreSQL lock timeout in both directions, roll the blocked transaction back,
commit the winner and retry the loser on a fresh transaction. A subsequent
withdrawal cannot recall a previously committed row.

This measures a custom, co-located recipient. There is no native Odoo
continuity guarantee, no remote delivery and no shared commit with the
in-memory host grant. A grant revoked after the last host check is a negative
control for that boundary.
