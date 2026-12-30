"""Check the browser workflow against a fresh loopback server and temporary identities."""

import argparse
import json
import logging
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from playwright.sync_api import sync_playwright
from verify_task_policy import loopback_origin

from agentshield_lab.platform.api import create_app


@contextmanager
def local_product(opa_url=None):
    with TemporaryDirectory(prefix="agentshield-browser-") as directory, socket.socket() as sock:
        root = Path(directory)
        app = create_app(root, opa_url=loopback_origin(opa_url) if opa_url else None)
        accounts = json.loads((root / "local-accounts.json").read_text())["accounts"]
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Temporary console did not start")
                time.sleep(0.05)
            yield origin, {a["username"]: a["password"] for a in accounts}
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def ready(page):
    page.locator('.cp-main > [role="status"]').wait_for(state="hidden")
    assert not page.locator(".cp-error").count(), page.locator(".cp-error").all_text_contents()


def submit(page, selector):
    page.locator(selector).click()
    ready(page)
    return json.loads(page.locator("#cp-output .cp-json").inner_text())


def tab(page, name):
    page.locator(f'.cp-tabs [data-tab="{name}"]').click()
    page.locator(f'.cp-tabs [data-tab="{name}"][aria-current="page"]').wait_for()


def check_views(page):
    for width in (1360, 768, 390, 320):
        page.set_viewport_size({"width": width, "height": 900})
        for name in (
            "sources",
            "incidents",
            "policies",
            "resources",
            "approvals",
            "audit",
            "overview",
        ):
            tab(page, name)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                name,
                width,
            )
    page.set_viewport_size({"width": 1360, "height": 900})


