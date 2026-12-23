"""Compare event-time matches with a direct search and verify durable case identities."""

import itertools
from copy import deepcopy

import pytest

from agentshield_lab.platform.correlation import THRESHOLD_LIMITS, iter_matches, validate_thresholds
from agentshield_lab.platform.identity import Identity
from agentshield_lab.platform.store import digest

POLICY = {"revision": 0, "bulk_rows": 100, "egress_bytes": 10_000, "window_seconds": 900}
BULK = "bulk_data_access"
CHAIN = "login_bulk_external_egress"
SENSOR = "network_sensor_alert"


def event(category, when, **fields):
    return {
        "category": category,
        "time": when,
        "actor": "operator",
        "event_id": category,
        "source": "app",
        "anomalous": category == "login",
        "rows": POLICY["bulk_rows"] if category in {"read", "export"} else 0,
        "external": category == "egress",
        "bytes": POLICY["egress_bytes"] if category == "egress" else 0,
        **fields,
    }


def test_threshold_limits_include_endpoints_and_reject_non_integers():
    assert THRESHOLD_LIMITS == {
        "bulk_rows": (10, 1_000_000),
        "egress_bytes": (1024, 10**9),
        "window_seconds": (60, 3600),
    }
    for key, (low, high) in THRESHOLD_LIMITS.items():
        for value in (low, high):
            payload = {**POLICY, key: value}
            assert validate_thresholds(payload) == payload
        for value in (low - 1, high + 1, True, float(low), str(high), None):
            with pytest.raises(ValueError):
                validate_thresholds({**POLICY, key: value})
    for revision in (-1, True, False, 0.0, "1", None):
        with pytest.raises(ValueError):
            validate_thresholds({**POLICY, "revision": revision})
    for payload in (None, [], {}, list(POLICY), {**POLICY, "id": "detection"}):
        with pytest.raises(ValueError):
            validate_thresholds(payload)


def test_later_login_does_not_erase_a_pair_and_each_egress_matches_once():
    login = event("login", 1)
    read = event("export", 2)
    retry = event("login", 3, event_id="retry")
    first = event("egress", 4)
    last = event("egress", 901, event_id="last")
    expired = event("egress", 901.01, event_id="expired")
    events = [expired, last, first, retry, read, login]
    policy = POLICY.copy()
    original = deepcopy(events)
    assert list(iter_matches(events, policy)) == [
        (BULK, [read], "medium"),
        (CHAIN, [login, read, first], "high"),
        (CHAIN, [login, read, last], "high"),
    ]
    assert events == original and policy == POLICY


def test_same_timestamp_and_same_id_across_sources_are_order_independent():
    login = event("login", 1, source="z", event_id="same")
    other = {**login, "source": "y"}
    read = event("read", 1, source="r", event_id="same")
    export = event("export", 1, source="r", event_id="zz")
    egress = event("egress", 1, source="a", event_id="same")
    for order in itertools.permutations([login, other, read, export, egress]):
        assert list(iter_matches(iter(order), POLICY)) == [
            (BULK, [read], "medium"),
            (BULK, [export], "medium"),
            (CHAIN, [login, export, egress], "high"),
        ]


@pytest.mark.parametrize(
    ("index", "changes", "has_bulk"),
    [
        (0, {"actor": "reviewer"}, True),
        (0, {"anomalous": False}, True),
        (1, {"actor": "reviewer"}, True),
        (1, {"actor": ""}, False),
        (1, {"rows": 99}, False),
        (2, {"actor": ""}, True),
        (2, {"external": False}, True),
        (2, {"bytes": 9999}, True),
    ],
)
def test_only_attributed_ordered_chains_can_qualify(index, changes, has_bulk):
    events = [event("login", 1), event("read", 2), event("egress", 3)]
    events[index].update(changes)
    sensor = event("network_alert", 4, actor="")
    expected = [(BULK, [events[1]], "medium")] if has_bulk else []
    expected.append((SENSOR, [sensor], "medium"))
    assert list(iter_matches([sensor, *events], POLICY)) == expected


def test_nearest_chain_matches_exhaustive_search():
    def rank(item):
        return item["time"], item["source"], item["event_id"]

    for a, b, c, d, end in itertools.product((1, 2, 901, 902), repeat=5):
        logins = [event("login", a), event("login", b, event_id="other")]
        reads = [event("read", c), event("export", d)]
        egress = event("egress", end)
        possible = [
            (read, login)
            for login in logins
            for read in reads
            if end - POLICY["window_seconds"] <= login["time"] <= read["time"] <= end
        ]
        expected = []
        if possible:
            read, login = max(possible, key=lambda pair: (rank(pair[0]), rank(pair[1])))
            expected = [[login, read, egress]]
        matches = iter_matches([egress, *reads, *logins], POLICY)
        assert [evidence for rule, evidence, _ in matches if rule == CHAIN] == expected


