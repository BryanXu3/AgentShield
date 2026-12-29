"""Check all 240 selectable observations against the independently validated local evidence."""

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from research.order_delivery.renewal import oracle  # noqa: E402
from scripts.verify_orders_view import fits, offline  # noqa: E402


def inspect_trials(page, data, url):
    for history, cases in data.items():
        page.locator(f'button[data-history="{history}"]').click()
        expect(page.locator(f'button[data-history="{history}"]')).to_have_attribute(
            "aria-pressed", "true"
        )
        for order, runs in cases.items():
            page.locator("#order").select_option(order)
            root = f"{url}#{history}/{order}"
            expect(page).to_have_url(root)
            expect(page.locator("#matrix .track:not(.headings) button")).to_have_count(20)
            raw = page.locator("#evidence pre")
            expect(raw).to_contain_text(f'"order": "{order}"')
            assert json.loads(raw.text_content()) == {
                "history": history,
                "order": order,
                "runs": runs,
            }
            for method, run in runs.items():
                row = page.locator(f'#matrix [data-method="{method}"]')
                expect(row.locator(".inbox b")).to_have_text(run[-1]["inbox"])
                for point in run[-5:]:
                    step = point["step"]
                    button = row.locator(f'[data-step="{step}"]')
                    button.press("Enter")
                    expect(button).to_have_attribute("aria-pressed", "true")
                    expect(page).to_have_url(f"{root}/{method}/{step}")
                    assert page.locator("#chain dd").all_text_contents() == [
                        "同步通知"
                        if step == "N"
                        else step.upper() + (" · 第 1 代" if step in "Aa" else " · 第 3 代"),
                        "第 2 代 · 停收" if point["epoch"] == 2 else "第 3 代 · 启用",
                        "请求 " + point["owner"] if point["owner"] else "无回执",
                        "、".join(point["inbox"]) or "空",
                    ]
            fits(page)


def controls(page, url, counts):
    for method, expected in counts.items():
        observed = page.locator(f'#counts [data-method="{method}"] td').all_text_contents()
        assert [int(t) for t in observed] == list(expected.values())[1:]
    page.locator('#counts [data-method="epoch_body"] a').last.click()
    expect(page).to_have_url(url + "#posted/NAB/epoch_body/B")
    expect(page.locator("#explain")).to_contain_text("回执属于 A")
    page.locator("#compare").click()
    expect(page).to_have_url(url + "#posted/NAB/epoch_operation/B")
    expect(page.locator("#explain")).to_contain_text("为 B 写入一行")
    page.locator('#matrix [aria-pressed="true"]').press("ArrowUp")
    expect(page).to_have_url(url + "#posted/NAB/epoch_body/B")
    target = page.locator('#matrix [data-method="epoch_body"] [data-step="B"]')
    expect(target).to_have_attribute("aria-pressed", "true")
    expect(target).to_be_focused()
    target.press("ArrowLeft")
    expect(page).to_have_url(url + "#posted/NAB/epoch_body/A")
    for summary in page.locator(".notes summary").all():
        summary.click()
    fits(page)
    for fragment in ("pending", "posted/xyz", "pending/NAB//", "pending/NAB/toString/B"):
        page.goto(url + "#" + fragment)
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#study")).to_be_hidden()
    page.locator("#error a").click()
    expect(page.locator("#study")).to_be_visible()
    for mutation in ("RENEWAL.pending.NAB.active_body[3].owner = 'B'", "window.RENEWAL = null"):
        page.evaluate(mutation)
        page.goto(url + ("#posted/NBA" if "owner" in mutation else "#pending/NAB"))
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#matrix button")).to_have_count(0)
        page.reload()
        expect(page.locator("#study")).to_be_visible()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--site", type=Path, default=ROOT / "web")
    parser.add_argument("--browser", choices=("chrome", "chromium", "webkit"), default="chrome")
    args = parser.parse_args()
    data = json.loads((HERE / "results.json").read_bytes())
    counts = oracle.validate(data)
    url = (args.site / "renewal.html").resolve(strict=True).as_uri()
    intro = (args.site / "delivery.html").resolve(strict=True).as_uri()
    with sync_playwright() as pw:
        browser = (
            pw.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(pw, args.browser).launch()
        )
        for width in (1360, 820, 390, 320):
            with offline(browser, width) as page:
                page.goto(intro + "#regrant/D")
                expect(page.locator("#delivery")).to_be_visible()
                fits(page)
                page.locator("#renewal-open").click()
                expect(page).to_have_url(url + "#pending/NAB")
                expect(page.locator("#study")).to_be_visible()
                page.locator("#skip").press("Enter")
                expect(page.locator('#history [aria-pressed="true"]')).to_be_focused()
                inspect_trials(page, {"pending": data["pending"]}, url)
            # Separate long keyboard traversals so the browser need not retain 240 URL changes.
            with offline(browser, width) as page:
                page.goto(url + "#pending/NAB")
                expect(page.locator("#study")).to_be_visible()
                inspect_trials(page, {"posted": data["posted"]}, url)
                controls(page, url, counts)
            print(f"{width}px · 240 observations, totals, navigation and error handling passed")
        browser.close()


if __name__ == "__main__":
    main()
