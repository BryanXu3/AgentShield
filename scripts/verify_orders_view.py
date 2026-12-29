"""Check the offline order view against the PostgreSQL replay in the repository."""

import argparse
import json
from contextlib import contextmanager
from copy import deepcopy
from itertools import permutations
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "examples/record_read/postgres/results.json"
AUDIT = "https://bryanxu3.github.io/AccessRisk/governance.html#acceptance/"
DEFAULTS = ("wide_rows", "control/old_cached_value")


@contextmanager
def offline(browser, width):
    page = browser.new_page(
        viewport={"width": width, "height": 820}, offline=True, reduced_motion="reduce"
    )
    page.set_default_timeout(4_000)
    errors, schemes = [], set()
    page.on("pageerror", lambda error: errors.append(error))
    page.on("request", lambda request: schemes.add(request.url.partition(":")[0]))
    try:
        yield page
        assert not errors, errors
        assert schemes <= {"file"}, schemes
    finally:
        page.close()


def fits(page):
    clipped = page.evaluate("""() => {
        const items = document.querySelectorAll(
            "a,button,select,h1,h2,h3,p,dd,dt,code,table,td,th," +
            "#order-decision,#order-counts,#order-judgement");
        return [...items].filter(el => {
            const r = el.getBoundingClientRect();
            return r.width && (r.left < -1 || r.right > innerWidth + 1 ||
                (el.clientWidth && el.scrollWidth > el.clientWidth + 1));
        }).map(el => el.id || el.outerHTML.slice(0, 80));
    }""")
    assert not clipped and page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
        page.url,
        clipped,
    )


def selected(page, url, data, fragment):
    expect(page).to_have_url(url + "#" + fragment)
    control = fragment.startswith("control/")
    key = fragment.removeprefix("control/")
    group = data["controls" if control else "cases"]
    row = group[key]
    expect(page.locator("#order-error")).to_be_hidden()
    mode = page.locator('#order-modes a[aria-current="page"]')
    expect(mode).to_have_attribute("href", "#" + DEFAULTS[int(control)])
    expect(page.locator("#order-picker")).to_have_value(key)
    active = page.locator('#order-list button[aria-pressed="true"]')
    expect(active).to_have_attribute("data-order", key)
    expect(page.locator('#order-list button[aria-pressed="false"]')).to_have_count(len(group) - 1)
    decision = page.locator("#order-decision")
    expect(decision).to_be_visible()
    for attr, value in (
        ("sql", row["sql"]),
        ("result", row["result"]),
        ("state", str(row.get("same_state", "unknown")).lower()),
    ):
        expect(decision).to_have_attribute("data-" + attr, value)
    expect(decision.locator(".order-chain dd:visible")).to_have_count(3)
    if row["sql"] == "42501":
        expect(decision).to_contain_text("42501")
    counts, judgement = page.locator("#order-counts"), page.locator("#order-judgement")
    expect(page.locator("#order-comparison")).to_be_hidden()
    expect(page.locator("#order-actions")).to_be_hidden()
    if control:
        expect(page.locator("#order-compare")).to_be_hidden()
        expect(decision.locator(".order-reason code:visible")).to_have_text(row["result"])
        expect(counts).to_be_hidden()
        expect(judgement).to_be_hidden()
        expect(page.locator("[data-audit]:visible,a[data-audit-link]:visible")).to_have_count(0)
    else:
        expect(page.locator("#order-compare")).to_have_value("")
        expected = 0 if key in {"residual", "revoked"} else 6
        assert row["visible"] - row["extra"] + row["missing"] == expected
        values = [str(row[name]) for name in ("visible", "extra", "missing", "bad_mask")]
        expect(counts).to_be_visible()
        expect(counts.locator("dd:visible")).to_have_text([*values, str(expected)])
        expect(judgement).to_be_visible()
        expect(judgement).to_have_attribute("data-audit", "pass" if row["audit_passed"] else "fail")
        link = judgement.locator("a[data-audit-link]")
        expect(link).to_be_visible()
        expect(link).to_have_attribute("href", AUDIT + key)
    fits(page)


