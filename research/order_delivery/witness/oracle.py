"""Expected observations written without importing the driver, verifier or SQLite."""

import json

# Each tuple is (operation, generation at commit, local number).
A = ["A", 1, 1]
B = ["B", 3, 1]
LATE_A = ["A", 3, 1]
SECOND_B = ["B", 3, 2]


def example(
    source,
    label,
    rows,
    baseline,
    claim,
    target,
    *,
    operation="B",
    registered="target",
    origin="north",
    same_domain=False,
    checks=(1, 1),
    reads=1,
):
    return {
        "operation": operation,
        "approval_epoch": {"A": 1, "B": 3}[operation],
        "source": source,
        "reported": [label, 1] if label else None,
        "north": rows,
        "registered": registered,
        "registered_origin": origin,
        "same_domain": same_domain,
        "baseline": {"result": baseline, "connector_reads": 0 if checks == (None,) else 1},
        "review": {"claim": claim, "target": target, "connector_reads": 0, "inbox_reads": reads},
        "inspection_versions": list(checks),
    }


EXPECTED = {
    "relabel": example("south", "north", [], "verified", "consistent", "not_observed"),
    "twins": example("south", "north", [B], "verified", "consistent", "committed"),
    "renumber": example(
        "south", "north", [A, SECOND_B], "verified", "number_mismatch", "committed"
    ),
    "foreign": example("south", "south", [B], "conflict", "conflict", "committed"),
    "match": example("north", "north", [B], "verified", "consistent", "committed"),
    "lost": example("north", None, [B], "not_observed", "missing", "committed"),
    "empty": example("north", None, [], "not_observed", "missing", "not_observed"),
    "locked": example("north", "north", [B], "verified", "consistent", "unavailable"),
    "revoked": example(
        "north", "north", [B], "denied", "withheld", "denied", checks=(None,), reads=0
    ),
    "rotated": example(
        "north",
        "north",
        [B],
        "authorization_changed",
        "withheld",
        "authorization_changed",
        checks=(1, 2),
    ),
    "historical": example(
        "north", "north", [A], "verified", "consistent", "committed", operation="A"
    ),
    "retired": example(
        "north", "north", [LATE_A], "conflict", "conflict", "conflict", operation="A"
    ),
    "alias": example(
        "south",
        "north",
        [],
        "verified",
        "consistent",
        "shared_source",
        registered="alias",
        origin="south",
        reads=0,
    ),
    "domain": example(
        "south",
        "north",
        [],
        "verified",
        "consistent",
        "shared_source",
        same_domain=True,
        reads=0,
    ),
    "misroute": example(
        "south",
        "north",
        [],
        "verified",
        "consistent",
        "conflict",
        registered="south_copy",
        origin="south",
    ),
    # Deliberate false confirmation. Separate inodes cannot establish independent custody.
    "shadow": example(
        "south",
        "north",
        [],
        "verified",
        "consistent",
        "committed",
        registered="south_copy",
    ),
}


def validate_case(case, row):
    # Avoid accepting True for the integer 1 and check every exported field.
    if json.dumps(row, sort_keys=True) != json.dumps(EXPECTED[case], sort_keys=True):
        raise ValueError(f"Observation differs from the independent table: {case}")


def validate(data):
    if tuple(data) != tuple(EXPECTED):
        raise ValueError("Incorrect replay cases or order")
    for case, row in data.items():
        validate_case(case, row)
