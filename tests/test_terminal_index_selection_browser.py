"""Browser regression tests for Terminal's shared index selection."""

from pathlib import Path

import pytest

_playwright = pytest.importorskip(
    "playwright.sync_api",
    reason="Playwright browser dependency is installed in browser QA CI",
)
sync_playwright = _playwright.sync_playwright


ROOT = Path(__file__).resolve().parents[1]
TERMINAL = ROOT / "app" / "templates" / "terminal.html"
KEY = "niftyProSelectedIndexV1"


def _open_terminal(context):
    html = TERMINAL.read_text(encoding="utf-8")
    page = context.new_page()

    def serve(route):
        request = route.request
        if request.resource_type == "document":
            route.fulfill(status=200, content_type="text/html", body=html)
        elif "/api/" in request.url:
            route.fulfill(
                status=200,
                content_type="application/json",
                body="{}",
            )
        else:
            route.abort()

    page.route("**/*", serve)
    page.goto("http://terminal-index.test/", wait_until="domcontentloaded")
    page.locator(".sym-pill").first.wait_for()
    return page


def _active_symbol(page):
    return page.locator(".sym-pill.on").get_attribute("data-sym")


def test_terminal_index_selection_syncs_between_tabs_and_survives_reload():
    assert TERMINAL.is_file()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context()
        try:
            first = _open_terminal(context)
            second = _open_terminal(context)

            assert _active_symbol(first) == "NIFTY"
            assert _active_symbol(second) == "NIFTY"

            first.locator('.sym-pill[data-sym="BANKNIFTY"]').click()

            second.wait_for_function(
                "() => document.querySelector('.sym-pill.on')"
                "?.dataset.sym === 'BANKNIFTY'"
            )
            assert _active_symbol(first) == "BANKNIFTY"
            assert _active_symbol(second) == "BANKNIFTY"

            first.reload(wait_until="domcontentloaded")
            first.locator(".sym-pill").first.wait_for()
            assert _active_symbol(first) == "BANKNIFTY"
        finally:
            context.close()
            browser.close()


def test_terminal_invalid_saved_index_falls_back_to_nifty():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context()
        try:
            page = _open_terminal(context)
            page.evaluate(
                """key => localStorage.setItem(key, "INVALID")""",
                KEY,
            )
            page.reload(wait_until="domcontentloaded")
            page.locator(".sym-pill").first.wait_for()

            assert _active_symbol(page) == "NIFTY"
        finally:
            context.close()
            browser.close()
