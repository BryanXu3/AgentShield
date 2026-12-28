"""Compare the offline T-104 page with five fresh local executions and every directed pair."""

import argparse
import json
import re
import sys
from copy import deepcopy
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from scripts import learn_t104 as exercise  # noqa: E402

TEXT = {
    **exercise.STATUSES,
    **exercise.STATES,
    "delivery_unknown": "待确认",
    "present": "已找到",
    "absent": "未查到",
    "not_checked": "未查询",
}


def rendered(key, value):
    if isinstance(value, list):
        return value or "无"
    if value is None:
        return "未执行"
    if key == "backend_read":
        return "已读取" if value else "未读取"
    if isinstance(value, int):
        return f"{value} 个对象" if key == "context_objects" else f"{value} 次"
    return TEXT[value]


def fits(page):
    clipped = page.evaluate("""() => {
        const nodes = document.querySelectorAll(
            'a,button,select,summary,h1,h2,th,td,code,dd,li,p,#metrics,.audit-line');
        return [...nodes].filter(node => {
            const box = node.getBoundingClientRect();
            return box.width && (box.left < -1 || box.right > innerWidth+1 ||
                (node.matches('th,td,#cli,#metrics,li,select') &&
                 node.scrollWidth > node.clientWidth+1));
        }).map(n => n.id || n.outerHTML.slice(0,80));
    }""")
    assert not clipped and page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
        page.url,
        clipped,
    )


def table(page, current, reference=None):
    report = exercise.compare(current, reference) if reference else None
    changed = report["changed"] if report else []
    left = exercise.measures(current)
    right = exercise.measures(reference) if reference else {}
    rows = page.locator("#metrics tbody tr").evaluate_all("""rows => rows.map(row => [
        row.dataset.key, row.classList.contains("changed"), row.offsetWidth > 0,
        ...[...row.querySelectorAll("td")].map(cell => {
            const codes = [...cell.querySelectorAll("code")];
            return codes.length ? codes.map(c => c.textContent) : cell.textContent.trim();
        })
    ])""")
    assert [row[0] for row in rows] == list(exercise.MEASURES) and len(rows) == 11
    assert [row[0] for row in rows if row[1]] == changed, page.url
    for key, _, visible, actual, other in rows:
        assert visible and actual == rendered(key, left[key]), (page.url, key, actual)
        assert other and (not right or other == rendered(key, right[key])), (page.url, key, other)
    command = f"PYTHONPATH=src python3.12 -BS scripts/learn_t104.py --scenario {current['id']}"
    if reference:
        command += " --against " + reference["id"]
    expect(page.locator("#cli")).to_have_text(command + " --json")
    jump, toggle = page.locator("#difference"), page.locator("#differences-only")
    expect(toggle).to_have_attribute("aria-pressed", "false")
    fits(page)
    if not report:
        expect(jump).to_be_hidden()
        expect(toggle).to_be_hidden()
        return
    first = report["first_difference"]
    expect(jump).to_be_visible()
    expect(jump).to_contain_text(re.compile(rf"第\s*{first}\s*步"))
    toggle.press("Space")
    expect(toggle).to_have_attribute("aria-pressed", "true")
    visible = page.locator("#metrics tbody tr:visible")
    assert visible.evaluate_all("rows => rows.map(r => r.dataset.key)") == changed, page.url
    jump.press("Enter")
    target = page.locator("#trace li").nth(first - 1)
    expect(target).to_be_focused()
    expect(target).to_be_in_viewport()
    page.locator("#back-to-comparison").press("Enter")
    expect(page.locator(".comparison")).to_be_focused()
    # Leave the filter active. Changing the reference must reset it.


def jumps(page, row):
    steps = row["checkpoints"]
    events = {s["checkpoint"]: i for i, s in enumerate(steps)}
    query = next(i for i, s in enumerate(steps) if s["facts"].get("tool") == "query_customer")
    context, dispatch = events["context"], events.get("dispatch")
    last = events.get("reconcile", dispatch)
    targets = [query, query, context, context, context, dispatch, last, last, None, None, None]

    def jump(button, index):
        button.press("Enter")
        target = page.locator(".audit") if index is None else page.locator("#trace li").nth(index)
        expect(target).to_be_focused()
        expect(target).to_be_in_viewport()

    trace = page.locator("#trace li")
    expect(trace).to_have_count(len(steps))
    expect(trace.locator(".badge")).to_have_text([exercise.STATUSES[s["status"]] for s in steps])
    for button, index in zip(page.locator("#metrics tbody button").all(), targets, strict=True):
        jump(button, index)
    stages = page.locator("#stage-map button")
    expect(stages).to_have_count(4)
    for i, index in enumerate((query, context, dispatch, None)):
        if i == 2 and index is None:
            expect(stages.nth(i)).to_be_disabled()
        else:
            jump(stages.nth(i), index)