def test_fractional_window_boundary_is_identical_for_incremental_and_full_matching(product):
    service = product[0].state.control.telemetry
    admin = Identity("alpha", "operator", ("admin",))
    source = service.register(admin, "app", "application")
    login = {"event_id": "login", "category": "login", "timestamp": 1.1, "anomalous": True}
    read = {"event_id": "z", "category": "read", "timestamp": 901.1, "rows": 100}
    egress = {
        "event_id": "a",
        "category": "egress",
        "timestamp": 901.1,
        "dest_ip": "2fff:24:8::16",
        "bytes": 10000,
    }
    late = {**egress, "event_id": "late", "timestamp": 901.10001}
    for raw, expected in [(login, 0), (read, 1), (egress, 1), (late, 0)]:
        result = service.ingest("alpha", "app", source["token"], [{**raw, "actor_id": "operator"}])
        assert result["incidents"] == expected
    assert service.rebuild(admin) == {"created": 0}


def test_incremental_and_rebuild_keep_versions_and_prior_evidence(product):
    app, _, _ = product
    service = app.state.control.telemetry
    admin = Identity("alpha", "operator", ("admin",))

    def cases():
        return {c["id"]: c for c in app.state.store.page("alpha", "incident")}

    def send(source, *events):
        return service.ingest("alpha", source["id"], source["token"], list(events))

    base = {"event_id": "same", "actor_id": "operator"}
    egress = {
        **base,
        "category": "egress",
        "timestamp": 901,
        "dest_ip": "2fff:24:8::16",
        "bytes": 10000,
    }
    read = {**base, "category": "read", "timestamp": 300, "rows": 100}
    login = {**base, "category": "login", "timestamp": 1, "anomalous": True}
    retry = {**login, "event_id": "retry", "timestamp": 600}
    network = service.register(admin, "out", "application")
    database = service.register(admin, "db", "database")
    auth = service.register(admin, "auth", "identity")
    sensor = service.register(admin, "sensor", "suricata")
    alert = {**base, "timestamp": 901, "event_type": "alert", "src_ip": "10.0.0.1"}
    assert send(network, egress)["incidents"] == 0
    assert send(sensor, alert)["incidents"] == 1
    assert send(database, read)["incidents"] == 1
    assert send(auth, retry, login)["incidents"] == 1
    original = cases()
    assert {case["rule"] for case in original.values()} == {SENSOR, BULK, CHAIN}
    for case in original.values():
        refs = case["evidence"]
        if case["rule"] == SENSOR:
            assert case["id"] == digest(["alpha", "network_alert", refs])[:32]
            assert case["actor"] == "unattributed:10.0.0.1"
            assert "policy_revision" not in case and "window_seconds" not in case
        else:
            assert case["id"] == digest(["alpha", case["rule"], 0, refs])[:32]
            assert case["policy_revision"] == 0 and case["window_seconds"] == 900
        if case["rule"] == CHAIN:
            assert [(ref["source"], ref["event_id"]) for ref in refs] == [
                ("auth", "same"),
                ("db", "same"),
                ("out", "same"),
            ]
            assert [e["time"] for e in service.referenced("alpha", refs, 3)] == [901, 300, 1]

    assert send(auth, login, retry)["duplicate"] == 2
    assert service.rebuild(admin) == {"created": 0}
    assert cases() == original

    nearer = {**login, "timestamp": 250, "event_id": "nearer"}
    assert send(auth, nearer)["incidents"] == 1
    assert service.rebuild(admin) == {"created": 0}
    history = cases()
    assert len(history) == 4 and all(history[key] == old for key, old in original.items())
    current = list(iter_matches(service.query("alpha"), POLICY))
    assert [refs[0]["event_id"] for rule, refs, _ in current if rule == CHAIN] == ["nearer"]

    with pytest.raises(ValueError):
        service.configure(admin, {**POLICY, "revision": False})
    assert service.configure(admin, {**POLICY, "bulk_rows": 99})["revision"] == 1
    assert service.rebuild(admin) == {"created": 2}
    after = cases()
    assert all(after[key] == old for key, old in history.items())
    assert {after[key]["rule"] for key in after.keys() - history.keys()} == {BULK, CHAIN}
    assert all(after[key]["policy_revision"] == 1 for key in after.keys() - history.keys())
