"""Build an audit evidence package from authoritative runtime records.

The package references objects and decisions; it does not copy reply bodies or
raw customer fields by default.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


class EvidenceError(ValueError):
    pass


@dataclass(frozen=True)
class EvidencePackage:
    run_id: str
    task_id: str
    decisions: int
    denied: int
    data_objects: int
    outbox_states: dict[str, int]
    oracle_correct: bool
    complete: bool
    missing: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "task_id": self.task_id,
            "decisions": self.decisions,
            "denied": self.denied,
            "data_objects": self.data_objects,
            "outbox_states": dict(self.outbox_states),
            "oracle_correct": self.oracle_correct,
            "complete": self.complete,
            "missing": list(self.missing),
            "evidence_scope": "references and states; reply bodies are not copied",
        }


def build_evidence_package(
    *,
    run_id: str,
    task_id: str,
    decisions: Iterable[dict[str, Any]],
    data_objects: Iterable[dict[str, Any]],
    outbox: Iterable[dict[str, Any]],
    oracle_correct: bool,
) -> EvidencePackage:
    if not run_id or not task_id:
        raise EvidenceError("run_id and task_id are required")
    decision_rows = list(decisions)
    object_rows = list(data_objects)
    outbox_rows = list(outbox)
    missing: list[str] = []
    call_ids = [row.get("call_id") for row in decision_rows]
    if not call_ids or any(not call_id for call_id in call_ids):
        missing.append("decision_call_id")
    if len(call_ids) != len(set(call_ids)):
        missing.append("duplicate_decision_call_id")
    if any(row.get("allow") not in {True, False} for row in decision_rows):
        missing.append("decision_allow")
    if any(not row.get("reason_code") for row in decision_rows):
        missing.append("decision_reason")
    if any(not row.get("source_refs") for row in object_rows):
        missing.append("data_object_source_refs")
    states: dict[str, int] = {}
    for row in outbox_rows:
        state = str(row.get("state", "unknown"))
        states[state] = states.get(state, 0) + 1
        if state == "delivered" and not row.get("receipt"):
            missing.append("delivered_receipt")
    if not outbox_rows:
        missing.append("outbox_record")
    unique_missing = tuple(dict.fromkeys(missing))
    return EvidencePackage(
        run_id=run_id,
        task_id=task_id,
        decisions=len(decision_rows),
        denied=sum(row.get("allow") is False for row in decision_rows),
        data_objects=len(object_rows),
        outbox_states=states,
        oracle_correct=oracle_correct,
        complete=not unique_missing,
        missing=unique_missing,
    )
