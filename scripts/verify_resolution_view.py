"""Exercise every saved decision without starting a network service."""

import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
URI = (WEB / "resolution.html").as_uri()
SENDER = json.loads((ROOT / "research/sender_resolution/results.json").read_bytes())
STOP = json.loads((ROOT / "research/conditional_stop/results.json").read_bytes())
LABELS = {"delivered": "已送达", "not_delivered": "未送达", "delivery_unknown": "待确认"}


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.url
    overflow = page.locator("h1,h2,summary,.metrics,button,nav a").evaluate_all(
        """nodes => nodes.filter(n => n.getBoundingClientRect().width && !n.closest('dialog'))
        .filter(n => n.getBoundingClientRect().left < -1 || n.getBoundingClientRect().right >
        innerWidth + 1).map(n => n.innerText.slice(0,40))"""
    )
    assert not overflow, (page.url, overflow)


def receipt(page):
    page.goto(URI + "#before_commit-regrant")
    expect(page.locator("#decision-title")).to_have_text("确认未送达")
    for row in SENDER["recovery"]:
        key = row["cut"] + "-" + row["change"]
        choice = page.locator(f'.cell[data-choice="{key}"]')
        choice.click()
        expect(choice).to_have_attribute("aria-pressed", "true")
        expect(page.locator(".cell[aria-pressed=true]")).to_have_count(1)
        expect(page.locator(".metrics code")).to_have_text(row["sender"])
        expect(page.locator(".metrics dd").first).to_have_text(f"{row['effects']} 条")
        expect(page.locator("tbody .state")).to_have_text(
            [LABELS[row[method]] for method in ("lookup_only", "prior_retry", "sender")]
        )
        assert page.url.endswith("#" + key)
        assert key.replace("-", " ") in page.locator("#command").text_content()
        fits(page)
    page.reload()
    expect(page.locator(".cell[aria-pressed=true]")).to_have_attribute(
        "data-choice", "after_commit-regrant"
    )
    page.locator(".cell[aria-pressed=true]").press("ArrowUp")
    expect(page.locator(".cell[aria-pressed=true]")).to_have_attribute(
        "data-choice", "before_commit-regrant"
    )
    page.locator('[data-total="yes"]').click()
    for i, method in enumerate(("lookup_only", "prior_retry", "sender")):
        s = SENDER["summary"][method]
        expect(page.locator("tbody tr").nth(i).locator("td")).to_have_text(
            [
                *[str(s[k]) for k in LABELS],
                f"{s['retries']} 次",
                f"{s['effects']} 条",
            ]
        )
    page.locator("#replay").click()
    expect(page.locator("dialog")).to_be_visible()
    expect(page.locator("#command")).to_contain_text("--check")
    page.keyboard.press("Escape")
    expect(page.locator("dialog")).not_to_be_visible()
    fits(page)


def decisions(page):
    page.locator('[data-view="stop"]').click()
    for row in STOP["orders"]:
        order = row["order"]
        page.locator(f'[data-order="{order}"]').click()
        expect(page.locator(".outcome .state")).to_have_text(LABELS[row["conditional"]["sender"]])
        for i, method in enumerate(("observe", "unconditional", "conditional")):
            cells = page.locator("tbody tr").nth(i).locator("td")
            status = row[method]
            expect(cells).to_have_text(
                [
                    "是" if status["changed"] else "否",
                    "已提交" if status["delayed"] == "delivered" else "已拒绝",
                    LABELS[status["sender"]],
                ]
            )
        expect(page.locator("#command")).to_contain_text("--order " + order)
        fits(page)
    page.locator('[data-view="proof"]').click()
    for control in SENDER["controls"]:
        page.locator(f'[data-control="{control["case"]}"]').click()
        expect(page.locator(".metrics code")).to_have_text("delivery_unknown")
        expect(page.locator(".metrics dd").first).to_have_text(f"{control['effects']} 条")
        expect(page.locator(".decision-text code")).to_have_text(control["error"])
        fits(page)
    page.goto(URI + "#proof-unknown")
    expect(page.locator("#workspace")).to_contain_text("未找到")
    expect(page.locator("#replay")).to_be_hidden()


