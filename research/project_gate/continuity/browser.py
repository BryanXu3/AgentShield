"""Check the synthetic Project replay offline, including desktop and phone widths."""

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[3]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from research.project_gate.continuity import run  # noqa: E402
from scripts.verify_orders_view import fits, offline  # noqa: E402

LABELS = {"current": "正确", "wrong": "误发", "stale": "过期", "stop": "拦截", "review": "待核"}


def selected(page, key, row):
    expect(page.locator("#viewer")).to_be_visible()
    expect(page.locator("#case")).to_have_value(key)
    expect(page.locator("[type=password], #cp-login")).to_have_count(0)
    expect(page.locator("#groups [aria-current]")).to_have_attribute("href", "#" + key)
    expect(page.locator("#paths button")).to_have_count(3)
    for method, result in row["methods"].items():
        button = page.locator(f'#paths [data-method="{method}"]')
        effect = row["effects"][method]
        expect(button).to_have_attribute("data-effect", effect)
        expect(button.locator("b")).to_have_text(LABELS[effect])
        if result["rows"]:
            fields = result["rows"][0]
            local = datetime.fromisoformat(fields["date_deadline"]) + timedelta(hours=8)
            assert fields["state"] == "01_in_progress"
            expect(button.locator("span")).to_have_text(
                f"进行中 · {local.month}/{local.day} {local:%H:%M}"
            )
        else:
            expect(button.locator("span")).to_have_text("未写入")
    expect(page.locator("#command")).to_contain_text("--case " + key)
    assert json.loads(page.locator("#record").text_content()) == {"case": key, **row}
    fits(page)


def compare(page, key, row):
    selected(page, key, row)
    for method in run.METHODS:
        button = page.locator(f'#paths [data-method="{method}"]')
        button.press("Enter")
        expect(button).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#decision")).to_have_attribute("data-effect", row["effects"][method])
        expected = "已写入 1 条" if row["methods"][method]["rows"] else "未写入"
        expect(page.locator("#written")).to_have_text(expected)
        fits(page)
    if key == "silent":
        expect(page.locator("#facts")).to_contain_text("第 1 版 → 第 3 版")
        expect(page.locator("#timeline")).to_contain_text("小周")
        page.locator("[data-view=gate]").click()
        expect(page.locator("#timeline li")).to_have_count(2)
        expect(page.locator("#timeline")).not_to_contain_text("小周")
        page.locator("[data-view=full]").click()
        expect(page.locator("#timeline li")).to_have_count(4)
        page.locator("#contrast").click()
        expect(page.locator("#decision")).to_have_attribute("data-effect", "wrong")
        expect(page.locator("#facts")).to_contain_text("第 1 条")
        page.locator("#contrast").click()
    if key == "duplicate":
        expect(page.locator("#facts")).to_contain_text("写入 → 已存在")
    if key == "host_late":
        expect(page.locator("#facts")).to_contain_text("有效 → 已撤回")
    if key == "late_deadline":
        expect(page.locator("#timeline")).to_contain_text("4/9 16:00")
        expect(page.locator("#timeline")).to_contain_text("4/8 16:00")


def exercise(page, root, data, local):
    trials = data["trials"]
    if local:
        page.goto(root + "index.html")
        page.locator('a[href="continuity.html#silent"]').click()
        selected(page, "silent", trials["silent"])
    page.goto(root + "project.html#reassigned")
    page.locator('#study a[href="continuity.html#silent"]').click()
    selected(page, "silent", trials["silent"])
    page.goto(root + "project.html#board/silent")
    page.locator("#continuation").click()
    selected(page, "silent", trials["silent"])
    page.locator("#skip").press("Enter")
    expect(page.locator("#case")).to_be_focused()
    for key, row in trials.items():
        page.locator("#case").select_option(key)
        compare(page, key, row)
    page.locator("#prev").click()
    selected(page, "incomplete", trials["incomplete"])
    page.locator("#next").click()
    selected(page, "host_late", trials["host_late"])
    page.go_back()
    selected(page, "incomplete", trials["incomplete"])
    for button in page.locator("#scores button").all():
        method = button.get_attribute("data-method")
        effect = button.get_attribute("data-effect")
        keys = {key for key, row in trials.items() if row["effects"][method] == effect}
        expect(button).to_have_text(str(len(keys)))
        if not keys:
            expect(button).to_be_disabled()
            continue
        button.press("Enter")
        links = page.locator("#matches a").all()
        assert {link.get_attribute("href") for link in links} == {"#" + key for key in keys}
        fits(page)
        button.press("Enter")
        expect(page.locator("#matches")).to_be_empty()
    page.locator("#scores [data-method=locked][data-effect=wrong]").click()
    page.locator("#matches a").click()
    selected(page, "host_late", trials["host_late"])
    for key, lock in data["locks"].items():
        page.locator(f"[data-order={key}]").click()
        expect(page.locator("#lock-result")).to_contain_text(lock["blocked_sqlstate"])
        expect(page.locator("#lock-result")).to_contain_text(f"实存 {len(lock['rows'])} 条")
        fits(page)
    for item in page.locator("summary").all():
        item.click()
    assert json.loads(page.locator("#lock-record").inner_text()) == data["locks"]
    fits(page)
    page.evaluate("() => {navigator.clipboard.writeText = async value => {window.copied=value}}")
    page.locator("#share").click()
    expect(page.locator("#notice")).to_contain_text("已复制")
    assert page.evaluate("window.copied") == "continuity.html#host_late"
    page.evaluate("() => {navigator.clipboard.writeText = async () => {throw Error('offline')}}")
    page.locator("#share").click()
    expect(page.locator("#notice input")).to_have_value("continuity.html#host_late")


def invalid(page, url):
    for key in ("__proto__", "constructor", "silent/extra", "unregistered"):
        page.goto(url + "#" + key)
        expect(page.locator("#viewer")).to_be_hidden()
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#record")).to_be_empty()
    page.locator("#error a").click()
    expect(page.locator("#viewer")).to_be_visible()
    page.evaluate("CONTINUITY.trials.silent.methods.locked.attempts[0].facts.ended=null")
    page.goto(url + "#stable")
    expect(page.locator("#error")).to_be_visible()
    expect(page.locator("#paths")).to_be_empty()
    expect(page.locator("#record")).to_be_empty()
    page.reload()
    expect(page.locator("#viewer")).to_be_visible()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=("chrome", "chromium", "webkit"), default="chrome")
    parser.add_argument("--site", type=Path, default=ROOT / "web")
    args = parser.parse_args()
    site = args.site.resolve(strict=True)
    root = site.as_uri() + "/"
    url = root + "continuity.html"
    data = run.verify(run.load(run.CAPTURE))
    with sync_playwright() as driver:
        browser = (
            driver.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(driver, args.browser).launch()
        )
        for width in (1440, 850, 720, 390, 320):
            with offline(browser, width) as page:
                exercise(page, root, data, site == ROOT / "web")
                invalid(page, url)
            with offline(browser, width) as page:
                for key, row in data["trials"].items():
                    page.goto(url + "#" + key)
                    page.reload()
                    selected(page, key, row)
                    expect(page.locator("#decision")).to_have_attribute(
                        "data-effect", row["effects"]["locked"]
                    )
            print(
                f"{width}px · direct links, 18 cases, 3 policies, counts, locks and errors passed"
            )
        browser.close()


if __name__ == "__main__":
    main()
