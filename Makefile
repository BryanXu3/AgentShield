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
	$(RUN) ruff check src scripts tests examples/record_read research/commit_guard research/receipt_closure research/sender_resolution research/conditional_stop research/ticket_delivery research/order_delivery research/project_gate
	$(RUN) ruff format --check src scripts tests examples/record_read research/commit_guard research/receipt_closure research/sender_resolution research/conditional_stop research/ticket_delivery research/order_delivery research/project_gate
	@set -e; for file in web/*.js; do node --check "$$file"; done

verify-studies:
	$(RUN) python -I -S -B research/project_gate/joint/run.py --check
	$(RUN) python -I -S -B research/project_gate/grant/run.py --check
	$(RUN) python -I -S -B research/project_gate/continuity/run.py --check
	$(RUN) python -I -S -B research/project_gate/run.py --check
	$(RUN) python -I -S -B examples/record_read/quickstart.py
	$(RUN) python -I -S -B examples/record_read/run.py --check
	$(RUN) python -I -S -B examples/record_read/postgres/verify.py
	$(RUN) python -I -S -B examples/record_read/postgres/freshness/verify.py
	$(RUN) python -I -S -B examples/record_read/postgres/handoff/verify.py
	$(RUN) python -I -S -B research/order_delivery/oracle.py
	$(RUN) python -I -S -B research/order_delivery/renewal/run.py --check
	$(RUN) python -I -S -B research/order_delivery/renewal/audit.py --check
	$(RUN) python -I -S -B research/order_delivery/witness/run.py --check
	$(RUN) python -I -S -B examples/record_read/postgres/export_web.py --check
	$(RUN) python -I -S -B examples/record_read/selection/run.py --check
	$(RUN) python -I -S -B examples/record_read/acceptance/export_view.py --check
	$(RUN) python -I -S -B examples/record_read/delivery/run.py --check
	$(RUN) python -I -S -B examples/record_read/delivery/test_delivery.py
	$(RUN) python -I -S -B research/commit_guard/run.py --check
	$(RUN) python -I -S -B research/receipt_closure/run.py --check
	$(RUN) python -I -S -B research/sender_resolution/run.py --check
	$(RUN) python -I -S -B research/conditional_stop/run.py --check
	$(RUN) python -I -S -B research/ticket_delivery/run.py --check
	$(RUN) python -I -S -B research/ticket_delivery/inspection/run.py --check
	$(RUN) python -I -S -B research/ticket_delivery/recovery/run.py --check
	$(RUN) python -I -S -B research/ticket_delivery/handoff/run.py --check
	$(RUN) python -I -B research/ticket_delivery/mcp_handoff/run.py --check
	$(RUN) python -I -B research/ticket_delivery/mcp_handoff/test_mcp_handoff.py
	$(RUN) python -I -S -B research/sender_resolution/export_view.py --check
	$(RUN) pytest tests/test_learn_t104.py tests/test_reply_experiment.py
	$(RUN) python scripts/verify_task_policy.py --check
	$(RUN) python scripts/study_return_binding.py --check
	$(RUN) python scripts/verify_receipt_recovery.py --check
	$(RUN) python scripts/study_event_arrival.py --check

verify-console:
	$(RUN) --group browser python research/project_gate/joint/browser.py
	$(RUN) --group browser python research/project_gate/grant/browser.py
	$(RUN) --group browser python research/project_gate/continuity/browser.py
	$(RUN) --group browser python research/project_gate/browser.py
	$(RUN) --group browser python scripts/verify_ticket_pairs.py
	$(RUN) --group browser python scripts/verify_orders_view.py
	$(RUN) --group browser python examples/record_read/postgres/handoff/browser.py
	$(RUN) --group browser python research/order_delivery/browser.py
	$(RUN) --group browser python research/order_delivery/renewal/browser.py
	$(RUN) --group browser python research/order_delivery/witness/browser.py
	$(RUN) --group browser python scripts/verify_record_view.py
	$(RUN) --group browser python scripts/verify_resolution_view.py
	$(RUN) --group browser python scripts/verify_local_console.py
	$(RUN) --group browser python scripts/verify_demo.py

check: test lint verify-studies
