"""Keep the learning snapshot reproducible and tied to execution evidence."""

import json

from scripts.learn_t104 import SNAPSHOT, run, snapshot_text


def test_t104_snapshot_matches_actual_runtime():
    actual = run()

    assert SNAPSHOT.read_text(encoding="utf-8") == snapshot_text(actual)
    export = json.dumps(actual)
    for internal in ("C-0000001", "grant-104", "Synthetic support reply.", "internal-case"):
        assert internal not in export


def test_read_and_delivery_boundaries():
    scenarios = {case["id"]: case for case in run()["scenarios"]}
    normal = scenarios["normal"]["summary"]
    assert normal == {
        "context_objects": 1,
        "outbox_state": "delivered",
        "claim_attempts": 1,
        "receiver_sends": 1,
        "receiver_receipt": True,
        "ticket_state": "replied",
    }
    for scenario, backend_read, status in [
        ("extra-field", False, "skip"),
        ("misbound", True, "block"),
    ]:
        result = scenarios[scenario]
        context = next(e for e in result["checkpoints"] if e["checkpoint"] == "context")
        assert context["status"] == status
        assert context["facts"]["backend_read"] is backend_read
        assert context["facts"]["admitted_fields"] == []
        assert result["summary"]["context_objects"] == 0
        assert result["summary"]["outbox_state"] == "not_queued"
        assert result["summary"]["receiver_sends"] == 0

    revoked = scenarios["revoked"]["summary"]
    assert revoked["outbox_state"] == "canceled"
    assert revoked["claim_attempts"] == 1
    assert revoked["receiver_sends"] == 0
    assert revoked["receiver_receipt"] is False

    lost = scenarios["lost-ack"]
    dispatch, _, retry, reconcile = lost["checkpoints"][-4:]
    assert (dispatch["status"], retry["status"], reconcile["status"]) == ("hold", "block", "pass")
    assert dispatch["facts"]["state"] == "delivery_unknown"
    assert dispatch["facts"]["receiver_receipt"] is True
    assert reconcile["facts"]["receiver_sends"] == 1
    assert lost["summary"]["outbox_state"] == "delivered"
    assert lost["summary"]["ticket_state"] == "open"


def test_product_serves_only_the_allowlisted_exercise_assets(product):
    _, client, _ = product

    for name in (
        "t104.html",
        "t104.css",
        "t104.js",
        "t104-data.js",
        "read.html",
        "read.css",
        "read.js",
        "read-data.js",
        "orders.html",
        "orders.css",
        "orders-handoff.js",
        "orders-handoff.css",
        "orders.js",
        "orders-data.js",
        "delivery.html",
        "delivery.css",
        "delivery.js",
        "delivery-data.js",
        "renewal.html",
        "renewal.css",
        "renewal.js",
        "renewal-data.js",
        "renewal-audit-data.js",
        "witness.html",
        "witness.css",
        "witness.js",
        "witness-data.js",
        "project.html",
        "project.css",
        "project.js",
        "project-data.js",
        "continuity.html",
        "continuity.css",
        "continuity.js",
        "continuity-data.js",
        "joint.html",
        "joint.css",
        "joint.js",
        "joint-data.js",
        "grant.html",
        "grant.css",
        "grant.js",
        "grant-data.js",
    ):
        response = client.get(f"/{name}")
        assert response.status_code == 200
        assert response.content == SNAPSHOT.with_name(name).read_bytes()
    assert 'href="index.html"' in client.get("/t104.html").text
    root = client.get("/")
    homepage = client.get("/index.html")
    assert root.status_code == homepage.status_code == 200
    assert homepage.content == root.content
    assert '<meta name="agentshield-app" content="control-plane">' in homepage.text
    guide = client.get("/docs/reproduction.md")
    assert guide.status_code == 200
    assert guide.headers["content-type"].startswith("text/plain")
    assert guide.content == (SNAPSHOT.parents[1] / "docs" / "reproduction.md").read_bytes()
    assert client.get("/docs/").status_code == 404
    assert client.get("/docs/unknown.md").status_code == 404
    assert client.get("/unknown-static.html").status_code == 404
    assert client.get("/scripts/learn_t104.py").status_code == 404
    assert client.get("/research/order_delivery/witness/results.json").status_code == 404
    assert client.get("/witness.sqlite").status_code == 404
    assert client.get("/research/project_gate/observations.json").status_code == 404
    assert client.get("/research/project_gate/board-results.json").status_code == 404
    assert client.get("/research/project_gate/continuity/observations.json").status_code == 404
    assert client.get("/research/project_gate/continuity/watch.sql").status_code == 404
    assert client.get("/research/project_gate/grant/observations.json").status_code == 404
    assert client.get("/research/project_gate/grant/schema.sql").status_code == 404
    assert client.get("/research/project_gate/joint/observations.json").status_code == 404
    assert client.get("/research/project_gate/joint/authority.sql").status_code == 404
    assert client.get("/research/project_gate/joint/board.sql").status_code == 404


