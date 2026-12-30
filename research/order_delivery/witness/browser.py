"""Compare every offline receipt view with the independently checked SQLite replay."""

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from research.order_delivery.witness import oracle  # noqa: E402
from scripts.verify_orders_view import fits, offline  # noqa: E402

STATUSES = {
    "verified": "已确认",
    "conflict": "证据不符",
    "not_observed": "未查到",
    "unavailable": "查询失败",
    "denied": "拒绝查询",
    "authorization_changed": "暂扣结果",
    "withheld": "不披露",
    "consistent": "内容相符",
    "committed": "已提交",
    "number_mismatch": "编号不符",
    "missing": "无回执",
    "shared_source": "同源停查",
}


def selected(page, url, case, row):
    expect(page).to_have_url(url + "#" + case)
    expect(page.locator("#viewer")).to_be_visible()
    expect(page.locator("#case-select")).to_have_value(case)
    expect(page.locator("#case-list a[aria-current]")).to_have_attribute("data-case", case)
    expect(page.locator("#conditions a[aria-current]")).to_have_attribute("href", "#" + case)
    for selector, result in (
        ("#old-result", row["baseline"]["result"]),
        ("#claim-result", row["review"]["claim"]),
        ("#target-result", row["review"]["target"]),
    ):
        expect(page.locator(selector)).to_have_text(STATUSES[result])
        expect(page.locator(selector)).to_have_attribute("data-status", result)
    expect(page.locator("#old-count")).to_have_text(f"回查 {row['baseline']['connector_reads']} 次")
    expect(page.locator("#new-count")).to_have_text(
        f"回查 0 次 · 读库 {row['review']['inbox_reads']} 次"
    )
    versions = row["inspection_versions"]
    expect(page.locator("#authority")).to_have_text(
        "查证权版本 " + " → ".join(map(str, versions)) if versions[0] else "查证权已撤销"
    )
    records = [f"{op} · 第 {epoch} 代 · {n} 号" for op, epoch, n in row["north"]]
    assert page.locator("#truth dd").last.text_content() == ("\n".join(records) or "0 条")
    if case == "shadow":
        expect(page.locator("#finding.failure")).to_contain_text("两条路径都误认送达")
        expect(page.locator("#truth")).to_contain_text("南区副本 · 标为北区")
    if case == "relabel":
        expect(page.locator("#truth")).to_contain_text("南区 → 北区 1 号")
        expect(page.locator("#assessment")).to_contain_text("原方法误认送达")
    assert json.loads(page.locator("#evidence pre").text_content()) == {"case": case, **row}
    expect(page.locator("#command")).to_contain_text("--case " + case)
    fits(page)


def navigation(page, site, url, data):
    page.goto((site / "renewal.html").as_uri() + "#audit/relabel")
    expect(page.locator("#audit-note")).to_contain_text("三种方法都误认了")
    page.locator("#witness-open").click()
    selected(page, url, "relabel", data["relabel"])
    page.locator("#skip").press("Enter")
    mobile = page.locator("#case-select").is_visible()
    expect(page.locator("#case-select" if mobile else "#case-list a[aria-current]")).to_be_focused()
    for i, (key, row) in enumerate(data.items()):
        if mobile:
            page.locator("#case-select").select_option(key)
        else:
            if i % 4 == 0:
                page.locator("#conditions a").nth(i // 4).press("Enter")
            page.locator(f'#case-list [data-case="{key}"]').press("Enter")
        selected(page, url, key, row)
    page.locator("#toggle").press("Enter")
    expect(page.locator("#facts")).to_be_hidden()
    expect(page.locator("#toggle")).to_have_attribute("aria-expanded", "false")
    page.locator("#pair").click()
    selected(page, url, "misroute", data["misroute"])
    page.go_back()
    selected(page, url, "shadow", data["shadow"])
    page.locator("#toggle").click()
    expect(page.locator("#facts")).to_be_visible()
    for summary in page.locator(".notes summary").all():
        summary.click()
    expect(page.locator("#totals")).to_contain_text("尝试打开收件库 13 次")
    fits(page)
    page.evaluate("""() => Object.defineProperty(navigator, 'clipboard', {
        value:{writeText: async value => {window.copied = value}}
    })""")
    page.locator("#share").click()
    expect(page.locator("#share-result")).to_contain_text("已复制")
    assert page.evaluate("window.copied") == "witness.html#shadow"
    page.evaluate("() => {navigator.clipboard.writeText = async () => {throw Error('offline')}}")
    page.locator("#share").click()
    expect(page.locator("#share-result input")).to_have_value("witness.html#shadow")


def invalid(page, url):
    for fragment in ("unknown", "constructor", "relabel/more", "__proto__"):
        page.goto(url + "#" + fragment)
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#viewer")).to_be_hidden()
        expect(page.locator("#truth dd")).to_have_count(0)
        expect(page.locator("#evidence pre")).to_have_text("")
    page.locator("#error a").click()
    expect(page.locator("#viewer")).to_be_visible()
    for mutation, case in (
        ("INBOX_WITNESS.shadow.north = [['B',3,1]]", "shadow"),
        ("window.INBOX_WITNESS = null", "match"),
    ):
        page.evaluate(mutation)
        page.goto(url + "#" + case)
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#viewer")).to_be_hidden()
        expect(page.locator("#target-result")).to_have_text("")
        expect(page.locator("#evidence pre")).to_have_text("")
        page.reload()
        expect(page.locator("#viewer")).to_be_visible()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--site", type=Path, default=ROOT / "web")
    parser.add_argument("--browser", choices=("chrome", "chromium", "webkit"), default="chrome")
    args = parser.parse_args()
    data = json.loads((HERE / "results.json").read_bytes())
    oracle.validate(data)
    site = args.site.resolve(strict=True)
    url = (site / "witness.html").as_uri()
    with sync_playwright() as pw:
        browser = (
            pw.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(pw, args.browser).launch()
        )
        for width in (1360, 820, 390, 320):
            with offline(browser, width) as page:
                navigation(page, site, url, data)
                invalid(page, url)
            with offline(browser, width) as page:
                for key, row in data.items():
                    page.goto(url + "#" + key)
                    page.reload()
                    selected(page, url, key, row)
            print(f"{width}px · 16 selections, 16 fresh loads, clipboard and invalid data passed")
        browser.close()


if __name__ == "__main__":
    main()
