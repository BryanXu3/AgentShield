"""Exercise the offline delivery replay and compare every visible checkpoint with the evidence."""

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from research.order_delivery.oracle import read_snapshot, recount  # noqa: E402
from scripts.verify_orders_view import offline  # noqa: E402

ADMIN = {"none": "未提出", "source_only": "仅撤角色", "pending": "等待确认", "confirmed": "已确认"}
SENDER = {
    "queued": "已入队",
    "in_flight": "在途中",
    "withheld": "未发送",
    "unknown": "结果未知",
    "refused": "本次被拒",
    "delivered": "确认送达",
}
GATE = {1: "第 1 代 · 有效", 2: "第 2 代 · 停收", 3: "第 3 代 · 重授"}


def fits(page):
    clipped = page.evaluate("""() => {
        const selector = 'a,button,h1,h2,p,summary,tbody th,td,dl,code,pre,select';
        const nodes = [...document.querySelectorAll(selector)];
        return nodes.filter(el => {
            const box = el.getBoundingClientRect();
            return box.width && (box.left < -1 || box.right > innerWidth+1 ||
                (el.clientWidth && el.clientWidth+1 < el.scrollWidth));
        }).map(el => [el.outerHTML.slice(0, 75),el.clientWidth,el.scrollWidth]);
    }""")
    assert not clipped, (page.url, clipped)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def checkpoints(page, data, url):
    for key, runs in (data["orders"] | data["controls"]).items():
        page.locator("#scenario").select_option(key)
        expect(page.locator("#steps")).to_have_attribute("data-key", key)
        raw = page.locator("#evidence pre")
        assert json.loads(raw.text_content()) == {key: runs}
        for i, point in enumerate(runs["recheck"]):
            step = point["step"]
            button = page.locator(f'#steps [data-step="{step}"]')
            button.press("Enter")
            expect(button).to_have_attribute("aria-pressed", "true")
            expect(page).to_have_url(url + f"#{key}/{step}")
            actual = page.locator("#observations tbody tr").evaluate_all("""rows =>
                Object.fromEntries(rows.map(row => [row.dataset.method, [
                    row.dataset.result,
                    ...Array.from(row.querySelectorAll('td span,td small'), e => e.textContent)
                ]]))""")
            expected = {}
            for method, run in runs.items():
                pt = run[i]
                expected[method] = [
                    pt["result"],
                    "可读 1 行" if pt["access"] == "row" else "拒绝 42501",
                    f"源库第 {pt['source']} 代",
                    ADMIN[pt["revocation"]],
                    GATE[pt["recipient"]],
                    f"{pt['rows']} 行",
                    SENDER[pt["sender"]],
                ]
            assert actual == expected, (key, step, actual)
            fits(page)


def matrix(page, data, url):
    page.goto(url + "#PRDFA/D")
    expect(page.locator("#scenario")).to_have_value("PRDFA")
    for rule, metric in (
        ("request", "after_request"),
        ("source", "after_revoke"),
        ("ack", "after_confirmation"),
    ):
        button = page.locator(f'#boundary [data-rule="{rule}"]')
        button.click()
        expect(button).to_have_attribute("aria-pressed", "true")
        for method, counts in recount(data).items():
            row = page.locator(f'#grid [data-method="{method}"]')
            n = counts[metric]
            expect(row.locator("b")).to_have_text("不适用" if n is None else f"{n} / 10")
            actual = row.locator("a").evaluate_all("links => links.map(a => [a.hash, a.className])")
            expected = []
            for key, case in data["orders"].items():
                delivery = next(pt for pt in case[method] if pt["step"] == "D")
                past = {
                    "source": delivery["access"] == "42501",
                    "request": delivery["revocation"] != "none",
                    "ack": delivery["revocation"] == "confirmed",
                }
                state = "empty"
                if n is None:
                    state = "na"
                elif delivery["rows"]:
                    state = "late" if past[rule] else "early"
                suffix = "" if rule == "source" else "/" + rule
                expected.append([f"#{key}/D{suffix}", state])
            assert actual == expected, (method, rule, actual)
        fits(page)
    link = page.locator('#grid [data-method="barrier"] [aria-current]')
    link.press("ArrowRight")
    page.keyboard.press("Enter")
    expect(page).to_have_url(url + "#PRFDA/D/ack")
    expect(page.locator("#scenario")).to_have_value("PRFDA")
    page.go_back()
    expect(page.locator("#scenario")).to_have_value("PRDFA")
    expect(page.locator('[data-rule="ack"]')).to_have_attribute("aria-pressed", "true")
    page.reload()
    expect(page.locator('[data-rule="ack"]')).to_have_attribute("aria-pressed", "true")


