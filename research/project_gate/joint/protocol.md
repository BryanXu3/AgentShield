# One request, two changing records, one board commit

A shift assistant may post **state** and **UTC deadline** once to A’s personal board.
Start from all [18 schedules](../continuity/protocol.md), including the hidden handoff,
the withdrawal after dispatch and the duplicate. Keep the earlier captures unchanged.
Issue a distinct posting grant for each new request before the queue read. A must stay
on the original active, uncanceled task in its original project. The approved values must
still match. An interrupted delegation cannot resume under its old job key. A withdrawal
takes effect at its **commit**. A new approval advances the version. A grant absent from
the trusted register, an unanswered check or a changed projection cannot authorize a post.
There is no expiration transition during these schedules.

## Primary comparison

Use ordinary A and B accounts in a fresh Odoo 18 Project database. Repeat the original
gateway, SQLite event and task-watch boards. Compare all three arms and the normalized
reads, edits, feed faults and grant timing against the earlier observations. Give the new
paths the same authenticated reads and require identical dispatch decisions. Make each
SQL host the **source** of posting permission for its own path, including at the gateway.
The two hosts receive the same lifecycle in independent transactions. Neither mirrors
the other. The old in-memory store controls only the original three paths.

* **Separate query** reads the grant from a second database in the same private cluster,
  ends that transaction, then uses the answer in the Project transaction. The late
  withdrawal commits between them. This deliberately weak control still locks the task.
* **Hold for review** checks the separate source again and stops known violations. If
  the task and permit pass, it lacks a shared commit and withholds the body.
* **Joint commit** requires an authoritative posting grant in the Project database.
  Acquire that row, then the registered watch, check the current task and approved
  projection, and stage a new board row. Retain both locks until commit. The host changes
  the grant in place. The Odoo triggers update the watch in the task transaction.

Independently inspect the row key, grant, version, recipient and both values before and
after the publishing transaction. Count correct, stale and unauthorized stored rows,
stops and reviews. Of 18 jobs, eight qualify. Five should complete under joint commit.
Three legitimate jobs need review because a deadline changed, a watch is missing or
the adapter lost the assignee list. All ten ineligible requests should stop. The separate
query should preserve the late withdrawal error. Holding back all otherwise releasable
cross-database posts costs five automatic completions.

## Additional schedules, outside the 18

1. Open a publication and let both a revoker and a real ORM reassignment contend with it.
   Repeat with the publication rolling back. Reverse the order using a grant holder that
   commits or rolls back. Run two concurrent submissions of the same approval.
2. Hold the watch with an ordinary ORM edit. Require a writer waiting on that edit and
   a withdrawal waiting on the writer. Commit or roll back the edit. Repeat with a
   changed deadline. Observe the board and both eligibility records between commits.
3. In the other database allow withdrawal to commit while a board insert is invisible.
   Compare a local withdrawal followed by reapproval, a known lock timeout followed
   by a fresh transaction, a lost acknowledgement followed by read-only reconciliation,
   and a job misrouted to a different native task with an identical public alias.
4. Run a separate pull contract. An opaque reference conveys no authority. Only a fresh,
   authenticated request may retrieve the two fields. Recheck the original permission in
   the other database while holding the task watch. Test a healthy request, withdrawal,
   reapproval, a handoff and return, the wrong reader, a deadline updated after reading, and withdrawal **after** the final
   authorization decision. Record actual returned fields. Store no summary in this path.
   This contract protects the decision point only. Never count it as automatic delivery.

Use observed lock dependencies and independent committed snapshots, never a delay as
evidence of ordering. Fail on any unplanned timeout, unmatched receipt or extra row.
These are fixed synthetic schedules. They measure neither throughput nor field error rates.
