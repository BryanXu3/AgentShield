"""Offline navigation, evidence integrity, saved fields and mobile layout checks."""

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[3]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from research.project_gate.grant import oracle, run  # noqa: E402
from scripts.verify_orders_view import fits, offline  # noqa: E402

LABELS = {"current": "正确", "wrong": "误发", "stop": "拦截", "review": "待核"}
TRIO = ("remote_open", "mirror_open", "board_first")


def selected(page, data, key):
    expect(page.locator("#viewer")).to_be_visible()
    expect(page.locator("#case")).to_have_value(key)
    expect(page.locator("#groups [aria-current]")).to_have_attribute("href", "#" + key)
    expect(page.locator("[type=password], #cp-login")).to_have_count(0)
    case = key in data["trials"]
    kind = "case" if case else "probe"
    row = data["trials" if case else "probes"][key]
    expect(page.locator("#command")).to_contain_text(f"--{kind} {key}")
    assert json.loads(page.locator("#record").text_content()) == {kind: key, **row}
    if case:
        for name in oracle.METHODS:
            button = page.locator(f'#paths [data-method="{name}"]')
            arm, effect = row["methods"][name], row["effects"][name]
            expect(button).to_have_attribute("data-effect", effect)
            expect(button.locator("b")).to_have_text(LABELS[effect])
            expect(button.locator("span").last).to_have_text(f"{len(arm['final']['rows'])} 条")
        expect(page.locator("#views")).to_be_hidden()
    else:
        expect(page.locator("#paths [aria-pressed=true]")).to_have_attribute("data-method", key)
        expect(page.locator("#written")).to_have_text(f"实存 {len(row['final']['rows'])} 条")
        expect(page.locator("#decision")).to_have_attribute(
            "data-effect", data["probe_effects"][key]
        )
        if key in TRIO:
            expect(page.locator("#views")).to_be_visible()
        else:
            expect(page.locator("#views")).to_be_hidden()
        if row.get("blocked"):
            expect(page.locator("#facts")).to_contain_text("等")
    fits(page)


def compare(page, data):
    for key, trial in data["trials"].items():
        page.locator("#case").select_option(key)
        selected(page, data, key)
        for name in oracle.METHODS:
            btn = page.locator(f'#paths [data-method="{name}"]')
            btn.press("Enter")
            expect(btn).to_have_attribute("aria-pressed", "true")
            effect = trial["effects"][name]
            expect(page.locator("#decision")).to_have_attribute("data-effect", effect)
            rows = trial["methods"][name]["final"]["rows"]
            value = "进行中 · 4/8 16:00" if rows else "未写入"
            expect(page.locator("#facts")).to_contain_text(value)
            fits(page)
    for key in data["probes"]:
        page.locator("#case").select_option(key)
        selected(page, data, key)
    page.locator("#case").select_option("board_first")
    selected(page, data, "board_first")
    page.locator("[data-final=true]").click()
    expect(page.locator("#paths b")).to_have_text(["未知"] * 3)
    expect(page.locator("#timeline")).not_to_contain_text("写入提交")
    expect(page.locator("#verdict")).to_contain_text("分不清")
    fits(page)
    page.locator("[data-final=false]").click()
    expect(page.locator("#paths b")).to_have_text(["误发", "误发", "正确"])
    for key in TRIO:
        page.locator(f"#paths [data-method={key}]").press("Enter")
        selected(page, data, key)
        rows = data["probes"][key]["between"]["rows"]
        expect(page.locator("#timeline li").nth(1)).to_contain_text(f"实存 {len(rows)} 条")
    page.locator("#contrast").click()
    selected(page, data, "revoke_first")
    page.locator("#next").click()
    selected(page, data, "board_rollback")
    page.go_back()
    selected(page, data, "revoke_first")
    page.locator("#prev").click()
    selected(page, data, "mirror_open")
    page.locator("#follow").click()
    selected(page, data, "between")


def totals(page, data):
    for button in page.locator("#scores button").all():
        method, effect = (button.get_attribute("data-" + attr) for attr in ("method", "effect"))
        keys = {key for key, row in data["trials"].items() if row["effects"][method] == effect}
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
    page.locator("#scores [data-method=mirror][data-effect=wrong]").click()
    page.locator('#matches a[href="#lag"]').click()
    selected(page, data, "lag")
    expect(page.locator("#paths [aria-pressed=true]")).to_have_attribute("data-method", "mirror")
    for item in page.locator("summary").all():
        item.click()
    fits(page)
    page.evaluate("() => {navigator.clipboard.writeText = async v => {window.copied=v}}")
    page.locator("#share").click()
    expect(page.locator("#notice")).to_contain_text("已复制")
    assert page.evaluate("window.copied") == "grant.html#lag"
    page.evaluate("() => {navigator.clipboard.writeText = async () => {throw Error('offline')}}")
    page.locator("#share").click()
    expect(page.locator("#notice input")).to_have_value("grant.html#lag")


def bad_data(page, url):
    for fragment in ("__proto__", "constructor", "between/other", "typo"):
        page.goto(url + "#" + fragment)
        expect(page.locator("#viewer")).to_be_hidden()
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#record")).to_be_empty()
    page.locator("#error a").click()
    expect(page.locator("#viewer")).to_be_visible()
    page.evaluate("GRANT_STUDY.probes.board_first.between.rows = []")
    page.goto(url + "#board_first")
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
    root = args.site.resolve(strict=True).as_uri() + "/"
    url = root + "grant.html"
    data = run.verify(run.load(run.CAPTURE))
    with sync_playwright() as driver:
        browser = (
            driver.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(driver, args.browser).launch()
        )
        for width in (1440, 850, 720, 390, 320):
            with offline(browser, width) as page:
                page.goto(root + "continuity.html#host_late")
                page.locator("#grant-link").click()
                selected(page, data, "between")
                page.locator("#skip").press("Enter")
                expect(page.locator("#case")).to_be_focused()
                compare(page, data)
                totals(page, data)
                bad_data(page, url)
                page.locator('footer a[href="continuity.html#host_late"]').click()
                expect(page.locator("#grant-link")).to_be_visible()
            with offline(browser, width) as page:
                for key in (*data["trials"], *data["probes"]):
                    page.goto(url + "#" + key)
                    page.reload()
                    selected(page, data, key)
            print(f"{width}px · 10 comparisons, 7 probes, links, evidence and error paths passed")
        browser.close()


if __name__ == "__main__":
    main()