def paired(page, url, data, left, right):
    expect(page).to_have_url(f"{url}#{left}/vs/{right}")
    expect(page.locator("#order-decision")).to_have_attribute("data-against", right)
    expect(page.locator("#order-picker")).to_have_value(left)
    expect(page.locator("#order-compare")).to_have_value(right)
    table = page.locator("#order-comparison")
    expect(table).to_be_visible()
    actual = table.evaluate("""table => ({
        keys: [...table.querySelectorAll('th[data-key]')].map(el => el.dataset.key),
        links: [...table.querySelectorAll('[data-audit-link]')].map(el => el.href),
        bars: [...table.querySelectorAll('rect')].map(el => +el.getAttribute('width')),
        rows: Object.fromEntries([...table.tBodies[0].rows].map(tr => [
            tr.dataset.metric, [...tr.querySelectorAll('td')].map(td => td.textContent.trim())
        ])),
        changes: [...table.querySelectorAll('tr.changed')].map(tr => tr.dataset.metric)
    })""")
    keys = [left, right]
    records = [data["cases"][key] for key in keys]
    queries = {"row": "取到 1 行", "empty": "返回 0 行", "42501": "权限不足 42501"}
    metrics = {
        "sql": [queries[r["sql"]] for r in records],
        "result": ["返回正确状态" if r.get("same_state") else "未返回状态" for r in records],
        "target": ["全部撤销" if k in {"residual", "revoked"} else "华东 6 格" for k in keys],
        "visible": [f"{r['visible']} / 28" for r in records],
        **{k: [str(r[k]) for r in records] for k in ("extra", "missing", "bad_mask")},
        "audit_passed": ["通过" if r["audit_passed"] else "未通过" for r in records],
    }
    assert actual == {
        "keys": keys,
        "links": [AUDIT + k for k in keys],
        "bars": [r["visible"] for r in records],
        "rows": metrics,
        "changes": [k for k, (a, b) in metrics.items() if a != b],
    }, page.url
    if "target" in actual["changes"]:
        expect(page.locator("#order-contrast")).to_contain_text("验收目标不同")
    fits(page)


def compare_configurations(page, url, data):
    page.goto(url + "#wide_rows")
    picker = page.locator("#order-compare")
    choices = picker.locator("option").evaluate_all("options => options.map(o => o.value)")
    assert choices == ["", *(k for k in data["cases"] if k != "wide_rows")]
    picker.focus()
    picker.select_option("matched")
    paired(page, url, data, "wide_rows", "matched")
    expect(picker).to_be_focused()
    page.locator("#order-swap").press("Enter")
    paired(page, url, data, "matched", "wide_rows")
    expect(page.locator("#order-swap")).to_be_focused()
    # Do not touch the system clipboard or share the path of the offline checkout.
    page.evaluate("""() => Object.defineProperty(navigator, 'clipboard', {
        value: { writeText: async text => { window.copied = text; } }
    })""")
    page.locator("#order-copy").press("Enter")
    expect(page.locator("#order-copy-status")).to_contain_text("已复制")
    assert page.evaluate("window.copied") == "orders.html#matched/vs/wide_rows"
    page.evaluate("() => { navigator.clipboard.writeText = async () => { throw Error(); }; }")
    page.locator("#order-copy").press("Enter")
    fallback = page.locator("#order-copy-status input")
    expect(fallback).to_be_focused()
    expect(fallback).to_have_value("orders.html#matched/vs/wide_rows")
    assert fallback.evaluate("el => !el.selectionStart && el.selectionEnd === el.value.length")
    fits(page)
    page.reload()
    paired(page, url, data, "matched", "wide_rows")
    page.locator("#order-close").press("Enter")
    selected(page, url, data, "matched")
    expect(picker).to_be_focused()
    page.locator('a[href="#residual/vs/revoked"]').press("Enter")
    paired(page, url, data, "residual", "revoked")
    expect(picker).to_be_focused()
    if page.locator("#order-picker").is_visible():
        page.locator("#order-picker").select_option("no_policy")
    else:
        page.locator('[data-order="residual"]').press("ArrowDown")
    paired(page, url, data, "no_policy", "revoked")
    picker.select_option("missing_column")
    paired(page, url, data, "no_policy", "missing_column")
    page.locator('#order-modes a[href^="#control/"]').press("Enter")
    selected(page, url, data, DEFAULTS[1])
    for left, right in permutations(data["cases"], 2):
        page.goto(f"{url}#{left}/vs/{right}")
        paired(page, url, data, left, right)


def exercise(page, url, data, prefix):
    keys = list(data["controls" if prefix else "cases"])
    picker = page.locator("#order-picker")
    buttons = page.locator("#order-list button[data-order]")
    options = picker.locator("option").evaluate_all("all => all.map(o => o.value)")
    names = buttons.evaluate_all("all => all.map(b => b.dataset.order)")
    assert sorted(options) == sorted(names) == sorted(keys), page.url
    use_list, use_picker = buttons.first.is_visible(), picker.is_visible()
    assert use_list or use_picker, page.url
    size = page.evaluate("history.length")
    page.locator("#order-skip").press("Enter")
    active = page.locator('#order-list button[aria-pressed="true"]')
    expect(picker if use_picker else active).to_be_focused()
    if use_list:
        for press, expected in (
            ("Home", names[0]),
            ("ArrowUp", names[-1]),
            ("ArrowDown", names[0]),
            ("End", names[-1]),
        ):
            active.press(press)
            selected(page, url, data, prefix + expected)
            expect(active).to_be_focused()
    for key in keys:
        if use_list:
            button = page.locator(f'#order-list button[data-order="{key}"]')
            button.press("Enter")
            selected(page, url, data, prefix + key)
            expect(button).to_be_focused()
        if use_picker:
            picker.focus()
            picker.select_option(key)
            selected(page, url, data, prefix + key)
            expect(picker).to_be_focused()
    assert page.evaluate("history.length") == size
    other = page.locator("#order-decision .order-alt")
    target = other.get_attribute("href")
    base = prefix or keys[-1] + "/vs/"
    assert target in {"#" + base + key for key in keys[:-1]}
    other.click()
    if prefix:
        selected(page, url, data, target[1:])
    else:
        paired(page, url, data, keys[-1], target.split("/")[-1])
    page.go_back()
    selected(page, url, data, prefix + keys[-1])
    return prefix + keys[-1]


