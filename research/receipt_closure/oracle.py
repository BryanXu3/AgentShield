"""Finite reference model. Classify by event order, independently of the SQLite protocol."""

from itertools import product

from research.commit_guard.oracle import compare

ORDERS = (
    "DQ",
    "QD",
    "DQR",
    "DRQ",
    "QDR",
    "QRD",
    "RDQ",
    "RQD",
    "DQRG",
    "DRGQ",
    "DRQG",
    "QDRG",
    "QRDG",
    "QRGD",
    "RDGQ",
    "RDQG",
    "RGDQ",
    "RGQD",
    "RQDG",
    "RQGD",
)
RECOVERY = tuple(
    product(("after_effect", "before_commit", "after_commit"), ("steady", "revoke", "regrant"))
)


def order_model(order: str) -> dict:
    if order not in ORDERS:
        raise ValueError("Order outside the declared domain")
    query, delivery = order.index("Q"), order.index("D")
    revoke = order.index("R") if "R" in order else len(order)
    committed = delivery < revoke
    observed = committed and delivery < query
    active = query < revoke
    first = "delivered" if observed else "pending" if active else "closed"
    return {
        "order": order,
        "lookup_only": "delivered" if observed else "unknown",
        "absence_means_closed": "delivered" if observed else "closed",
        "active_at_query": active,
        "first": first,
        "final": "delivered" if committed else "closed",
        "effects": int(committed),
        "unauthorized": 0,
        "verified": True,
        "naive_false_closed": not observed and committed,
        "false_closed": False,
    }


def recovery_model(cut: str, change: str) -> dict:
    durable = cut == "after_commit"
    delivered = durable or change == "steady"
    queue = "delivered" if delivered else "delivery_unknown"
    expected = int(delivered)
    reason = "receipt" if delivered else "revoked" if change == "revoke" else "superseded"
    return {
        "cut": cut,
        "change": change,
        "baseline": {
            "effects": expected,
            "receipts": expected,
            "unauthorized": 0,
            "at_write": [{"version": 1, "active": True, "bound": True}] if delivered else [],
            "queue": queue,
            "replayed": not durable,
            "rejected": not delivered,
        },
        "queue": queue,
        "effects": expected,
        "receipts": expected,
        "status": "delivered" if delivered else "closed",
        "reason": reason,
        "proof_rows": int(not delivered),
        "verified": True,
        "late_replay": "same_receipt" if delivered else "denied",
        "queue_unchanged": True,
    }


def race_model(winner: str) -> dict:
    delivered = winner == "delivery"
    return {
        "winner": winner,
        "writer_busy": True,
        "observers_agree": True,
        "original": "delivered" if delivered else "closed",
        "original_effects": int(delivered),
        "after_regrant": "key_conflict" if delivered else "delivered",
        "original_evidence_preserved": True,
        "effects_after_regrant": 1,
        "proof_rows": int(not delivered),
    }


def crash_model(cut: str) -> dict:
    durable = cut == "after_commit"
    return {
        "cut": cut,
        "proofs_after_kill": int(durable),
        "proofs_after_restart": 1,
        "same_proof_id": durable,
        "status": "closed",
        "queue": "delivery_unknown",
        "effects": 0,
    }


def summarize(recovery, orders):
    return {
        "recovery": {
            "cases": len(recovery),
            "baseline_unknown": sum(r["baseline"]["queue"] == "delivery_unknown" for r in recovery),
            "delivered": sum(r["status"] == "delivered" for r in recovery),
            "closed": sum(r["status"] == "closed" for r in recovery),
            "revoked": sum(r["reason"] == "revoked" for r in recovery),
            "superseded": sum(r["reason"] == "superseded" for r in recovery),
            "pending": sum(r["status"] == "pending" for r in recovery),
            "queue_unknown": sum(r["queue"] == "delivery_unknown" for r in recovery),
            "false_closed": sum(r["status"] == "closed" and r["effects"] > 0 for r in recovery),
            "verified": sum(r["verified"] for r in recovery),
        },
        "orders": {
            "cases": len(orders),
            "lookup_unknown": sum(r["lookup_only"] == "unknown" for r in orders),
            "naive_premature": sum(
                r["active_at_query"] and r["absence_means_closed"] == "closed" for r in orders
            ),
            "naive_false_closed": sum(r["naive_false_closed"] for r in orders),
            "first_delivered": sum(r["first"] == "delivered" for r in orders),
            "first_closed": sum(r["first"] == "closed" for r in orders),
            "first_pending": sum(r["first"] == "pending" for r in orders),
            "delivered": sum(r["final"] == "delivered" for r in orders),
            "closed": sum(r["final"] == "closed" for r in orders),
            "premature": sum(r["active_at_query"] and r["first"] == "closed" for r in orders),
            "false_closed": sum(r["false_closed"] for r in orders),
            "unauthorized": sum(r["unauthorized"] for r in orders),
        },
    }


def validate(report: dict) -> None:
    model = {
        "schema": 1,
        "recovery": [recovery_model(*pair) for pair in RECOVERY],
        "orders": [order_model(order) for order in ORDERS],
        "contention": [race_model(winner) for winner in ("delivery", "revocation")],
        "proof_crashes": [crash_model(cut) for cut in ("before_commit", "after_commit")],
    }
    compare({key: value for key, value in report.items() if key != "summary"}, model)
    model["summary"] = summarize(report["recovery"], report["orders"])
    compare(report, model)