def main():
    logging.getLogger("presidio-analyzer").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opa-url", type=loopback_origin, help="Loopback OPA HTTP origin")
    origin_opa = parser.parse_args().opa_url
    engine = "opa" if origin_opa else "python-reference"
    errors = []
    with local_product(origin_opa) as (origin, accounts), sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome", headless=True)

        def new_page():
            page = browser.new_page(reduced_motion="reduce")
            page.set_default_timeout(8000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.url.startswith(origin + "/")
                    else route.abort()
                ),
            )
            return page

        def login(user):
            page = new_page()
            page.goto(origin + "/#platform")
            page.locator('#cp-login [name="username"]').fill(user)
            assert not page.locator("[data-oidc]").count()
            assert "企业身份登录未配置" in page.locator(".cp-login-panel").inner_text()
            page.locator('#cp-login [name="password"]').fill(accounts[user])
            page.click("#cp-login button")
            page.locator("[data-logout]").wait_for()
            ready(page)
            return page

        public = new_page()
        public.goto(origin + "/t104.html#misbound")
        assert "第 3 步" in public.inner_text("#difference")
        public.click("#difference")
        assert "tool_return_binding_mismatch" in public.inner_text("#trace .pointed")
        public.click('a[href="read.html#relabel-cross"]')
        public.locator("#outcome.fail").wait_for()
        public.click('button[data-mode="partition"]')
        public.locator("#outcome.pass").wait_for()
        public.goto(origin)
        public.locator("#cp-login").wait_for()
        assert [link.get_attribute("href") for link in public.locator(".cp-evidence a").all()] == [
            "/joint.html#host_late",
            "/continuity.html#silent",
            "/project.html#reassigned",
            "/witness.html#relabel",
            "/verification.html#wrong-region",
            "/t104.html#normal",
        ]
        assert public.locator(".cp-preview-result strong").all_text_contents() == [
            "接收端已收到",
            "入队前拦下",
        ]
        public.locator('[data-preview="lost-ack"]').click()
        assert public.locator(".cp-preview-foot a").last.get_attribute("href") == (
            "/verification.html#receipt-recovery"
        )
        assert public.locator(".cp-policy-link").get_attribute("href") == (
            "/policy-lab.html#case/37"
        )
        assert public.locator(".cp-policy-link > svg").bounding_box()["width"] <= 24
        assert public.locator(".cp-return-link").get_attribute("href") == (
            "/return-binding.html#swap"
        )
        assert public.locator(".cp-return-link > svg").bounding_box()["width"] <= 24
        assert public.locator(".cp-arrival-link").get_attribute("href") == "/arrival.html#ABEDC-14"
        assert public.locator(".cp-arrival-link > svg").bounding_box()["width"] <= 24
        assert "工单仍打开" in public.locator(".cp-preview p").inner_text()
        public.locator('[data-preview="policy-changed"]').click()
        assert public.locator(".cp-preview-result strong").last.inner_text() == "投递前取消"
        public.route("**/api/platform/status", lambda r: r.fulfill(status=503, json={}))
        public.reload()
        public.wait_for_selector("[data-retry]")
        public.route(
            "**/api/platform/status",
            lambda r: r.fulfill(json={"local_login": False, "oidc_login": True}),
        )
        public.click("[data-retry]")
        public.wait_for_selector("[data-oidc]")
        assert not public.locator("#cp-login").count()
        public.close()

        operator, reviewer = login("operator"), login("reviewer")
        assert not reviewer.locator("[data-demo]").count()
        tab(reviewer, "policies")
        assert not reviewer.locator("#cp-policy").count()
        tab(reviewer, "resources")
        assert reviewer.input_value("#cp-grant select") == "investigation"
        assert not reviewer.locator("#cp-knowledge").count()
        assert reviewer.locator("#cp-read button").is_disabled()
        assert not reviewer.locator("#cp-model").count()

        result = submit(operator, "[data-demo]")
        assert sum(r["incidents"] for r in result["outputs"]) >= 2
        tab(operator, "incidents")
        assert not operator.locator("#cp-model").count()
        chain = operator.locator('.cp-incident:has-text("login_bulk_external_egress")')
        assert chain.locator(".cp-chain strong").all_text_contents() == [
            "异常登录",
            "批量读取或导出",
            "外部流量",
        ]
        assert "末条事件" in chain.inner_text()
        result = submit(
            operator, '.cp-incident:has-text("login_bulk_external_egress") [data-investigate]'
        )
        assert "调查引用已逐项匹配 · 3 条 · 未执行处置" in chain.inner_text()
        assert result["effects"] == [] and len(result["citations"]) == 3
        tab(operator, "resources")
        assert operator.locator("#cp-read button").is_disabled()
        operator.select_option("#cp-grant [name=profile]", "refund")
        grant = submit(operator, "#cp-grant button")["grant"]
        assert operator.input_value("#cp-read [name=grant_id]") == grant["id"]
        operator.select_option("#cp-read [name=tool]", "search_knowledge")
        assert json.loads(operator.input_value("#cp-read textarea"))["query"] == "退款"
        operator.select_option("#cp-read [name=tool]", "query_customer")
        result = submit(operator, "#cp-read button")
        assert result["allowed"] and result["policy"]["engine"] == engine
        derived = submit(operator, "#cp-derive button")
        assert derived["parents"] == [result["object"]["id"]]
        tab(operator, "approvals")
        assert json.loads(operator.input_value("#cp-action textarea")) == [derived["id"]]
        request = submit(operator, "#cp-action button")
        assert request["status"] == "pending"
        assert not operator.locator("[data-review]").count()
        submit(reviewer, "[data-refresh]")
        tab(reviewer, "approvals")
        submit(reviewer, '[data-approve="true"]')
        assert not reviewer.locator("[data-execute]").count()
        submit(operator, "[data-refresh]")
        receipt = submit(operator, "[data-execute]")
        assert receipt["state"] == "delivered"
        assert submit(operator, "[data-execute]")["id"] == receipt["id"]
        check_views(operator)
        tab(operator, "audit")
        for action in ("audit", "spans", "investigations"):
            assert isinstance(submit(operator, f'[data-load="{action}"]'), list)
        operator.route("**/api/platform/snapshot", lambda r: r.fulfill(status=401, json={}))
        operator.click("[data-refresh]")
        operator.wait_for_selector("#cp-login")
        assert not operator.locator("#cp-output").count()
        assert "登录已失效" in operator.inner_text(".cp-error")
        reviewer.click("[data-logout]")
        reviewer.wait_for_selector("#cp-login")
        browser.close()
    assert not errors, errors
    print(f"HTTP console, seven views, two identities and read-only replay passed ({engine}).")


if __name__ == "__main__":
    main()