def tickets(page):
    data = json.loads((ROOT / "research/ticket_delivery/results.json").read_bytes())
    expected = {**LABELS, "absent": "未入队", "canceled": "已取消"}
    page.locator('[data-view="ticket"]').click()
    select = page.locator("#ticket-select")
    expect(select).to_have_value("pep_only")
    expect(page.locator(".ticket-stats strong")).to_have_text(["3", "3", "1"])
    comparison = page.locator(".ticket-table .is-different")
    expect(comparison).to_have_count(4)
    expect(comparison.nth(2).locator("span")).to_have_text(["实际收件", "1 条", "0 条"])
    page.locator(".ticket-flip").click()
    expect(select).to_have_value("propagated")
    expect(comparison.nth(2).locator("span")).to_have_text(["实际收件", "0 条", "1 条"])
    page.reload()
    expect(select).to_have_value("propagated")
    for key, row in data["cases"].items():
        select.select_option(key)
        expect(page.locator(".ticket-outcome h3")).to_contain_text(expected[row["final"]])
        expect(page.locator(".ticket-outcome code")).to_have_text([row["reply"], row["final"]])
        expect(page.locator(".ticket-outcome dd").last).to_have_text(f"{row['effects']} 条")
        assert page.url.endswith("#ticket-" + key)
        expect(page.locator("#command")).to_contain_text(f"ticket_delivery/run.py --case {key}")
        cells = page.locator(".ticket-table > div > span:nth-child(2)").all_text_contents()
        assert cells[:3] == [str(row[name]) + " 次" for name in ("reads", "rechecks", "sent")]
        assert cells[-4:] == [
            f"{row['effects']} 条",
            expected[row["initial"]],
            expected[row["final"]],
            "已回复" if row["ticket"] == "replied" else "仍打开",
        ]
        fits(page)
    for key in ("pending", "lost_ack", "propagated"):
        page.locator(f".ticket-stats [data-ticket='{key}']").click()
        expect(select).to_have_value(key)
    page.locator(".ticket-shortcuts [data-ticket=stop_first]").click()
    expect(select).to_have_value("stop_first")
    page.locator("#replay").click()
    expect(page.locator("dialog code")).to_contain_text("--case delivery_first")
    page.keyboard.press("Escape")
    stopped = json.loads((ROOT / "research/ticket_delivery/inspection/results.json").read_bytes())
    field = page.locator("#inspect-select")
    for case_id, record in stopped["cases"].items():
        field.select_option(case_id)
        expect(page.locator(".inspect-result code")).to_have_text(
            [record["stage"], record["permission"], record["evidence"]]
        )
        expect(page.locator(".inspect-panel details code")).to_contain_text(f"--case {case_id}")
        fits(page)
    page.locator(".inspect-panel summary").click()
    page.locator('[data-inspect="after_commit"]').click()
    expect(page.locator(".inspect-panel details code")).to_be_visible()
    expect(page.locator(".inspect-result code")).to_have_text(["claimed", "active", "receipt"])
    page.reload()
    expect(field).to_have_value("after_commit")
    page.locator('[data-inspect="after_claim"]').click()
    expect(page.locator(".inspect-result code")).to_have_text(["claimed", "active", "pending"])
    page.goto(URI + "#ticket-pending~arbitrary")
    expect(page.locator("#workspace")).to_contain_text("未找到")
    page.goto(URI + "#ticket-__proto__")
    expect(page.locator("#workspace")).to_contain_text("未找到")
    expect(page.locator("#replay")).to_be_hidden()
    page.goto(URI + "#ticket-pending")
    expect(select).to_have_value("pending")
    page.evaluate("RESOLUTION.data.tickets.cases.pep_only.effects=0")
    select.select_option("normal")
    expect(page.locator("#error")).to_be_visible()
    expect(page.locator("#workspace")).to_be_hidden()


