"""Regenerate the frozen input from the original Odoo dispatch. No Odoo runtime is used."""

import hashlib
from pathlib import Path

from research.project_gate import study
from research.project_gate.continuity import run as earlier
from research.project_gate.grant.board import Approved
from research.project_gate.run import load, match

HERE = Path(__file__).resolve().parent


def approved():
    prior = load(earlier.CAPTURE)["cases"]["trials"]["host_late"]
    match(prior["grants"], ["active", "revoked"], "Original host timing")
    job, grants = study.workflow()
    dispatch = prior["native"]["dispatch"]
    result = job.check(study.worker("A"), grants, lambda query: study.evidence(dispatch))
    match([result.fields], prior["methods"]["locked"]["rows"], "Original board projection")
    return Approved.freeze(job, result)


def instrument():
    files = [HERE / name for name in ("native.py", "schema.sql", "board.py", "fixture.py")]
    files.append(earlier.CAPTURE)
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
