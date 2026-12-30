"""Exercise each offline shift-board case on desktop and phone widths."""

import argparse
import json
import sys
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from research.project_gate import run  # noqa: E402
from scripts.verify_orders_view import fits, offline  # noqa: E402

PUBLIC = "https://bryanxu3.github.io/AgentShield/"
LABELS = {"current": "正确", "stale": "过期", "wrong": "误发", "stop": "拦截", "review": "待核"}
STATES = {"01_in_progress": "进行中", "02_changes_requested": "待修改"}


@contextmanager
def published(browser, width):
    """Opt-in, anonymous viewing of the static project pages on GitHub Pages only."""
    page = browser.new_page(
        viewport={"width": width, "height": 820},
        reduced_motion="reduce",
        service_workers="block",
        is_mobile=width < 600,
        has_touch=width < 600,
    )
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)
    allowed = {
        PUBLIC + name
        for name in (
            "witness.html",
            "witness.css",
            "witness.js",
            "witness-data.js",
            "renewal.css",
            "project.html",
            "project.css",
            "project.js",
            "project-data.js",
            "t104.css",
            "assets/zhiyu-mark.svg",
            "assets/zhiyu-favicon.svg",
        )
    }

    def route_request(route):
        request = route.request
        if request.method == "GET" and request.url.split("#")[0] in allowed:
            route.continue_()
        else:
            errors.append(request.url)
            route.abort()

    page.route("**/*", route_request)
    try:
        yield page
        assert not errors, errors
    finally:
        page.close()


def selected(page, fragment, row):
    key = fragment.split("/")[-1]
    board = fragment.startswith("board/")
    expect(page.locator("#viewer")).to_be_visible()
    expect(page.locator("input[type=password], #cp-login")).to_have_count(0)
    expect(page.locator("#selection")).to_have_value(fragment)
    expect(page.locator("#list [aria-current]")).to_have_attribute("href", "#" + fragment)
    expect(page.locator("#groups [aria-current]")).to_have_attribute("href", "#" + fragment)
    expect(page.locator("#timeline li")).to_have_count(3 if board else len(row["native"]))
    expect(page.locator("#methods .path")).to_have_count(2 if board else 3)
    for method, effect in row["effects"].items():
        path = page.locator(f'#methods [data-method="{method}"]')
        expect(path).to_have_attribute("data-effect", effect)
        expect(path.locator("b")).to_have_text(LABELS[effect])
        rows = (row if board else row["methods"])[method]["rows"]
        if rows:
            summary = rows[0]
            utc = datetime.fromisoformat(summary["date_deadline"]).replace(tzinfo=UTC)
            local = utc + timedelta(hours=8)
            expect(path.locator("span")).to_have_text(
                f"{STATES[summary['state']]} · {local.month}/{local.day} {local:%H:%M}"
            )
        else:
            expect(path.locator("span")).to_contain_text("未写入")
    assert json.loads(page.locator("#evidence pre").text_content()) == {"case": key, **row}
    expect(page.locator("#command")).to_contain_text(("--board " if board else "--case ") + key)
    if key == "untracked":
        expect(page.locator("#timeline li").nth(1)).to_contain_text("小周负责")
        expect(page.locator("#finding")).to_contain_text("漏拦")
    if key == "gap":
        expect(page.locator("#timeline")).to_contain_text("1林 · 3林")
    if key == "silent":
        expect(page.locator("#finding")).to_contain_text("漏拦")
    fits(page)


def scores(page, data, prefix):
    for button in page.locator("#scores button").all():
        method = button.get_attribute("data-method")
        effect = button.get_attribute("data-effect")
        keys = [k for k, row in data.items() if row["effects"][method] == effect]
        expect(button).to_have_text(str(len(keys)))
        if not keys:
            expect(button).to_be_disabled()
            continue
        button.press("Enter")
        links = page.locator("#matches a").all()
        assert [link.get_attribute("href") for link in links] == ["#" + prefix + k for k in keys]
        fits(page)
        button.press("Enter")
        expect(page.locator("#matches")).to_be_empty()


