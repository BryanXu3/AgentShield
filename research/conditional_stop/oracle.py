"""Finite reference outcomes derived from commit order, with no database imports."""

from research.commit_guard.oracle import compare

CONTROLS = (
    "wrong_permit",
    "wrong_body",
    "missing_enrollment",
    "damaged_witness",
    "abort_insert",
    "ignore_insert",
)


def _state(delivered, active):
    return {
        "sender": "delivered" if delivered else "not_delivered",
        "active": active,
        "inbox_rows": int(delivered),
        "original_effects": int(delivered),
        "proofs": int(not delivered),
    }


def pending_model(cut: str) -> dict:
    return {
        "cut": cut,
        "before": "delivery_unknown",
        "changed": True,
        "reason": "revoked",
        "late_denied": True,
        **_state(False, False),
    }


def order_model(order: str) -> dict:
    delivered_first = order.index("D") < order.index("S")
    row = {"order": order}
    for policy in ("observe", "unconditional", "conditional"):
        changed = policy == "unconditional" or (policy == "conditional" and not delivered_first)
        delivered = delivered_first or not changed
        row[policy] = {
            "decision": "delivered" if delivered_first else "closed" if changed else "pending",
            "changed": changed,
            "delayed": "delivered" if delivered else "denied",
            **_state(delivered, not changed),
        }
    return row


def race_model(first: str) -> dict:
    delivered = first == "delivery"
    return {
        "first": first,
        "writer_busy": True,
        "admin_changes": int(not delivered),
        "same_evidence": True,
        "late": "same_receipt" if delivered else "denied",
        **_state(delivered, delivered),
    }


def crash_model(cut: str) -> dict:
    committed = cut == "after_commit"
    return {
        "cut": cut,
        "active_after_kill": not committed,
        "proofs_after_kill": int(committed),
        "first_reconcile": "not_delivered" if committed else "delivery_unknown",
        "late": "denied" if committed else "delivered",
        "sender": "not_delivered" if committed else "delivered",
        "same_proof": True if committed else None,
        "effects": int(not committed),
    }


def regrant_model(history: str) -> dict:
    evidence = {"stopped": "revoked", "retired": "superseded", "delivered": "receipt"}
    return {
        "history": history,
        "changed": False,
        "successor_active": True,
        "evidence": evidence[history],
        "sender": "delivered" if history == "delivered" else "not_delivered",
        "original_effects": int(history == "delivered"),
        "inbox_rows": 1,
    }


def control_model(case: str) -> dict:
    return {
        "case": case,
        "error": "IntegrityError" if case == "abort_insert" else "ClosureConflict",
        "unchanged": True,
        "sender": "delivery_unknown",
    }


def summarize(data: dict) -> dict:
    def unnecessary(policy):
        return sum(
            row[policy]["changed"] and row[policy]["decision"] == "delivered"
            for row in data["orders"]
        )

    return {
        "pending_stopped": sum(row["sender"] == "not_delivered" for row in data["pending"]),
        "unconditional_revocations_after_delivery": unnecessary("unconditional"),
        "conditional_revocations_after_delivery": unnecessary("conditional"),
        "races_agree": sum(row["same_evidence"] for row in data["races"]),
        "rollbacks": sum(row["active_after_kill"] for row in data["crashes"]),
        "committed_proofs_recovered": sum(row["same_proof"] is True for row in data["crashes"]),
        "successors_preserved": sum(row["successor_active"] for row in data["regrants"]),
        "controls_unchanged": sum(row["unchanged"] for row in data["controls"]),
    }


def validate(report: dict) -> None:
    expected = {
        "schema": 1,
        "pending": [pending_model(cut) for cut in ("after_effect", "before_commit")],
        "orders": [order_model(order) for order in ("SD", "DS")],
        "races": [race_model(first) for first in ("stop", "delivery")],
        "crashes": [crash_model(cut) for cut in ("after_revoke", "after_proof", "after_commit")],
        "regrants": [regrant_model(history) for history in ("stopped", "retired", "delivered")],
        "controls": [control_model(case) for case in CONTROLS],
    }
    compare({key: val for key, val in report.items() if key != "summary"}, expected)
    expected["summary"] = summarize(report)
    compare(report, expected)
