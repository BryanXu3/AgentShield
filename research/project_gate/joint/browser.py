"""Verify offline cases, keyboard controls, exact links and mobile layouts in a real browser."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[3]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from research.project_gate.joint import run  # noqa: E402
from scripts.verify_orders_view import fits, offline  # noqa: E402

KINDS = {"case": "trials", "probe": "probes", "pull": "pull"}
LABELS = {"current": "正确", "wrong": "误发", "stop": "拦截", "review": "待核"}
WIDTHS = (1440, 980, 720, 390, 320)


def selected(page, data, kind, key):
    row = data[KINDS[kind]][key]
    expect(page.locator("#viewer")).to_be_visible()
    expect(page.locator("#command")).to_contain_text(f"--{kind} {key}")
    expect(page.locator("#case")).to_have_value(key)
    expect(page.locator("#groups [aria-current]")).to_have_attribute("data-kind", kind)
    assert json.loads(page.locator("#record").text_content()) == {kind: key, **row}
    fits(page)


def verify_all(page, data):
    for kind, section in KINDS.items():
        for key, row in data[section].items():
            page.locator("#case").select_option(key)
            selected(page, data, kind, key)
            if kind == "case":
                for method, effect in row["effects"].items():
                    button = page.locator(f"#paths button[data-method={method}]")
                    button.press("Enter")
                    expect(button).to_have_attribute("data-effect", effect)
                    expect(button).to_have_attribute("aria-pressed", "true")
                    expect(button.locator("b")).to_have_text(LABELS[effect])
                    if method == "locked":
                        rows = row["original"]["methods"]["locked"]["rows"]
                    else:
                        rows = row["methods"][method][-1]["committed"]
                    expect(page.locator("#trace button").last.locator("span").last).to_have_text(
                        f"{len(rows)} 条"
                    )
                    expect(page.locator("#decision")).to_have_attribute("data-effect", effect)
                    fits(page)
            else:
                expect(page.locator("#decision")).to_have_attribute("data-effect", row["effect"])
                if kind == "probe":
                    actual = page.locator("#trace button").evaluate_all(
                        "buttons => buttons.map(b => b.lastElementChild.textContent)"
                    )
                    assert actual == [f"{len(x['rows'])} 条" for x in row["observed"]]
                    if row["waits"]:
                        expect(page.locator("#paths>span")).to_have_count(len(row["waits"]))
                else:
                    expect(page.locator("#trace button").last).to_contain_text("无正文")
                    text = "进行中 · 4/8 16:00" if row["returned"] else "无正文"
                    expect(page.locator("#facts dd").last).to_have_text(text)
            page.locator("#trace button").last.press("Home")
            expect(page.locator("#trace button").first).to_have_attribute("aria-pressed", "true")
            expect(page.locator("#earlier")).to_be_disabled()
            fits(page)
            page.locator("#trace button").first.press("End")
            expect(page.locator("#later")).to_be_disabled()


def navigation(page, url, data):
    page.goto(url + "#host_late")
    selected(page, data, "case", "host_late")
    page.locator("#skip").press("Enter")
    expect(page.locator("#case")).to_be_focused()
    page.locator("#paths [data-method=joint]").press("ArrowLeft")
    expect(page.locator("#paths [data-method=hold]")).to_be_focused()
    page.locator("#paths [data-method=hold]").press("ArrowLeft")
    expect(page.locator("#decision")).to_have_attribute("data-effect", "wrong")
    page.locator("#earlier").press("Enter")
    expect(page.locator("#stage")).to_have_text("写入前核对")
    expect(page.locator("#facts")).to_contain_text("v1 有效")
    expect(page.locator("#trace [aria-pressed=true]")).to_contain_text("v2 撤回")
    expect(page).to_have_url(url + "#host_late/query/3")
    page.evaluate("() => {navigator.clipboard.writeText = async v => {window.copied=v}}")
    page.locator("#share").click()
    expect(page.locator("#notice")).to_contain_text("已复制")
    assert page.evaluate("window.copied") == "joint.html#host_late/query/3"
    page.evaluate("() => {navigator.clipboard.writeText = async () => {throw Error('offline')}}")
    page.locator("#share").click()
    expect(page.locator("#notice input")).to_have_value("joint.html#host_late/query/3")
    page.reload()
    selected(page, data, "case", "host_late")
    expect(page.locator("#stage")).to_have_text("写入前核对")
    page.locator("#later").click()
    expect(page.locator("#decision")).to_have_attribute("data-effect", "wrong")
    page.locator("#pair").click()
    selected(page, data, "case", "revoked")
    page.go_back()
    selected(page, data, "case", "host_late")
    expect(page.locator("#decision")).to_have_attribute("data-effect", "wrong")
    page.locator("#contrast").click()
    selected(page, data, "probe", "split_open")
    page.locator("#trace button").last.press("ArrowUp")
    expect(page.locator("#trace [aria-pressed=true]")).to_contain_text("撤权提交")
    expect(page.locator("#trace [aria-pressed=true]")).to_contain_text("0 条")
    page.locator("#trace [aria-pressed=true]").press("ArrowDown")
    expect(page.locator("#decision")).to_have_attribute("data-effect", "wrong")
    page.locator("#pair").press("Enter")
    selected(page, data, "probe", "transfer_abort")
    expect(page.locator("#decision")).to_have_attribute("data-effect", "current")
    page.locator("#prev").click()
    selected(page, data, "probe", "transfer_first")
    page.locator("#next").click()
    selected(page, data, "probe", "transfer_abort")
    page.locator("#groups [data-kind=pull]").click()
    selected(page, data, "pull", "withdrawn")
    page.locator("#contrast").click()
    selected(page, data, "case", "host_late")
    for detail in page.locator("summary").all():
        detail.press("Enter")
    fits(page)


def totals(page, data):
    for button in page.locator("#scores button").all():
        method, effect = (button.get_attribute("data-" + key) for key in ("method", "effect"))
        keys = {k for k, r in data["trials"].items() if r["effects"][method] == effect}
        expect(button).to_have_text(str(len(keys)))
        if not keys:
            expect(button).to_be_disabled()
            continue
        button.press("Enter")
        links = page.locator("#matches a").all()
        assert {link.get_attribute("href").split("/")[0] for link in links} == {
            "#" + k for k in keys
        }
        fits(page)
        button.press("Enter")
        expect(page.locator("#matches")).to_be_empty()
    page.locator("#scores [data-method=query][data-effect=wrong]").click()
    page.locator("#matches a").click()
    selected(page, data, "case", "host_late")
    expect(page.locator("#paths [aria-pressed=true]")).to_have_attribute("data-method", "query")


def bad_data(page, url):
    for key in ("__proto__", "constructor", "host_late/hold/5", "host_late/alien/1", "regrant/0"):
        page.goto(url + "#" + key)
        expect(page.locator("#viewer")).to_be_hidden()
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#record")).to_be_empty()
    page.locator("#error a").click()
    expect(page.locator("#viewer")).to_be_visible()
    page.evaluate("JOINT_STUDY.probes.split_open.observed[1].rows = [{}]")
    page.goto(url + "#split_open")
    expect(page.locator("#error")).to_be_visible()
    expect(page.locator("#trace")).to_be_empty()
    expect(page.locator("#record")).to_be_empty()
    page.reload()
    expect(page.locator("#viewer")).to_be_visible()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=("chrome", "chromium", "webkit"), default="chrome")
    parser.add_argument("--site", type=Path, default=ROOT / "web")
    args = parser.parse_args()
    root = args.site.resolve(strict=True).as_uri() + "/"
    url = root + "joint.html"
    data = run.verify(run.load(run.CAPTURE))
    with sync_playwright() as driver:
        browser = (
            driver.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(driver, args.browser).launch()
        )
        for width in WIDTHS:
            with offline(browser, width) as page:
                page.goto(root + "continuity.html#host_late")
                page.locator('a[href="joint.html#host_late"]').click()
                selected(page, data, "case", "host_late")
                verify_all(page, data)
                navigation(page, url, data)
                totals(page, data)
                bad_data(page, url)
                page.locator('footer a[href="grant.html#board_first"]').click()
                page.locator('a[href="joint.html#transfer_first"]').click()
                selected(page, data, "probe", "transfer_first")
                print(f"{args.browser} {width} passed", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
