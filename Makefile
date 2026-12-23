UV ?= uv
PYTHON ?= python3
RUN = $(UV) run --locked
PORT ?= 8770

.PHONY: t104 demo test lint verify-studies verify-console check

t104:
	PYTHONPATH=src $(PYTHON) scripts/learn_t104.py

demo:
	$(RUN) python scripts/control_plane.py --demo --port $(PORT)

test:
	$(RUN) pytest -ra

lint:
	$(RUN) ruff check src scripts tests research/commit_guard research/receipt_closure
	$(RUN) ruff format --check src scripts tests research/commit_guard research/receipt_closure
	@set -e; for file in web/*.js; do node --check "$$file"; done

verify-studies:
	$(RUN) python -I -S -B research/commit_guard/run.py --check
	$(RUN) python -I -S -B research/receipt_closure/run.py --check
	$(RUN) pytest tests/test_learn_t104.py tests/test_reply_experiment.py
	$(RUN) python scripts/verify_task_policy.py --check
	$(RUN) python scripts/study_return_binding.py --check
	$(RUN) python scripts/verify_receipt_recovery.py --check
	$(RUN) python scripts/study_event_arrival.py --check

verify-console:
	$(RUN) --group browser python scripts/verify_local_console.py
	$(RUN) --group browser python scripts/verify_demo.py

check: test lint verify-studies
