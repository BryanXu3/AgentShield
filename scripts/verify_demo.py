"""Exercise the disposable console and its offline experiment pages in Chrome."""

import logging
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright
from verify_local_console import ready, submit, tab

from agentshield_lab.platform.demo_console import demo_app

WEB = Path(__file__).resolve().parents[1] / "web"
PAGES = {
    "t104.html#misbound": "#scenario-title",
    "t104.html#misbound/vs/extra-field": "#metrics",
    "continuity.html#silent": "#decision[data-effect=stop]",
    "continuity.html#host_late": "#decision[data-effect=wrong]",
    "joint.html#host_late": "#decision[data-effect=stop]",
    "joint.html#split_open": "#decision[data-effect=wrong]",
    "joint.html#after_decision": "#decision[data-effect=late]",
    "grant.html#between": "#decision[data-effect=stop]",
    "grant.html#board_first": "#decision[data-effect=current]",
    "project.html#reassigned": ".path[data-method=recheck][data-effect=stop]",
    "project.html#board/silent": ".path[data-method=conditional][data-effect=wrong]",
    "witness.html#relabel": "#target-result[data-status=not_observed]",
    "witness.html#shadow": "#finding.failure",
    "orders.html#wide_rows": "#order-counts",
    "orders.html#control/old_cached_value": "[data-state='false']",
    "policy-lab.html#case/37": "#lab",
    "return-binding.html#swap": "#binding",
    "arrival.html#ABEDC-14": "#arrival",
    "resolution.html#before_commit-regrant": "#decision-title",
    "resolution.html#stop-DS": "#order-title",
    "resolution.html#ticket-pep_only": "#ticket-select",
    "verification.html#wrong-region": "#case-title",
    "verification.html#receipt-recovery?case=concurrent": "#rr-result",
}


@contextmanager
def server():
    with demo_app() as app, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(app, log_level="warning", proxy_headers=False, access_log=False)
        service = uvicorn.Server(config)
        worker = threading.Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 15
            while not service.started:
                if not worker.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Temporary console unavailable")
                time.sleep(0.05)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}/"
        finally:
            service.should_exit = True
            worker.join(timeout=10)
            assert not worker.is_alive()


def check_approval(page, origin):
    page.goto(origin + "#platform")
    page.wait_for_selector(".cp-demo a")
    ready(page)
    assert len(page.locator(".cp-evidence a").all()) == 9
    assert page.locator('.cp-evidence [href="/joint.html#host_late"]').count() == 1
    assert page.locator('.cp-evidence [href="/continuity.html#silent"]').count() == 1
    assert page.locator('.cp-evidence [href="/project.html#reassigned"]').count() == 1
    assert page.locator('.cp-evidence [href="/witness.html#relabel"]').count() == 1
    tab(page, "approvals")
    assert page.locator("[data-review]").count() == 0
    page.locator(".cp-demo a").click()
    page.wait_for_selector('.cp-demo a[href="/#platform"]')
    tab(page, "approvals")
    submit(page, '[data-approve="true"]')
    assert not page.locator("[data-execute]").count()
    page.locator(".cp-demo a").click()
    page.wait_for_selector('.cp-demo a[href*="view=reviewer"]')
    tab(page, "approvals")
    receipt = submit(page, "[data-execute]")
    assert receipt["state"] == "delivered"
    assert submit(page, "[data-execute]")["id"] == receipt["id"]


def main():
    logging.getLogger("presidio-analyzer").setLevel(logging.WARNING)
    errors = []
    with server() as origin, sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(reduced_motion="reduce")
        page.set_default_timeout(8000)
        allowed = (origin, WEB.as_uri() + "/")
        page.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(allowed) else route.abort()
            ),
        )
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("response", lambda r: errors.append(str(r.status)) if r.status >= 400 else None)
        check_approval(page, origin)
        for base in allowed:
            for path, selector in PAGES.items():
                page.goto(base + path)
                page.wait_for_selector(selector)
                if path.endswith("#wrong-region") and base == origin:
                    page.click("#replay")
                    page.wait_for_selector('#run-status[data-state="match"]')
                for width in (1360, 390):
                    page.set_viewport_size({"width": width, "height": 880})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                        path,
                        width,
                    )
        browser.close()
    assert not errors, errors
    print("Disposable approval, receipt lookup, live replay and offline pages passed.")


if __name__ == "__main__":
    main()
