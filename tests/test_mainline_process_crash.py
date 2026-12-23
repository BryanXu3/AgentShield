"""Exercise real process death instead of labelling a thread smoke as a crash test."""

import pytest

from scripts.run_outbox_crash_audit import PHASES, run_case


@pytest.mark.parametrize("phase", PHASES)
def test_real_process_death_preserves_delivery_uncertainty(tmp_path, phase):
    row = run_case(tmp_path / phase, phase)
    assert row["worker_exitcode"] != 0
    assert row["checks_passed"]
