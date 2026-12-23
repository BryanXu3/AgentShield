"""Independent finite reference model. No imports from the receiver or schedule driver."""

from __future__ import annotations

from itertools import product

# Enumerate the small domain independently of the driver's shuffle generator.
ORDERS = ("PC", "PCR", "PRC", "RPC", "PCRG", "PRCG", "PRGC", "RPCG", "RPGC", "RGPC")
FAULTS = tuple(
    product(("after_effect", "before_commit", "after_commit"), ("steady", "revoke", "regrant"))
)
VALID = {"version": 1, "active": True, "bound": True}


def compare(actual, expected, path: str = "$") -> None:
    """Exact schema, values, order and types. In particular, True is not a count."""
    if type(actual) is not type(expected):
        raise ValueError(f"{path}: expected {type(expected).__name__}, got {type(actual).__name__}")
    if isinstance(expected, dict):
        if actual.keys() != expected.keys():
            raise ValueError(f"{path}: missing or extra fields {actual.keys() ^ expected.keys()}")
        for key in expected:
            compare(actual[key], expected[key], f"{path}.{key}")
    elif isinstance(expected, list):
        if len(actual) != len(expected):
            raise ValueError(f"{path}: expected {len(expected)} rows, got {len(actual)}")
        for index, (left, right) in enumerate(zip(actual, expected, strict=True)):
            compare(left, right, f"{path}[{index}]")
    elif actual != expected:
        raise ValueError(f"{path}: expected {expected!r}, got {actual!r}")


def order_model(order: str) -> dict:
    if order not in ORDERS:
        raise ValueError("Outside the declared order domain")
    active, version = True, 1
    for step in order:
        if step == "R":
            active = False
        elif step == "G":
            active, version = True, 2
        elif step == "P":
            preflight = active and version == 1
        elif step == "C":
            break
    permitted = active and version == 1
    policies = {
        "sender_only": True,
        "split_check": preflight,
        "active_at_commit": active,
        "commit_guard": permitted,
    }
    observation = {"active": active, "version": version, "bound": version == 1}
    runs = {
        name: {
            "effects": int(writes),
            "receipts": int(writes),
            "unauthorized": int(writes and not permitted),
            "at_write": [observation] if writes else [],
            "rejected": not writes,
            "queue": "delivered" if writes else "delivery_unknown",
        }
        for name, writes in policies.items()
    }
    return {"order": order, "expected_effect": permitted, "runs": runs}


def recovery_model(cut: str, change: str) -> dict:
    # A split append survives every cut. Guarded effects and all receipts
    # survive only the last cut. After restart only the original grant can add a row.
    durable = int(cut == "after_commit")
    before, runs = {}, {}
    for policy in ("lookup_only", "split_writes", "commit_guard"):
        effects = 1 if policy == "split_writes" else durable
        if policy != "lookup_only":
            before[policy] = {"effects": effects, "receipts": durable}
        replay = not durable and policy != "lookup_only"
        added = int(replay and change == "steady")
        runs[policy] = {
            "effects": effects + added,
            "receipts": durable + added,
            "unauthorized": 0,
            "at_write": [VALID] * (effects + added),
            "queue": "delivered" if durable + added else "delivery_unknown",
            "replayed": replay,
            "rejected": replay and not added,
        }
    return {"cut": cut, "change": change, "before_retry": before, "runs": runs}


def contention_model() -> dict:
    return {
        "effects": 1,
        "receipts": 1,
        "unauthorized": 0,
        "at_write": [VALID],
        "queue": "delivered",
        "valid_retries": 2,
        "same_receipt": True,
        "changed_requests": 4,
        "changed_rejected": 4,
        "lookup_conflicts": 4,
        "successor_conflict": True,
    }


def _metrics(runs: list[dict]) -> dict:
    return {
        "cases": len(runs),
        "unauthorized": sum(row["unauthorized"] for row in runs),
        "rejected": sum(row["rejected"] for row in runs),
        "unknown": sum(row["queue"] == "delivery_unknown" for row in runs),
        "duplicates": sum(max(0, row["effects"] - 1) for row in runs),
    }


def summarize(orders: list[dict], recovery: list[dict]) -> dict:
    order_counts, recovery_counts = {}, {}
    for name in orders[0]["runs"]:
        required = [row["runs"][name] for row in orders if row["expected_effect"]]
        order_counts[name] = {
            **_metrics([row["runs"][name] for row in orders]),
            "required": len(required),
            "forbidden": len(orders) - len(required),
            "missed": sum(run["effects"] == 0 for run in required),
        }
    for name in recovery[0]["runs"]:
        runs = [row["runs"][name] for row in recovery]
        steady = [row["runs"][name] for row in recovery if row["change"] == "steady"]
        recovery_counts[name] = {
            **_metrics(runs),
            "steady": len(steady),
            "missed": sum(run["effects"] == 0 for run in steady),
            "effect_without_receipt": sum(
                run["effects"] > 0 and not run["receipts"] for run in runs
            ),
            "replayed": sum(run["replayed"] for run in runs),
        }
    return {"orders": order_counts, "recovery": recovery_counts}


def validate(report: dict) -> None:
    """Check every row against policy semantics before independently recounting totals."""
    expected = {
        "schema": 1,
        "orders": [order_model(order) for order in ORDERS],
        "recovery": [recovery_model(cut, change) for cut, change in FAULTS],
        "contention": contention_model(),
    }
    # Filter out the derived summary for the first pass. The second pass
    # includes the entire top-level schema, including unexpected fields.
    compare({k: v for k, v in report.items() if k != "summary"}, expected)
    expected["summary"] = summarize(report["orders"], report["recovery"])
    compare(report, expected)
