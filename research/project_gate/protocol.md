# Project shift board protocol

Freeze the [case table](oracle.py) before running the ERP. The question is whether
an already queued shift summary for worker A can still be put on A’s local board.
It must describe Q-17 in the lab, contain **only** the current state and deadline,
and depend on the same authenticated worker and continuous task delegation.
Co-assignment is valid. Leaving the project or assignment, even temporarily,
ends this job. A later grant authorizes a new job. The state and deadline
are live facts, so refresh them when an authorized read changes.

The native controls are a shared project, a second shared project and a
followers-only project. Use synthetic internal Project users A and B.
Read with ordinary credentials at queue time, immediately before dispatch
and just before the synthetic board write. Also read during both return trips.
The observer must retain a denied read without fabricating assignment fields.
A setup owner verifies the private fixture independently. No search for other
records, remote service, email, model call or product modification is needed.

Compare three policies against the same checkpoints. Queue-only keeps the first
projection. Visibility refreshes the two business fields if the current account
can read the row. Full review also checks the original job, user, project,
assignee, fields, recipient and grant generation. Missing evidence is a review,
explicit loss of permission is a stop. A timeout discards the whole successful
native response. A partial adapter omits the assignee evidence alone. Both are
injected after capture and count as legitimate business tasks.

Predeclare two counterexamples. A → B → A is visible at the intermediate
observer checkpoint but can't be inferred from the endpoints if the host
didn't rotate its grant. A → B after the last read also invalidates a decision
already made. The observer knows about both, the methods don't. No policy
shares a transaction with Odoo or the board.

Count one effect per method per case, using the board contents. **Current**
means an eligible job with both current values, **stale** means an eligible
job with old values, and **wrong** means a write outside authority or with
the wrong projection. **Stop** and **review** require zero rows. Keep all five
outcomes separate. Counts describe the selected cases only.
