"""Independent answers for every schedule. No recipient or driver imports."""

import json

# The initial stop S, and any authorized historical insert H, are common to all columns.
# A/B = new committed row, a/b = receipt owned by A/B, - = stopped, ! = retired.
# Columns: active + body, active + operation, epoch + body, epoch + operation.
PENDING = {
    "NAB": ("NAaaa", "NABab", "N!B!b", "N!B!b"),
    "NBA": ("NBbbb", "NBAab", "NB!!b", "NB!!b"),
    "ANB": ("-NBbb", "-NBAb", "-NB!b", "-NB!b"),
    "ABN": ("--NAa", "--NAB", "--N!B", "--N!B"),
    "BNA": ("-NAaa", "-NAaB", "-N!!B", "-N!!B"),
    "BAN": ("--NAa", "--NAB", "--N!B", "--N!B"),
}
POSTED = {
    "NAB": ("Naaaa", "NaBab", "Naaaa", "NaBab"),
    "NBA": ("Naaaa", "NBaab", "Naaaa", "NBaab"),
    "ANB": ("aNaaa", "aNBab", "aNaaa", "aNBab"),
    "ABN": ("a-Naa", "a-NaB", "a-Naa", "a-NaB"),
    "BNA": ("-Naaa", "-NaaB", "-Naaa", "-NaaB"),
    "BAN": ("-aNaa", "-aNaB", "-aNaa", "-aNaB"),
}
METHODS = ("active_body", "active_operation", "epoch_body", "epoch_operation")
OUTCOME = {
    "S": "stopped",
    "N": "renewed",
    "-": "stopped",
    "!": "retired",
    "A": "inserted",
    "B": "inserted",
    "a": "existing",
    "b": "existing",
}


def expected(history, order, method):
    posted = history == "posted"
    code = (POSTED if posted else PENDING)[order][METHODS.index(method)]
    events = ("HS" if posted else "S") + order + "ab"
    answers = ("AS" if posted else "S") + code
    rows = []
    points = []
    epoch = 1
    for step, answer in zip(events, answers, strict=True):
        if step in "SN":
            epoch += 1
        if answer in "AB":
            rows.append(answer)
        points.append(
            {
                "step": step,
                "epoch": epoch,
                "result": OUTCOME[answer],
                "owner": answer.upper() if answer in "ABab" else None,
                "inbox": rows.copy(),
            }
        )
    return points


def validate(data):
    for history in ("pending", "posted"):
        if set(data[history]) != set(PENDING):
            raise ValueError("Incomplete schedules")
        for order, runs in data[history].items():
            if set(runs) != set(METHODS):
                raise ValueError("Incomplete policy comparison")
            for method, run in runs.items():
                if json.dumps(run, sort_keys=True) != json.dumps(
                    expected(history, order, method), sort_keys=True
                ):
                    raise ValueError(f"Unexpected evidence in {history}/{order}/{method}")
    if set(data) != {"pending", "posted"}:
        raise ValueError("Unexpected history")
    return {method: recount(data, method) for method in METHODS}


def recount(data, method):
    """Count affected schedules rather than attempts. Retries can expose the same defect."""
    runs = [case[method] for group in data.values() for case in group.values()]
    return {
        "schedules": len(runs),
        "retired_insert": sum(
            any(p["step"] in "Aa" and p["result"] == "inserted" for p in run) for run in runs
        ),
        "missing_new": sum("B" not in run[-1]["inbox"] for run in runs),
        "wrong_receipt": sum(
            any(p["step"] in "ABab" and p["owner"] not in (None, p["step"].upper()) for p in run)
            for run in runs
        ),
    }


# Original operation and epoch, intended rows, physical source and commit epoch,
# local-number verdict, bound verdict, authorized verdict and reviewer lookup count.
AUDITS = {
    "tenant": ("B", 3, 0, "desk/south", 3, "verified", "conflict", "conflict", 1),
    "connector": ("B", 3, 0, "crm/north", 3, "verified", "conflict", "conflict", 1),
    "match": ("B", 3, 1, "desk/north", 3, "verified", "verified", "verified", 1),
    "historical": ("A", 1, 1, "desk/north", 1, "verified", "verified", "verified", 1),
    "retired": ("A", 1, 1, "desk/north", 3, "verified", "conflict", "conflict", 1),
    "revoked": ("B", 3, 1, "desk/north", 3, "verified", "verified", "denied", 0),
    "rotated": ("B", 3, 1, "desk/north", 3, "verified", "verified", "authorization_changed", 1),
    "missing": ("B", 3, 0, "desk/north", None, "not_observed", "not_observed", "not_observed", 1),
    "unavailable": ("B", 3, 1, "desk/north", 3, "unavailable", "unavailable", "unavailable", 1),
    "relabel": ("B", 3, 0, "desk/south", 3, "verified", "verified", "verified", 1),
}


def validate_audits(data):
    keys = (
        "operation",
        "approved",
        "target_rows",
        "source",
        "committed",
        "local",
        "bound",
        "audit",
        "lookups",
    )
    expected = {case: dict(zip(keys, values, strict=True)) for case, values in AUDITS.items()}
    for case, record in expected.items():
        record["reported"] = {
            "revoked": [],
            "missing": [],
            "unavailable": [],
            "relabel": ["desk/north"],
        }.get(case, [record["source"]])
        record["inspection_versions"] = {
            "revoked": [None, None],
            "rotated": [1, 2],
        }.get(case, [1, 1])
    if json.dumps(data, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("Unexpected receipt audit evidence")
