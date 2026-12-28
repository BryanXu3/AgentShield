"""Reference outcomes for the declared finite domain, independent of SQLite and the driver."""

from itertools import product

from research.commit_guard.oracle import compare

CUTS = ("after_effect", "before_commit", "after_commit")
CHANGES = ("steady", "revoke", "regrant")
FAULTS = tuple(product(CUTS, CHANGES))
CRASHES = tuple(product(("delivered", "not_delivered"), CUTS[1:]))
RACES = ("receipt", "revoked", "superseded", "pending")
CONTROLS = {
    "missing_enrollment": "ClosureConflict",
    "missing_binding": "ClosureConflict",
    "changed_item": "ClosureConflict",
    "wrong_proof": "ClosureConflict",
    "wrong_receipt": "ReceiptConflict",
    "ordinary_reconcile": "OutboxError",
}


def recovery_model(cut: str, change: str) -> dict:
    committed = cut == "after_commit"
    retried = not committed
    prior_effect = committed or change == "steady"
    evidence = (
        "receipt"
        if committed
        else {"steady": "pending", "revoke": "revoked", "regrant": "superseded"}[change]
    )
    return {
        "cut": cut,
        "change": change,
        "lookup_only": "delivered" if committed else "delivery_unknown",
        "lookup_effects": int(committed),
        "prior_retry": "delivered" if prior_effect else "delivery_unknown",
        "prior_effects": int(prior_effect),
        "prior_retries": int(retried),
        "sender": "delivered"
        if committed
        else ("delivery_unknown" if change == "steady" else "not_delivered"),
        "evidence": evidence,
        "effects": int(committed),
        "attempts": 1,
        "retries": 0,
    }


def crash_model(outcome: str, cut: str) -> dict:
    committed = cut == "after_commit"
    return {
        "outcome": outcome,
        "cut": cut,
        "after_kill": outcome if committed else "delivery_unknown",
        "local_witnesses": int(committed),
        "recovered": outcome,
        "evidence": "receipt" if outcome == "delivered" else "revoked",
        "same_witness": True,
        "effects": int(outcome == "delivered"),
    }


def race_model(evidence: str) -> dict:
    return {
        "evidence": evidence,
        "callers": 4,
        "agree": True,
        "sender": {"receipt": "delivered", "pending": "delivery_unknown"}.get(
            evidence, "not_delivered"
        ),
        "terminal_writes": int(evidence != "pending"),
        "inbox_rows": int(evidence in {"receipt", "superseded"}),
        "original_effects": int(evidence == "receipt"),
    }


def control_model(case: str) -> dict:
    return {
        "case": case,
        "error": CONTROLS[case],
        "sender": "delivery_unknown",
        "receipt_saved": False,
        "effects": int(case == "wrong_receipt"),
    }


def summarize(rows):
    def counts(policy, effect_column, retry_column=None):
        return {
            "delivered": sum(row[policy] == "delivered" for row in rows),
            "not_delivered": sum(row[policy] == "not_delivered" for row in rows),
            "delivery_unknown": sum(row[policy] == "delivery_unknown" for row in rows),
            "retries": sum(row[retry_column] for row in rows) if retry_column else 0,
            "effects": sum(row[effect_column] for row in rows),
        }

    return {
        "cases": len(rows),
        "lookup_only": counts("lookup_only", "lookup_effects"),
        "prior_retry": counts("prior_retry", "prior_effects", "prior_retries"),
        "sender": counts("sender", "effects", "retries"),
    }


def validate(report: dict) -> None:
    expected = {
        "schema": 1,
        "recovery": [recovery_model(*pair) for pair in FAULTS],
        "crashes": [crash_model(*pair) for pair in CRASHES],
        "contention": [race_model(evidence) for evidence in RACES],
        "controls": [control_model(case) for case in CONTROLS],
    }
    compare({key: value for key, value in report.items() if key != "summary"}, expected)
    expected["summary"] = summarize(report["recovery"])
    compare(report, expected)