def refusal(page):
    error = page.locator('#order-error[role="alert"]')
    expect(error).to_be_visible()
    assert error.inner_text().strip()
    for result in ("#order-report", "#order-decision", "#order-counts", "#order-judgement"):
        expect(page.locator(result)).to_be_hidden()
    expect(page.locator("a[data-audit-link]:visible")).to_have_count(0)
    fits(page)


def check(browser, site, url, data, width):
    with offline(browser, width) as page:
        page.goto(url)
        selected(page, url, data, DEFAULTS[0])
        assert json.dumps(page.evaluate("window.ORDER_READS"), sort_keys=True) == json.dumps(
            data, sort_keys=True
        )
        page.goto((site / "t104.html").as_uri())
        page.locator('header a[href="orders.html#wide_rows"]').click()
        selected(page, url, data, DEFAULTS[0])
        modes = page.locator("nav#order-modes a")
        assert modes.evaluate_all("a => a.map(el => el.hash)") == ["#" + k for k in DEFAULTS]
        case = exercise(page, url, data, "")
        modes.nth(1).press("Enter")
        selected(page, url, data, DEFAULTS[1])
        page.locator("#cache-choices summary").click()
        results = json.loads(
            (ROOT / "examples/record_read/postgres/freshness/results.json").read_bytes()
        )
        expect(page.locator("#cache-choices tbody td")).to_have_text(
            [
                str(results["summary"][method][key])
                for method in ("cache", "repeatable", "fresh")
                for key in ("stale", "unauthorized", "valid_denials")
            ]
        )
        fits(page)
        control = exercise(page, url, data, "control/")
        page.go_back()
        selected(page, url, data, case)
        page.go_forward()
        selected(page, url, data, control)
        page.reload()
        selected(page, url, data, control)
        modes.first.press("Enter")
        selected(page, url, data, DEFAULTS[0])
        page.locator("#order-method summary").press("Enter")
        expect(page.locator("#order-method[open]")).to_contain_text(
            "python3.12 -ISB examples/record_read/postgres/verify.py"
        )
        fits(page)
        for bad in (
            "unknown",
            "constructor",
            "wide_rows/extra",
            "old_cached_value",
            "control/",
            "control/__proto__",
            "control/wide_rows",
            "control/fresh_value/extra",
            "wide_rows/vs/",
            "matched/vs/matched",
            "wide_rows/vs/constructor",
            "__proto__/vs/matched",
            "matched/vs/old_cached_value",
            "matched/vs/control/fresh_value",
            "control/fresh_value/vs/matched",
            "wide_rows/vs/matched/vs/revoked",
        ):
            page.goto(url + "#" + bad)
            refusal(page)
            page.locator("#order-error a").click()
            selected(page, url, data, DEFAULTS[0])
        compare_configurations(page, url, data)


def broken(data):
    yield "undefined"
    for group, key, field, value in (
        ("summary", None, "audit_passes", 10),
        ("cases", None, "matched", None),
        ("cases", "wide_rows", "extra", 0),
        ("cases", "residual", "sql", "empty"),
        ("cases", "bad_mask", "audit_passed", True),
        ("controls", "old_cached_value", "same_state", True),
        ("controls", "grant_revoked_mid_read", "result", "allowed"),
    ):
        copy = deepcopy(data)
        row = copy[group][key] if key else copy[group]
        if value is None:
            del row[field]
        else:
            row[field] = value
        assert copy != data
        yield json.dumps(copy)


def corrupted(browser, url, data):
    for payload in broken(data):
        with offline(browser, 320) as page:
            # Replace only the in-page assignment. The shipped files stay untouched.
            page.add_init_script(
                "(() => {const data = "
                + payload
                + '; Object.defineProperty(window,"ORDER_READS",{get:()=>data,set(){}})})();'
            )
            for fragment in (*DEFAULTS, "wide_rows/vs/matched"):
                page.goto(url + "#" + fragment)
                refusal(page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=["chrome", "chromium", "webkit"], default="chrome")
    parser.add_argument("--site", type=Path, default=ROOT / "web")
    args = parser.parse_args()
    site = args.site.resolve(strict=True)
    target = (site / "orders.html").resolve(strict=True).as_uri()
    data = json.loads(REPORT.read_bytes())
    assert len(data["cases"]) == 10 and len(data["controls"]) == 11
    with sync_playwright() as pw:
        browser = (
            pw.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(pw, args.browser).launch()
        )
        for width in (1360, 1280, 390, 320):
            check(browser, site, target, data, width)
            print(f"{width}px · 10 audits, 90 comparisons, 11 controls and navigation passed")
        corrupted(browser, target, data)
        print("Missing and altered order evidence rejected in audits, comparisons and controls")
        browser.close()
