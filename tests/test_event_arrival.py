"""Check the arrival study against a fixed priority list and selected live SQLite runs."""

import json
from collections import Counter
from itertools import permutations

import pytest

from scripts import study_event_arrival as arrival


@pytest.fixture(scope="module")
def guard():
    return arrival.DataGuard()


def _reference(order, mask):
    seen, history = set(), set()
    batch, late, steps = "", 0, []
    for i, label in enumerate(order):
        late += label < max(seen, default="")
        seen.add(label)
        batch += label
        if i < 4 and not mask & (1 << i):
            continue
        current = next((c for c in ("CDE", "ADE", "ABE") if seen.issuperset(c)), "")
        added = current if current not in history else ""
        if added:
            history.add(added)
        steps.append({"batch": batch, "late": late, "current": current, "added": added})
        batch, late = "", 0
    return steps


def test_all_public_cells_and_histograms_agree_with_priority_list():
    orders, late_counts, paths, examples = {}, {}, Counter(), {}
    for order in map("".join, permutations("ABCDE")):
        counts = orders[order] = []
        for mask in range(16):
            steps = _reference(order, mask)
            batches = tuple(step["batch"] for step in steps)
            assert arrival.split_batches(order, mask) == batches
            path = tuple(step["added"] for step in steps if step["added"])
            paths[path] += 1
            counts.append(len(path))
            late = sum(step["late"] for step in steps)
            assert late_counts.setdefault(order, late) == late
            name = "|".join(batches)
            if name in {"ABCDE", "AB|E|D|C", "AB|E|C|D", "E|D|C|B|A"}:
                examples[name] = steps
    assert paths == {
        ("CDE",): 1416,
        ("ABE", "CDE"): 240,
        ("ADE", "CDE"): 240,
        ("ABE", "ADE", "CDE"): 24,
    }
    expected = {
        "schema": "event-arrival/1",
        "total": 1920,
        "counts": [1416, 480, 24],
        "byBatches": [[120, 0, 0], [408, 72, 0], [522, 192, 6], [300, 168, 12], [66, 48, 6]],
        "byLate": [[16, 0, 0], [144, 16, 0], [444, 112, 4], [564, 224, 12], [248, 128, 8]],
        "byOrder": orders,
        "lateByOrder": late_counts,
        "examples": examples,
        "finalCDE": 1920,
        "replayNew": 0,
    }
    raw = arrival.SNAPSHOT.read_bytes()
    assert raw.startswith(b"window.EVENT_ARRIVAL = ") and raw.endswith(b";\n")
    saved = json.loads(raw.removeprefix(b"window.EVENT_ARRIVAL = ")[:-2])
    assert saved == expected
    assert raw == arrival.render(saved).encode()


@pytest.mark.parametrize(
    ("order", "mask", "path", "late"),
    [
        ("ABCDE", 0, ["CDE"], 0),
        ("EDCBA", 0, ["CDE"], 4),
        ("EDCBA", 15, ["CDE"], 4),
        ("ABEDC", 0, ["CDE"], 2),
        ("ABEDC", 10, ["ADE", "CDE"], 2),
        ("ABEDC", 6, ["ABE", "CDE"], 2),
        ("ABEDC", 14, ["ABE", "ADE", "CDE"], 2),
        ("BAEDC", 14, ["ABE", "ADE", "CDE"], 3),
        ("ABECD", 14, ["ABE", "CDE"], 2),
    ],
)
def test_sqlite_delivery_and_exact_replay(order, mask, path, late, guard, monkeypatch):
    calls = []
    ingest = arrival.Telemetry.ingest

    def record(service, tenant, source, token, events):
        result = ingest(service, tenant, source, token, events)
        calls.append(("".join(e["event_id"] for e in events), result))
        return result

    monkeypatch.setattr(arrival.Telemetry, "ingest", record)
    batches = arrival.split_batches(order, mask)
    steps, chains, replay_new = arrival.trial(batches, guard)
    assert [batch for batch, _ in calls] == list(batches) * 2
    assert [receipt["duplicate"] for _, receipt in calls[len(batches) :]] == list(map(len, batches))
    assert replay_new == 0
    assert steps == _reference(order, mask)
    assert sum(step["late"] for step in steps) == late
    assert [step["added"] for step in steps if step["added"]] == path
    assert chains == set(path)


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("version", "versioned evidence"),
        ("missing", "prefix search"),
        ("rewritten", "Earlier case changed"),
    ],
)
def test_trial_rejects_damaged_evidence_history(fault, reason, guard, monkeypatch):
    original = arrival.Store.all

    def damage(db, tenant, kind):
        cases = original(db, tenant, kind)
        if kind == "incident" and len(cases) == 5:
            earlier = next(
                c for c in cases if "".join(e["event_id"] for e in c["evidence"]) == "ABE"
            )
            if fault == "version":
                earlier["evidence"][-1]["source_version"] = "0" * 64
            elif fault == "missing":
                cases.remove(earlier)
            else:
                earlier["status"] = "changed"
        return cases

    monkeypatch.setattr(arrival.Store, "all", staticmethod(damage))
    with pytest.raises(ValueError, match=reason):
        arrival.trial(("AB", "E", "D", "C"), guard)


def test_only_build_can_change_snapshot(tmp_path, monkeypatch, capsys):
    path = tmp_path / "arrival-data.js"
    monkeypatch.setattr(arrival, "SNAPSHOT", path)
    monkeypatch.setattr(arrival, "study", lambda: {"total": 1920})
    payload = b'window.EVENT_ARRIVAL = {"total":1920};\n'
    arrival.main([])
    assert capsys.readouterr().out.encode() == payload
    assert not path.exists()
    arrival.main(["--build"])
    assert path.read_bytes() == payload
    arrival.main(["--check"])
    for edited in (payload.replace(b"1920", b"1921"), payload.replace(b"\n", b"\r\n")):
        path.write_bytes(edited)
        with pytest.raises(ValueError, match="Snapshot differs"):
            arrival.main(["--check"])
        assert path.read_bytes() == edited