def navigation(page, url):
    page.goto(url + "#normal")
    for pair in ("misbound/vs/extra-field", "lost-ack/vs/revoked"):
        page.locator(f'.examples a[href="#{pair}"]').click()
        expect(page).to_have_url(url + "#" + pair)
        expect(page.locator(".comparison")).to_be_focused()
        expect(page.locator("#difference")).to_be_in_viewport()
    page.go_back()
    expect(page).to_have_url(url + "#misbound/vs/extra-field")
    expect(page.locator("#reference")).to_have_value("extra-field")
    page.reload()
    expect(page.locator("#reference")).to_have_value("extra-field")
    toggle = page.locator("#differences-only")
    toggle.press("Enter")
    expect(page.locator("#metrics tbody tr:visible")).not_to_have_count(11)
    toggle.press("Enter")
    expect(toggle).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#metrics tbody tr:visible")).to_have_count(11)
    page.locator("#skip").press("Enter")
    expect(page.locator('[data-scenario="misbound"]')).to_be_focused()
    page.locator("#replay summary").press("Enter")
    command = page.locator("#cli").text_content()
    page.locator("#copy").press("Enter")
    expect(page.locator("#copy-status")).to_have_text(re.compile(".+"))
    assert page.evaluate("window.copied") == command
    page.evaluate("window.refuseCopy = true")
    page.locator("#copy").press("Enter")
    assert page.evaluate("getSelection().toString()") == command
    fits(page)
    for bad in (
        "unknown",
        "constructor",
        "normal/vs",
        "normal/vs/normal",
        "normal/vs/__proto__",
        "revoked/to/normal",
        "revoked/vs/misbound/extra",
    ):
        page.goto(url + "#" + bad)
        expect(page.locator("#report")).to_be_hidden()
        expect(page.locator("#notice")).to_be_visible()
        expect(page.locator("#conditions [aria-current]")).to_have_count(0)
        page.locator('[data-scenario="normal"]').press("Enter")
        expect(page.locator("#report")).to_be_visible()
        expect(page.locator("#notice")).to_be_hidden()


def check(browser, url, snapshot, width):
    page = browser.new_page(
        viewport={"width": width, "height": 820}, offline=True, reduced_motion="reduce"
    )
    page.set_default_timeout(4_000)
    errors, requests = [], []
    page.on("pageerror", lambda error: errors.append(error))
    page.on("request", lambda request: requests.append(request.url.split(":")[0]))
    # Exercise success and denial without reading or writing the system clipboard.
    page.add_init_script("""Object.defineProperty(navigator, "clipboard", {value:{
        async writeText(text) { if(window.refuseCopy) throw new Error(); window.copied=text; }
    }});""")
    page.goto(url)
    expect(page.locator("#report")).to_be_visible()
    assert page.evaluate("window.T104_SNAPSHOT") == snapshot
    rows = {row["id"]: row for row in snapshot["scenarios"]}
    assert list(rows) == list(exercise.SCENARIOS) and len(rows) == 5
    expect(page.locator("#conditions a")).to_have_count(5)
    menu = page.locator("#reference")
    page.locator("#replay summary").press("Enter")
    for name, current in rows.items():
        page.locator(f'[data-scenario="{name}"]').press("Enter")
        expect(page.locator("#conditions [aria-current]")).to_have_attribute("data-scenario", name)
        expect(menu).to_have_value("" if name == "normal" else "normal")
        references = ["", *(other for other in rows if other != name)]
        assert menu.locator("option").evaluate_all("a => a.map(o => o.value)") == references
        length = page.evaluate("history.length")
        for other in references:
            menu.select_option(other)
            default = "" if name == "normal" else "normal"
            suffix = "" if other == default else "/vs/" + (other or "none")
            expect(page).to_have_url(f"{url}#{name}{suffix}")
            table(page, current, rows.get(other))
            if not other:
                jumps(page, current)
        assert page.evaluate("history.length") == length
    navigation(page, url)
    assert not errors, errors
    assert set(requests) <= {"file"}, requests
    page.close()


def corrupted(browser, url, snapshot):
    drift = deepcopy(snapshot)
    drift["scenarios"][-1]["summary"]["receiver_sends"] = 0
    bad_step = deepcopy(snapshot)
    bad_step["scenarios"][2]["checkpoints"][2]["facts"]["backend_read"] = False
    bad_delta = deepcopy(snapshot)
    bad_delta["scenarios"][-1]["comparison"]["first_difference"] = 1
    short = {**snapshot, "scenarios": snapshot["scenarios"][:-1]}
    for broken in (None, short, drift, bad_step, bad_delta):
        page = browser.new_page(offline=True)
        errors = []
        page.on("pageerror", lambda error, log=errors: log.append(error))
        # Intercept assignment before the deferred scripts run. Never edit a shipped asset.
        payload = json.dumps(broken) if broken else "undefined"
        page.add_init_script(
            f'Object.defineProperty(window,"T104_SNAPSHOT",{{get:()=>({payload}),set(){{}}}})'
        )
        page.goto(url + "#lost-ack/vs/revoked")
        expect(page.locator("#notice")).to_be_visible()
        expect(page.locator("#report")).to_be_hidden()
        expect(page.locator("#conditions a,#trace li,#metrics tbody tr")).to_have_count(0)
        assert not errors, errors
        page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=["chrome", "chromium", "webkit"], default="chrome")
    parser.add_argument("--site", type=Path, default=ROOT / "web")
    args = parser.parse_args()
    target = (args.site / "t104.html").resolve(strict=True).as_uri()
    data = exercise.run()
    with sync_playwright() as pw:
        browser = (
            pw.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(pw, args.browser).launch()
        )
        for width in (1280, 390, 320):
            check(browser, target, data, width)
            print(f"{width}px · 5 scenarios, 20 directed pairs and 11 measures passed")
        corrupted(browser, target, data)
        browser.close()
