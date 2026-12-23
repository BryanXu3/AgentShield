"""Exercise both return paths and independently check the public projection."""

import json

import httpx
import pytest

from agentshield_lab.mainline.business import BusinessEnvironment
from scripts import study_return_binding as study


def test_public_counts_are_recomputed_from_real_reads(monkeypatch, caplog):
    calls = []
    query = BusinessEnvironment.query_customer

    def observe(self, customer_ref, fields, **kwargs):
        calls.append((customer_ref, tuple(fields)))
        return query(self, customer_ref, fields, **kwargs)

    monkeypatch.setattr(BusinessEnvironment, "query_customer", observe)
    caplog.set_level("INFO", logger="httpx")
    report = study.study()
    assert calls == [("C-0000001", ("region",))] * 14
    assert not [record.name for record in caplog.records if record.name == "httpx"]
    expected = [
        ("match", 1, 1, 1, 1),
        ("swap", 2, 1, 1, 0),
        ("changed", 1, 1, 0, 0),
        ("withdrawn", 1, 1, 0, 0),
        ("repeat", 1, 2, 2, 1),
        ("concurrent", 1, 6, 6, 1),
    ]
    public = {
        "schema": "return-binding/1",
        "resource": "C-0000001",
        "fields": ["region"],
        "cases": [
            {
                "id": case,
                "reads": reads,
                "attempts": attempts,
                "direct": {"accepted": left, "rejected": attempts - left},
                "bound": {"accepted": right, "rejected": attempts - right},
            }
            for case, reads, attempts, left, right in expected
        ],
    }
    line = "window.RETURN_BINDING = " + json.dumps(public, separators=(",", ":")) + ";\n"
    assert study.render(report) == line
    study.check_snapshot(report)


def test_swapped_objects_are_both_valid_for_their_own_calls(product):
    app, client, _ = product
    _, agent, query = study._delegate(client, app.state.store.directory)
    first, second = [study._read(client, agent, query, bound=True) for _ in range(2)]
    original, other = first["result"]["object"], second["result"]["object"]
    assert original["content"] == other["content"]
    assert original["id"] != other["id"]

    def check(claim):
        return client.post(
            "/api/platform/data/validate-return", headers=agent, json=claim
        ).status_code

    assert check({**first, "result": second["result"]}) == 403
    assert check({**second, "result": first["result"]}) == 403
    assert check(first) == check(second) == 200


@pytest.mark.parametrize("status", [200, 401, 403, 500])
def test_unexpected_responses_never_count_as_decisions(status):
    response = httpx.Response(status, json={"error": "Unrelated failure"})
    with pytest.raises(ValueError):
        study._accepted(response, {"result": {"object": {}}}, study.BINDING_DENIAL)


def test_check_rejects_changed_counts_and_format_without_rewriting(tmp_path, monkeypatch):
    path = tmp_path / "return-binding-data.js"
    monkeypatch.setattr(study, "SNAPSHOT", path)
    report = {"cases": [{"id": "match", "attempts": 1}]}
    line = study.render(report).encode()
    for edited, reason in (
        (line.replace(b'"attempts":1', b'"attempts":2'), "counts"),
        (line.replace(b'"attempts":1', b'"attempts": 1'), "bytes"),
    ):
        path.write_bytes(edited)
        with pytest.raises(ValueError, match=reason):
            study.check_snapshot(report)
        assert path.read_bytes() == edited