def navigation(page, base, data):
    page.goto(base + "witness.html#relabel")
    expect(page.locator("#target-result")).to_be_visible()
    expect(page.locator("input[type=password], #cp-login")).to_have_count(0)
    page.locator('footer [href="project.html#reassigned"]').click()
    selected(page, "reassigned", data["cases"]["reassigned"])
    page.locator("#skip").press("Enter")
    mobile = page.locator("#selection").is_visible()
    expect(page.locator("#selection" if mobile else "#list a[aria-current]")).to_be_focused()
    for prefix, key in (("", "cases"), ("board/", "board")):
        if prefix:
            page.locator('#study a[href="#board/returned"]').click()
            selected(page, "board/returned", data[key]["returned"])
        for index, (case, row) in enumerate(data[key].items()):
            fragment = prefix + case
            if mobile:
                page.locator("#selection").select_option(fragment)
            else:
                if index % 4 == 0:
                    page.locator("#groups a").nth(index // 4).press("Enter")
                page.locator(f'#list a[href="#{fragment}"]').press("Enter")
            selected(page, fragment, row)
        scores(page, data[key], prefix)
    page.locator("#next").click()
    selected(page, "untracked", data["cases"]["untracked"])
    page.locator("#next").click()
    selected(page, "board/returned", data["board"]["returned"])
    page.go_back()
    selected(page, "untracked", data["cases"]["untracked"])
    page.locator('#scores [data-method="recheck"][data-effect="wrong"]').click()
    page.locator("#matches a").last.click()
    selected(page, "late", data["cases"]["late"])
    page.locator("#next").click()
    selected(page, "board/after", data["board"]["after"])
    for summary in page.locator("summary").all():
        summary.click()
    expect(page.locator("#board-info")).to_be_visible()
    expect(page.locator("#method-info")).to_be_hidden()
    fits(page)
    page.evaluate("""() => Object.defineProperty(navigator, 'clipboard', {
        value:{writeText: async value => {window.copied = value}}
    })""")
    page.locator("#share").click()
    expect(page.locator("#share-result")).to_contain_text("已复制")
    link = (
        "project.html#board/after"
        if base.startswith("file:")
        else base + "project.html#board/after"
    )
    assert page.evaluate("window.copied") == link
    page.evaluate("() => {navigator.clipboard.writeText = async () => {throw Error('offline')}}")
    page.locator("#share").click()
    expect(page.locator("#share-result input")).to_have_value(link)


def invalid(page, url):
    for fragment in ("constructor", "__proto__", "board/", "board/after/x", "missing/extra"):
        page.goto(url + "#" + fragment)
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#viewer")).to_be_hidden()
        expect(page.locator("#methods .path")).to_have_count(0)
        expect(page.locator("#evidence pre")).to_have_text("")
    page.locator("#error a").click()
    expect(page.locator("#viewer")).to_be_visible()
    for mutation in ("PROJECT_GATE.board.silent.head=3", "window.PROJECT_GATE=null"):
        page.evaluate(mutation)
        page.goto(url + "#board/after")
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#methods")).to_be_empty()
        expect(page.locator("#scores")).to_be_empty()
        page.goto(url + "#stable")
        page.reload()
        expect(page.locator("#viewer")).to_be_visible()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--site", type=Path, default=ROOT / "web")
    mode.add_argument("--published", action="store_true", help="Open the public Pages site")
    parser.add_argument("--browser", choices=("chrome", "chromium", "webkit"), default="chrome")
    args = parser.parse_args()
    data = run.verify(run.load())
    data["board"] = run.verify_board(data["cases"])
    base = PUBLIC if args.published else args.site.resolve(strict=True).as_uri() + "/"
    url = base + "project.html"
    with sync_playwright() as driver:
        browser = (
            driver.chromium.launch(channel="chrome")
            if args.browser == "chrome"
            else getattr(driver, args.browser).launch()
        )
        for width in (1360, 820, 390, 320):
            if args.published:
                with published(browser, width) as page:
                    page.goto(url + "#board/silent")
                    selected(page, "board/silent", data["board"]["silent"])
                    navigation(page, base, data)
                print(f"{width}px · public direct links and 24 selections passed")
                continue
            with offline(browser, width) as page:
                if args.site.resolve() == ROOT / "web":
                    page.goto(base + "index.html")
                    page.locator('a[href="project.html#reassigned"]').click()
                    selected(page, "reassigned", data["cases"]["reassigned"])
                navigation(page, base, data)
                invalid(page, url)
            with offline(browser, width) as page:
                for prefix, group in (("", "cases"), ("board/", "board")):
                    for case, row in data[group].items():
                        fragment = prefix + case
                        page.goto(url + "#" + fragment)
                        page.reload()
                        selected(page, fragment, row)
            print(f"{width}px · 24 selections and fresh loads, counts and invalid states passed")
        browser.close()


if __name__ == "__main__":
    main()