def leases(page):
    page.goto(URI + "#ticket")
    page.reload()
    page.locator('[data-view="lease"]').click()
    cases = json.loads((ROOT / "research/ticket_delivery/recovery/results.json").read_bytes())[
        "cases"
    ]
    labels = {**LABELS, "claimed": "原进程持有"}
    panel = page.locator(".lease-detail")
    expect(panel).to_have_attribute("data-recovery", "commit_at")
    for name, case in cases.items():
        if name.startswith(("claim_", "commit_")):
            cut, when = name.split("_")
            page.locator(f'.lease-axis button[data-lease$="_{when}"]').click()
            page.locator(f'.lease-pair button[data-lease^="{cut}_"]').click()
            expect(page.locator(".lease-axis button[aria-pressed=true]")).to_have_count(1)
            expect(page.locator(".lease-pair button[aria-pressed=true]")).to_have_count(1)
            expect(panel.locator(".trace li:nth-child(3) small")).to_have_text(
                "已到期" if case["expired"] else "仍有效"
            )
        else:
            page.locator(f'.lease-choices [data-lease="{name}"]').click()
            expect(page.locator(".lease-choices [aria-pressed=true]")).to_have_count(1)
        expect(panel).to_have_attribute("data-recovery", name)
        if name == "batch":
            label = "批量对照"
        elif "after_arrival" in case:
            label = labels[case["after_arrival"]]
            expect(panel.locator(".lease-facts")).to_contain_text(labels[case["at_expiry"]])
            expect(panel.locator(".lease-facts")).to_contain_text("仍打开")
        else:
            label = labels[case["state"]]
        expect(panel.locator(".panel-head > :last-child")).to_have_text(label)
        expect(panel.locator(".metrics dd")).to_have_text(
            [
                f"{case['original_rows']} 条",
                f"{case.get('transport_calls', 0)} 次",
                "已改变" if case["other_changed"] else "未改变",
            ]
        )
        assert page.url.endswith("#lease-" + name)
        expect(page.locator("#command")).to_have_text(
            f"python3.12 -I -S -B research/ticket_delivery/recovery/run.py --case {name}"
        )
        fits(page)
    page.reload()
    expect(panel).to_have_attribute("data-recovery", "late_ack")
    expect(panel).to_contain_text("旧进程不能把工单改为已回复")
    page.locator("#replay").click()
    expect(page.locator("dialog #command")).to_be_visible()
    page.keyboard.press("Escape")
    # Simulate a browser refusing a burst of History API edits.
    page.evaluate(
        """() => {
            history.replaceState = () => { throw new DOMException("Busy", "SecurityError"); };
        }"""
    )
    length = page.evaluate("history.length")
    page.locator('.lease-pair [data-lease="claim_at"]').click()
    expect(page).to_have_url(URI + "#lease-claim_at")
    expect(panel).to_have_attribute("data-recovery", "claim_at")
    assert page.evaluate("history.length") == length
    page.locator('[data-view="ticket"]').click()
    expect(page.locator(".inspect-panel")).to_be_visible()
    page.locator(".inspect-panel summary").click()
    page.locator('[data-inspect="after_commit"]').click()
    expect(page.locator(".inspect-panel details code")).to_be_visible()
    assert page.url.endswith("~after_commit")
    page.reload()
    for key in ["constructor", "claim_at~late_ack", "claim_middle"]:
        page.goto(URI + "#lease-" + key)
        expect(page.locator("#workspace")).to_contain_text("未找到")
        expect(page.locator("#replay")).to_be_hidden()
    page.goto(URI + "#lease-claim_at")
    page.evaluate("RESOLUTION.data.lease.cases.claim_at.original_rows=1")
    page.locator('.lease-axis button[data-lease="claim_before"]').click()
    expect(page.locator("#error")).to_be_visible()
    expect(page.locator("#workspace")).to_be_hidden()


def mismatched_assets(page):
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        for ext in ("css", "js", "html"):
            shutil.copyfile(WEB / f"resolution.{ext}", folder / f"resolution.{ext}")
        data = (WEB / "resolution-data.js").read_text(encoding="utf-8")
        altered = data.replace('"retries":0', '"retries":7', 1)
        assert altered != data
        (folder / "resolution-data.js").write_text(altered, encoding="utf-8")
        page.goto((folder / "resolution.html").as_uri())
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator(".decision")).to_have_count(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--browser", choices=("chrome", "chromium", "firefox", "webkit"), default="chrome"
    )
    args = parser.parse_args()
    errors = []
    with sync_playwright() as pw:
        browser = (
            pw.chromium.launch(channel="chrome", headless=True)
            if args.browser == "chrome"
            else getattr(pw, args.browser).launch(headless=True)
        )
        page = browser.new_page(offline=True, reduced_motion="reduce")
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda r: errors.append(r.url) if r.url.startswith("http") else None)
        for width in (1440, 880, 620, 390, 320):
            page.set_viewport_size({"width": width, "height": 920})
            page.goto((WEB / "t104.html").as_uri())
            page.locator('a[href^="resolution.html"]').click()
            receipt(page)
            decisions(page)
            leases(page)
            page.reload()
            tickets(page)
            print(
                f"{width}px: 9 cuts, 2 orders, 6 controls, 17 tickets, "
                "15 inspections, 14 recoveries OK"
            )
        mismatched_assets(page)
        browser.close()
    assert not errors, errors


if __name__ == "__main__":
    main()
