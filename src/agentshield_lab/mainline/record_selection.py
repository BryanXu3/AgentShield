"""Keep records inside a trusted loader while an application selects a slot.

Use RecordSelection as RecordReadPEP.fetch. Only the PEP's read method belongs
on the tool surface. A selector sees the count and order of opaque choices.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .record_read import RecordQuery, SourceRecord


class _Choice:
    __slots__ = ()

    def __repr__(self):
        return "<record choice>"


def _snapshot(row):
    if type(row) is not SourceRecord or type(row.fields) is not dict:
        raise ValueError("Missing source record")
    return SourceRecord(row.source, row.tenant_id, row.record_id, row.fields.copy())


@dataclass(frozen=True, slots=True, repr=False)
class RecordSelection:
    """A synchronous fetch adapter for small, host-authorized batches.

    The trusted loader supplies actual source records. The selector returns
    exactly one of the objects passed to it. Copies and prior choices have
    no standing. RecordReadPEP checks the selected record and current grant.
    """

    load: Callable[[RecordQuery], Iterable[SourceRecord]]
    choose: Callable[[tuple[object, ...]], object]

    def __call__(self, query: RecordQuery) -> SourceRecord:
        # Keep both tuples local, including during nested or simultaneous calls.
        rows = tuple(_snapshot(row) for row in self.load(query))
        if not rows:
            raise LookupError("No record choices")
        choices = tuple(_Choice() for _ in rows)
        selected = self.choose(choices)
        for choice, row in zip(choices, rows, strict=True):
            if selected is choice:
                return row
        raise LookupError("Expected a choice from this invocation")
