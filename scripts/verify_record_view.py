"""Exercise the public record-read fixture, including missing evidence and drift."""

import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
MODES = ("relabel", "reject", "partition", "unobserved")
ROUTES = ("cross", "reverse", "same", "limited", "revoked", "extra")
TENANTS = {None: "—", "north": "北区", "south": "南区"}
MARKS = {"pass": "通过", "review": "复核", "fail": "失败"}


def fits(page):
    assert page.evaluate("""() => document.documentElement.scrollWidth === innerWidth &&
    [...document.querySelectorAll('button,select,h1,th,td,code,a,.amount,dd')].every(node => {
        const r=node.getBoundingClientRect();
        if(!r.width)return true;
        return r.left>=-1 && r.right<=innerWidth+1 && node.scrollWidth<=node.clientWidth+1;
    })"""), page.url


def check(browser, site, width):
    page = browser.new_page(viewport={"width": width, "height": 820}, offline=True)
    page.set_default_timeout(4_000)
    failures = []
    attempts = []
    page.on("pageerror", lambda error: failures.append(error))
    page.on("request", lambda req: attempts.append(req.url))
    page.goto((site / "t104.html").as_uri() + "#misbound")
    fits(page)
    page.locator('a[href="read.html#relabel-cross"]').click()
    url = (site / "read.html").as_uri()
    expect(page.locator("#review")).to_be_visible()
    size = page.evaluate("history.length")
    data = json.loads((site / "read-data.js").read_text().partition(" = ")[2].removesuffix(";\n"))
    for mode in MODES:
        button = page.locator(f'[data-mode="{mode}"]')
        button.focus()
        page.keyboard.press("Enter")
        expect(button).to_have_attribute("aria-pressed", "true")
        fixture = data["traces"][mode]
        cells = page.locator("#costs tr.selected td").all_text_contents()
        costs = fixture["cost"]
        assert cells == [
            str(costs["selects"]),
            str(costs["wrong_releases"]),
            str(costs["refused_after_lookup"]),
            MARKS[fixture["reply"]],
            MARKS[fixture["full"]],
        ]
        for route in ROUTES:
            page.select_option("#route", route)
            expect(page).to_have_url(url + "#" + mode + "-" + route)
            events = fixture["paths"][route]
            expected = "pass"
            if mode == "unobserved":
                expected = "review"
            elif route in ("cross", "reverse", "limited"):
                expected = {"relabel": "fail", "reject": "hold", "partition": "pass"}[mode]
            expect(page.locator("#outcome")).to_have_class(expected)
            cards = page.locator("#events article")
            expect(cards).to_have_count(len(events))
            for card, item in zip(cards.all(), events, strict=True):
                expect(card).to_have_attribute("data-step", item["step"])
                values = card.locator("dd").all_text_contents()
                assert values[1:3] == [TENANTS[item["owner"]], TENANTS[item["binding"]]]
                if item["result"] != "released":
                    expect(card.locator(".amount b")).to_have_text("未交付")
                    expect(card.locator("code")).to_have_text(item["result"])
                elif item["step"] == "limited":
                    expect(card.locator(".amount b")).to_have_text("已入账")
                else:
                    expect(card.locator(".amount b")).to_have_text("¥4,200.00")
            fits(page)
    assert page.evaluate("history.length") == size
    page.reload()
    expect(page.locator("#outcome")).to_have_class("review")
    page.locator(".secondary").click()
    expect(page.locator("#method[open]")).to_be_visible()
    expect(page.locator("#method summary")).to_be_focused()
    expect(page.locator("#method code")).to_contain_text("acceptance/run.py --check")
    fits(page)
    page.locator("footer a").click()
    expect(page.locator("#review")).to_be_visible()
    for fragment in (
        "fake-cross",
        "partition-unknown",
        "relabel-cross-extra",
        "constructor-cross",
        "reject-__proto__",
    ):
        page.goto(url + "#" + fragment)
        expect(page.locator("#review")).to_be_hidden()
        expect(page.locator("#notice")).to_be_visible()
    page.goto(url + "#partition-cross")
    expect(page.locator("#outcome")).to_have_class("pass")
    delivery(page, data["delivery"], url, width)
    assert not failures, failures
    assert all(item.startswith("file:") for item in attempts), attempts
    page.close()


