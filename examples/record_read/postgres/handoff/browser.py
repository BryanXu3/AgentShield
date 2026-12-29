"""Exercise every recorded order handoff and event point without network access."""

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if not __package__:
    sys.path.insert(0, str(ROOT))

from examples.record_read.postgres.handoff.verify import read_snapshot, recount  # noqa: E402
from scripts.verify_orders_view import fits, offline  # noqa: E402


def compare(page, data, key, url):
    case = data["cases"][key]
    expect(page.locator("#handoff-report")).to_be_visible()
    expect(page.locator("#order-report")).to_be_hidden()
    expect(page.locator("#order-error")).to_be_hidden()
    expect(page.locator("#handoff-picker")).to_have_value(key)
    expect(page.locator("#handoff-cases a[aria-current]")).to_have_attribute(
        "href", f"#handoff/{key}"
    )
    assert json.loads(page.locator("#handoff-raw pre").text_content()) == {key: case}
    for method, run in case["runs"].items():
        row = page.locator(f'#handoff-outcomes [data-method="{method}"]')
        expect(row).to_have_attribute("data-result", run["result"])
        expect(row.locator("td").first).to_have_text(f"{run['rows']} 行")
        if "queue_wait" in run or "change_wait" in run:
            expect(row).to_contain_text("55P03")
    for fact in case["timeline"]:
        step = fact["step"]
        button = page.locator(f'#handoff-steps [data-step="{step}"]')
        button.press("Enter")
        expect(button).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#handoff-facts dd")).to_have_text(
            [
                "相同" if fact["same_value"] else "不同",
                str(fact["revision"]),
                f"{fact['epoch']} · " + ("有效" if fact["active"] else "失效"),
                "读到 1 行" if fact["access"] == "row" else "拒绝 42501",
            ]
        )
        tail = "" if step == "queue" else "/" + step
        expect(page).to_have_url(f"{url}#handoff/{key}{tail}")
        fits(page)


def check(browser, url, data, width):
    with offline(browser, width) as page:
        page.goto(url + "#wide_rows/vs/matched")
        page.locator("#handoff-open").click()
        expect(page.locator("#handoff-title")).to_contain_text("旧快照")
        page.locator("#order-skip").press("Enter")
        picker = page.locator("#handoff-picker")
        selected = picker if picker.is_visible() else page.locator("#handoff-cases [aria-current]")
        expect(selected).to_be_focused()
        for key in data["cases"]:
            if picker.is_visible():
                picker.select_option(key)
            else:
                page.locator(f'#handoff-cases a[href="#handoff/{key}"]').click()
            compare(page, data, key, url)
        for name in ("total", "raw", "how"):
            page.locator(f"#handoff-{name} summary").click()
        expect(page.locator("#handoff-totals tbody td")).to_have_text(
            [str(n) for counts in recount(data).values() for n in counts.values()]
        )
        fits(page)
        page.goto(url + "#handoff/regrant/revoke")
        page.reload()
        expect(page.locator("#handoff-facts")).to_contain_text("42501")
        page.evaluate("""() => Object.defineProperty(navigator, 'clipboard', {
            value: { writeText: async text => { window.copied = text; } }
        })""")
        page.locator("#handoff-copy").click()
        expect(page.locator("#handoff-status")).to_contain_text("已复制")
        assert page.evaluate("window.copied") == "orders.html#handoff/regrant/revoke"
        page.locator("#handoff-next").click()
        expect(page).to_have_url(url + "#handoff/restored")
        page.go_back()
        expect(page.locator("#handoff-facts")).to_contain_text("42501")
        page.locator('#order-modes a[href^="#control/"]').click()
        expect(page.locator("#order-report")).to_be_visible()
        expect(page.locator("#handoff-report")).to_be_hidden()
        expect(page.locator("#order-title")).to_contain_text("权限就合适吗")
        for bad in ("", "unknown", "__proto__", "busy/update", "steady/read/extra", "steady/"):
            page.goto(url + "#handoff/" + bad)
            expect(page.locator("#order-error")).to_be_visible()
            expect(page.locator("#handoff-report")).to_be_hidden()
        page.evaluate("""() => {
            const node = document.getElementById('handoff-evidence');
            const snapshot = JSON.parse(node.textContent);
            snapshot.cases.busy.runs.versioned.result = 'withheld';
            node.textContent = JSON.stringify(snapshot);
        }""")
        page.goto(url + "#handoff/busy")
        expect(page.locator("#order-error")).to_be_visible()
        expect(page.locator("#handoff-report")).to_be_hidden()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=("chrome", "chromium", "webkit"), default="chrome")
    parser.add_argument("--site", type=Path, default=ROOT / "web")
    args = parser.parse_args()
    url = (args.site / "orders.html").resolve(strict=True).as_uri()
    data = read_snapshot()
    with sync_playwright() as pw:
        browser = (
            pw.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(pw, args.browser).launch()
        )
        for width in (1360, 820, 390, 320):
            check(browser, url, data, width)
            print(f"{width}px · 10 schedules, all event points, totals and refusals passed")
        browser.close()


if __name__ == "__main__":
    main()