def navigate(page, url):
    page.goto(url + "#delivery_after/V/ack")
    page.reload()
    step = page.locator('#steps [aria-pressed="true"]')
    expect(step).to_have_attribute("data-step", "V")
    expect(page.locator("#observations")).to_contain_text("结果未知")
    step.press("ArrowRight")
    expect(step).to_have_attribute("data-step", "I")
    expect(step).to_be_focused()
    expect(page.locator("#observations")).to_contain_text("确认送达")
    step.press("Home")
    expect(page.locator("#back")).to_be_disabled()
    step.press("End")
    expect(page.locator("#forward")).to_be_disabled()
    page.locator("#back").click()
    expect(step).to_have_attribute("data-step", "A")
    page.locator("#forward").click()
    expect(step).to_have_attribute("data-step", "D")
    page.locator("#contrast").click()
    expect(page).to_have_url(url + "#delivery_before/U/ack")
    page.locator('#highlights [data-key="old_grant"]').click()
    expect(page).to_have_url(url + "#old_grant/D/ack")
    page.evaluate("""() => Object.defineProperty(navigator, 'clipboard', {
        value: {writeText: async text => {window.copied = text}}
    })""")
    page.locator("#share").click()
    expect(page.locator("#share-result")).to_contain_text("已复制")
    assert page.evaluate("window.copied") == "delivery.html#old_grant/D/ack"
    page.evaluate("() => {navigator.clipboard.writeText = () => Promise.reject()}")
    page.locator("#share").click()
    expect(page.locator("#share-result input")).to_have_value("delivery.html#old_grant/D/ack")
    for summary in page.locator(".more summary").all():
        summary.click()
    fits(page)


def errors(page, url):
    for fragment in (
        "unknown",
        "__proto__",
        "PRDFA/",
        "PRDFA/I",
        "PRDFA/D/none",
        "PRDFA/D/source/x",
        "old_grant/D/constructor",
    ):
        page.goto(url + "#" + fragment)
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#delivery")).to_be_hidden()
    page.locator("#error a").click()
    expect(page.locator("#delivery")).to_be_visible()
    for mutation in (
        "ORDER_DELIVERY.orders.PRDFA.barrier[3].rows = true",
        "delete ORDER_DELIVERY.controls.reordered",
        "window.ORDER_DELIVERY = null",
    ):
        page.evaluate(mutation)
        page.goto(url + "#PRFDA/D")
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#delivery")).to_be_hidden()
        expect(page.locator("#observations tr")).to_have_count(0)
        page.goto(url + "#PRDFA/D")
        page.reload()
        expect(page.locator("#delivery")).to_be_visible()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--site", type=Path, default=ROOT / "web")
    parser.add_argument("--browser", choices=("chrome", "chromium", "webkit"), default="chrome")
    args = parser.parse_args()
    url = (args.site / "delivery.html").resolve(strict=True).as_uri()
    start = (args.site / "orders.html").resolve(strict=True).as_uri()
    data = read_snapshot()
    with sync_playwright() as pw:
        browser = (
            pw.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(pw, args.browser).launch()
        )
        for width in (1360, 820, 390, 320):
            with offline(browser, width) as page:
                page.goto(start + "#handoff/queue_first")
                page.locator("#delivery-open").click()
                expect(page).to_have_url(url + "#PRDFA/D")
                page.locator("#skip").press("Enter")
                expect(page.locator("#scenario")).to_be_focused()
                checkpoints(page, data, url)
                matrix(page, data, url)
                navigate(page, url)
                errors(page, url)
            print(f"{width}px · 23 schedules, all checkpoints and three boundaries passed")
        browser.close()


if __name__ == "__main__":
    main()