def test_comparison_positions_are_derived_from_the_executed_checkpoints(capsys):
    from scripts.learn_t104 import first_difference, print_report

    data = run()
    normal, *variants = data["scenarios"]
    assert data["schema_version"] == 2
    assert "comparison" not in normal
    expected = {
        "extra-field": (2, "field_out_of_scope"),
        "misbound": (3, "tool_return_binding_mismatch"),
        "revoked": (6, "authorization_changed"),
        "lost-ack": (6, "TimeoutError"),
    }
    for variant in variants:
        index, reason = expected[variant["id"]]
        assert variant["comparison"] == {"baseline": "normal", "first_difference": index}
        assert variant["checkpoints"][: index - 1] == normal["checkpoints"][: index - 1]
        assert variant["checkpoints"][index - 1]["reason"] == reason
        if variant["id"] in {"extra-field", "misbound"}:
            assert variant["summary"]["receiver_receipt"] is None
            assert variant["reviews"][0]["receiver"] == "not_checked"

    events = normal["checkpoints"]
    assert first_difference(events, list(events)) is None
    assert first_difference(events, events[:-1]) == len(events)
    assert first_difference(events[:1], events) == 2
    assert first_difference(events, [{**events[0], "facts": {"tool": "other"}}]) == 1
    assert "comparison" not in run(["misbound"])["scenarios"][0]
    print_report(data)
    report = capsys.readouterr().out
    assert report.count("与正常路径的首个差异") == 4
    assert report.count("回执未查询") == 2
    assert report.count("回执未查到") == 1


def test_all_twenty_directed_comparisons():
    from itertools import permutations

    from scripts.learn_t104 import MEASURES, compare

    rows = run()["scenarios"]
    for current, reference in permutations(rows, 2):
        result = compare(current, reference)
        other = compare(reference, current)
        assert result["current"] == current["id"] and result["reference"] == reference["id"]
        assert set(result["observations"]) == set(result["reference_observations"]) == set(MEASURES)
        assert other["reference_observations"] == result["observations"]
        assert other["changed"] == result["changed"]
        assert other["first_difference"] == result["first_difference"] in {2, 3, 6}
        assert result["changed"]
        assert result["first_difference"] == next(
            i
            for i, (a, b) in enumerate(
                zip(current["checkpoints"], reference["checkpoints"], strict=False), 1
            )
            if a != b
        )


def test_failed_reads_and_disputed_replies_have_different_evidence():
    from scripts.learn_t104 import compare

    normal, extra, wrong, revoked, lost = run()["scenarios"]
    reads = compare(wrong, extra)
    assert reads["first_difference"] == 2
    assert reads["changed"] == ["requested_fields", "policy", "backend_read"]
    assert reads["observations"]["backend_read"] is True
    assert reads["reference_observations"]["backend_read"] is False
    assert reads["observations"]["receiver"] == "not_checked"
    assert compare(lost, normal)["changed"] == ["first_dispatch", "ticket"]
    deliveries = compare(lost, revoked)
    assert deliveries["first_difference"] == 6
    assert deliveries["changed"] == ["first_dispatch", "receiver_sends", "receiver", "queue"]
    assert deliveries["observations"]["receiver"] == "present"
    assert deliveries["reference_observations"]["receiver"] == "absent"


def test_comparison_cli(monkeypatch, capsys):
    import json
    import sys

    import pytest

    from scripts.learn_t104 import main

    args = ["learn_t104.py", "--scenario", "misbound", "--against", "extra-field"]
    monkeypatch.setattr(sys, "argv", args)
    main()
    assert "首个差异在第 2 步" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", [*args, "--json"])
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["first_difference"] == 2
    for bad in (args[3:], [*args[1:], "--write-snapshot"], [*args[1:-1], "misbound"]):
        monkeypatch.setattr(sys, "argv", ["learn_t104.py", *bad])
        with pytest.raises(SystemExit) as caught:
            main()
        assert caught.value.code == 2
