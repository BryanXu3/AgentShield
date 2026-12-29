"""Check 240 selectable observations and ten receipt audits against local evidence."""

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
    for summary in page.locator("#study .notes summary").all():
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


def inspect_audits(page, url, data):
    statuses = {
        "verified": "已确认",
        "conflict": "证据不符",
        "denied": "拒绝查询",
        "authorization_changed": "暂扣结果",
        "not_observed": "未查到",
        "unavailable": "查询失败",
    }
    page.goto(url + "#posted/NAB/epoch_operation/B")
    expect(page.locator("#study")).to_be_visible()
    page.locator("#audit-open").click()
    expect(page).to_have_url(url + "#audit/tenant")
    expect(page.locator("#audit")).to_be_visible()
    expect(page.locator("#study")).to_be_hidden()
    page.locator("#skip").press("Enter")
    mobile = page.locator("#audit-select").is_visible()
    control = "#audit-select" if mobile else "#audit-list a[aria-current]"
    expect(page.locator(control)).to_be_focused()
    for key, row in data.items():
        if mobile:
            page.locator("#audit-select").select_option(key)
        else:
            page.locator(f'#audit-list [data-case="{key}"]').press("Enter")
        expect(page).to_have_url(url + "#audit/" + key)
        expect(page.locator("#audit-list a[aria-current]")).to_have_attribute("data-case", key)
        expect(page.locator("#audit-select")).to_have_value(key)
        evidence = page.locator("#audit-evidence pre").text_content()
        assert json.loads(evidence) == {"case": key, **row}
        if key == "rotated":
            expect(page.locator("#audit-version")).to_contain_text("1 → 2")
        if key == "relabel":
            expect(page.locator("#audit-origin")).to_contain_text("北区工单台")
            expect(page.locator("#audit-sources")).to_contain_text("南区工单台")
        if key == "revoked":
            expect(page.locator("#audit-origin")).to_have_text("未调用连接器")
        expect(page.locator("#audit-sources div:last-child dd").first).to_have_text(
            f"{row['target_rows']} 条"
        )
        for index, method in enumerate(("local", "bound", "audit")):
            cells = page.locator("#audit-verdicts tr").nth(index).locator("td")
            verdict = statuses[row[method]]
            if verdict == "已确认" and key not in {"match", "historical"}:
                verdict = "越权确认" if key in {"revoked", "rotated"} else "误认送达"
            expect(cells.nth(1)).to_have_text(str(row["lookups"]) if index == 2 else "1")
            expect(cells.nth(2)).to_have_text(verdict)
        fits(page)
    expect(page.locator("#audit-note")).to_contain_text("三种方法都误认")
    for summary in page.locator("#audit .notes summary").all():
        summary.click()
    fits(page)
    page.locator("#audit-pair").click()
    expect(page).to_have_url(url + "#audit/tenant")
    page.locator("#replay-open").click()
    expect(page).to_have_url(url + "#posted/NAB/epoch_operation/B")
    expect(page.locator("#study")).to_be_visible()
    page.go_back()
    expect(page.locator("#audit")).to_be_visible()
    for fragment in ("audit/", "audit/constructor", "audit/match/extra"):
        page.goto(url + "#" + fragment)
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#audit")).to_be_hidden()
        expect(page.locator("#audit-verdicts tr")).to_have_count(0)
    page.goto(url + "#audit/tenant")
    expect(page.locator("#audit")).to_be_visible()
    page.evaluate("RENEWAL_AUDIT.tenant.target_rows = 1")
    page.goto(url + "#audit/match")
    expect(page.locator("#error")).to_be_visible()
    expect(page.locator("#audit")).to_be_hidden()
    expect(page.locator("#audit-evidence pre")).to_have_text("")
    page.locator("#error a").click()
    expect(page.locator("#study")).to_be_visible()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--site", type=Path, default=ROOT / "web")
    parser.add_argument("--browser", choices=("chrome", "chromium", "webkit"), default="chrome")
    args = parser.parse_args()
    data = json.loads((HERE / "results.json").read_bytes())
    counts = oracle.validate(data)
    audits = json.loads((HERE / "audit.json").read_bytes())
    oracle.validate_audits(audits)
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
            with offline(browser, width) as page:
                inspect_audits(page, url, audits)
            print(f"{width}px · 240 observations, 10 audits and navigation passed")
        browser.close()


if __name__ == "__main__":
    main()
