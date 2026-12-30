# Follow-up protocol for a single local board

Freeze [eight predictions](board_oracle.py) separately from the original 16.
Reuse only the sanitized observations from stable, untracked and late. There
are no new ERP trials here. State and deadline stay constant in all three.
The follow-up varies when a final read happens and which simulated assignment
events reach one local recipient. It tests assignment continuity alone.

* A final point read runs the gateway with the recorded user, project, assignees
  and fields. Select the last recorded row before a transfer if the transfer
  is scheduled after the read, otherwise select the last row. Insert a released
  projection in a separate local board.
* A conditional board starts with a pending, authorized two-field summary.
  Its synthetic producer numbers the initial assignment and each recorded
  assignment change, starting at one. The board requires a separate declaration
  of the last sequence number and every event up to that number. No withdrawal
  is allowed in this interval. Missing declarations or sequence gaps require
  review, including a missing tail. A false, low declaration paired with a
  silently incomplete history can still fool it.

Use distinct SQLite connections for event publication, conditional insertion
and readback. The authorization test and insertion share a write transaction.
In event-first schedules the events commit before the conditional statement.
Also exercise a blocked second writer and the opposite ordering in unit tests.
There is no atomic boundary with Odoo. The sequence and declaration are an
additional contract supplied by the experiment, never by the business oracle
or by an Odoo API. Do not infer their availability in a deployment.