def delivery(page, report, url, width):
    page.locator("#tab-delivery").click()
    expect(page.locator("#inbox")).to_have_attribute("data-case", "revoke_first")
    expect(page.locator("#read-only")).to_be_hidden()
    page.locator(".delivery-explain a").click()
    expect(page.locator(".delivery-result")).to_have_class("delivery-result fail")
    page.go_back()
    expect(page.locator("#inbox")).to_have_attribute("data-case", "revoke_first")
    page.locator(".secondary").click()
    expect(page.locator("#delivery-method summary")).to_be_focused()
    menu = page.locator("#delivery-case")
    expect(menu.locator("option")).to_have_count(14)
    length = page.evaluate("history.length")
    for name, case in report["cases"].items():
        menu.select_option(name)
        expect(page).to_have_url(url + "#delivery/" + name)
        expect(page.locator("#inbox")).to_have_attribute("data-case", name)
        expect(page.locator("#delivery-cli")).to_contain_text("--case " + name)
        expect(page.locator("#delivery-groups [aria-current]")).to_have_count(1)
        expect(page.locator(".delivery-returns code")).to_have_text(case["outcomes"])
        expect(page.locator(".delivery-balance b")).to_have_text([f"{n} 行" for n in case["rows"]])
        assert (
            page.locator("[data-write]").evaluate_all("items=>items.map(item=>item.dataset.write)")
            == case["order"]
        )
        expect(page.locator("#delivery-query dd")).to_have_text(
            [str(case["selects"][k]) for k in ("selection", "current", "grant", "inbox")]
        )
        fits(page)
    if width == 320:
        page.evaluate(
            "() => {history.replaceState=()=>{throw new DOMException('rate', 'SecurityError')}}"
        )
        menu.select_option("rolled_back")
        expect(page).to_have_url(url + "#delivery/rolled_back")
    assert page.evaluate("history.length") == length
    selected = menu.input_value()
    page.locator("#tab-read").click()
    expect(page.locator("#outcome")).to_have_class("pass")
    page.locator("#tab-delivery").click()
    page.reload()
    expect(menu).to_have_value(selected)
    expect(page.locator("#inbox")).to_be_visible()
    for bad in (
        "unknown",
        "constructor",
        "__proto__",
        "commit_first/next",
        "lost_confirmation?arg",
    ):
        page.goto(url + "#delivery/" + bad)
        expect(page.locator("#notice")).to_be_visible()
        expect(page.locator("#review")).to_be_hidden()


def mismatches(browser, site):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        shutil.copytree(site / "assets", root / "assets")
        for name in ("read.html", "read.css", "resolution.css", "read.js"):
            shutil.copyfile(site / name, root / name)
        text = (site / "read-data.js").read_text()
        drift = text.replace('"owner":"south"', '"owner":"north"', 1)
        assert text != drift
        wrong_order = text.replace('["revoke","inbox"]', '["inbox","revoke"]', 1)
        assert wrong_order != text
        for payload in ("", drift, wrong_order):
            (root / "read-data.js").write_text(payload)
            page = browser.new_page(offline=True)
            page.goto((root / "read.html").as_uri())
            expect(page.locator("#notice")).to_be_visible()
            expect(page.locator("#review")).to_be_hidden()
            expect(page.locator("#events article")).to_have_count(0)
            page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", choices=["chrome", "chromium", "webkit"], default="chrome")
    parser.add_argument("--site", type=Path, default=WEB)
    args = parser.parse_args()
    target = args.site.resolve()
    with sync_playwright() as pw:
        browser = (
            pw.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(pw, args.browser).launch()
        )
        for width in (1440, 960, 768, 641, 580, 390, 320):
            check(browser, target, width)
            print(f"{width}px · 4 policies, 6 paths and 14 deliveries passed")
        mismatches(browser, target)
        browser.close()
