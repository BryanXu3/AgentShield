"""A result from a different read of the same resource is still the wrong result."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from test_platform_control import grant, header, post

from agentshield_lab.platform.store import Store, digest

HEADER = "X-AgentShield-Invocation"
A, B = "1" * 64, "2" * 64
GATEWAY = "/api/platform/gateway"
VERIFY = "/data/validate-return"


def _query(ticket):
    return {
        "grant_id": ticket["grant"]["id"],
        "tool": "query_customer",
        "arguments": {"resource": "C-0000001", "fields": ["region"]},
    }


def _invoke(product, ticket, payload, challenge):
    return product[1].post(
        GATEWAY,
        headers={**header(ticket["access_token"]), HEADER: challenge},
        json=payload,
    )


def _claim(payload, result, challenge):
    return {
        "grant_id": payload["grant_id"],
        "result": result,
        "invocation": challenge,
        "request_digest": digest([challenge, payload]),
    }


def _race(call, n=6):
    gate = Barrier(n)

    def one(_):
        gate.wait(15)
        return call()

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(one, range(n)))


def test_identical_content_needs_its_own_exact_proof(product):
    app, client, users = product
    ticket = grant(product)
    payload, token = _query(ticket), ticket["access_token"]
    first = _invoke(product, ticket, payload, A).json()
    second = _invoke(product, ticket, payload, B).json()
    assert first["object"]["content"] == second["object"]["content"]
    assert first["object"]["id"] != second["object"]["id"]
    original = _claim(payload, first, A)
    second_claim = _claim(payload, second, B)
    assert post(client, VERIFY, original, users["operator"]).status_code == 403
    for changed in [
        {**original, "result": second},
        {**original, "request_digest": second_claim["request_digest"]},
        {**original, "invocation": B},
        {**original, "invocation": False},
        {**original, "invocation": A[:-1]},
        {**original, "request_digest": None},
        {
            **original,
            "result": {**first, "object": {**first["object"], "content": {"region": "changed"}}},
        },
        {k: v for k, v in original.items() if k != "invocation"},
        {k: v for k, v in original.items() if k != "request_digest"},
        {k: v for k, v in original.items() if k in ("grant_id", "result")},
    ]:
        assert post(client, VERIFY, changed, token).status_code == 403
    for claim in [second_claim, original]:
        response = post(client, VERIFY, claim, token)
        assert response.status_code == 200
        assert response.json()["policy"] == {
            "engine": "authoritative-return-validation",
            "request_digest": claim["request_digest"],
        }
        assert post(client, VERIFY, claim, token).status_code == 403
    with app.state.store.connect() as db:
        markers = [dict(row) for row in db.execute("SELECT * FROM read_invocations")]
        assert [row["consumed"] for row in markers] == [1, 1]
        assert all(challenge not in json.dumps(markers) for challenge in [A, B])
    for name in ("audit", "spans", "snapshot"):
        response = client.get("/api/platform/" + name, headers=header(users["operator"]))
        assert response.status_code == 200
        assert A not in response.text and B not in response.text
        assert original["request_digest"] not in response.text


def test_competing_reads_and_competing_returns_have_one_winner_each(product):
    app, client, _ = product
    ticket = grant(product)
    payload = _query(ticket)
    runs = _race(lambda: _invoke(product, ticket, payload, A))
    assert sorted(r.status_code for r in runs) == [200] + [403] * 5
    first = next(r.json() for r in runs if r.status_code == 200)
    same_input = _claim(payload, first, A)
    checks = _race(lambda: post(client, VERIFY, same_input, ticket["access_token"]))
    assert sorted(r.status_code for r in checks) == [200] + [403] * 5
    assert len(app.state.store.page("alpha", "object")) == 1
    with app.state.store.connect() as db:
        for action in ("gateway.return", "gateway.allow"):
            assert (
                db.execute("SELECT COUNT(*) FROM audit WHERE action=?", (action,)).fetchone()[0]
                == 1
            )


def test_exact_digest_covers_query_not_just_resource_and_fields(product):
    _, client, _ = product
    ticket = grant(product)
    payload = {
        "grant_id": ticket["grant"]["id"],
        "tool": "search_knowledge",
        "arguments": {"resource": "knowledge-support", "fields": ["title"], "query": "退款"},
    }
    result = _invoke(product, ticket, payload, A).json()
    revised = {**payload, "arguments": {**payload["arguments"], "query": "其他"}}
    token = ticket["access_token"]
    assert post(client, VERIFY, _claim(revised, result, A), token).status_code == 403
    assert post(client, VERIFY, _claim(payload, result, A), token).status_code == 200


def test_direct_read_never_counts_as_a_bound_invocation(product):
    _, client, _ = product
    ticket = grant(product)
    payload, token = _query(ticket), ticket["access_token"]
    result = post(client, "/gateway", payload, token).json()
    claim = _claim(payload, result, A)
    assert post(client, VERIFY, claim, token).status_code == 403
    response = post(client, VERIFY, {"grant_id": payload["grant_id"], "result": result}, token)
    assert response.status_code == 200
    assert response.json()["policy"] == {"engine": "authoritative-return-validation"}


def test_http_challenge_is_optional_but_unambiguous(product):
    _, client, _ = product
    ticket = grant(product)
    payload = _query(ticket)
    for pairs in [
        [(HEADER, "")],
        [(HEADER, A[:-1])],
        [(HEADER, "A" * 64)],
        [(HEADER, "0" * 64)],
        [(HEADER.replace("-", "_"), A)],
        [(HEADER, A), (HEADER.lower(), B)],
        [(HEADER, A), (HEADER, A)],
        [(HEADER, A), (HEADER.replace("-", "_"), B)],
    ]:
        headers = list(header(ticket["access_token"]).items()) + pairs
        assert client.post(GATEWAY, headers=headers, json=payload).status_code == 403
    assert _invoke(product, ticket, payload, A).status_code == 200


@pytest.mark.parametrize("change", ["subject", "grant", "object"])
def test_read_proof_never_overrides_changed_authority(product, change):
    app, client, _ = product
    ticket = grant(product)
    payload = _query(ticket)
    result = _invoke(product, ticket, payload, A).json()
    key = {"subject": "operator", "grant": payload["grant_id"], "object": result["object"]["id"]}[
        change
    ]
    with app.state.store.connect(write=True) as db:
        record = Store.get(db, "alpha", change, key)
        if change == "object":
            record["valid"] = False
        Store.put(db, "alpha", change, key, record)
    response = post(client, VERIFY, _claim(payload, result, A), ticket["access_token"])
    assert response.status_code == 403
    with app.state.store.connect() as db:
        assert db.execute("SELECT consumed FROM read_invocations").fetchone()[0] == 0
