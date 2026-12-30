from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "app" / "static" / "js" / "index-context.js"
INDEX_PAGES = (
    "dashboard.html",
    "live.html",
    "analysis.html",
    "options.html",
    "option-view.html",
    "market.html",
    "accuracy.html",
)


def _browser_context(playwright):
    browser = playwright.chromium.launch()
    context = browser.new_context()
    context.route(
        "**/*",
        lambda route: route.fulfill(
            status=200,
            content_type="text/html",
            body="<!doctype html><html><body><output id='selected'></output></body></html>",
        ),
    )
    context.add_init_script(script=HELPER.read_text(encoding="utf-8"))
    return browser, context


def test_shared_index_selection_syncs_between_browser_tabs():
    with sync_playwright() as playwright:
        browser, context = _browser_context(playwright)
        try:
            first = context.new_page()
            second = context.new_page()
            first.goto("http://index-sync.test/")
            second.goto("http://index-sync.test/")

            for page in (first, second):
                page.evaluate("""() => {
                    NiftyIndexContext.onStorage((symbol) => {
                        document.querySelector('#selected').textContent = symbol;
                    });
                }""")

            assert first.evaluate("NiftyIndexContext.get()") == "NIFTY"
            assert second.evaluate("NiftyIndexContext.get()") == "NIFTY"

            first.evaluate("NiftyIndexContext.set('BANKNIFTY')")

            second.wait_for_function(
                "() => document.querySelector('#selected').textContent === 'BANKNIFTY'"
            )
            assert second.evaluate("NiftyIndexContext.get()") == "BANKNIFTY"
        finally:
            context.close()
            browser.close()


def test_shared_index_selection_survives_page_reload():
    with sync_playwright() as playwright:
        browser, context = _browser_context(playwright)
        try:
            page = context.new_page()
            page.goto("http://index-sync.test/")
            assert page.evaluate("NiftyIndexContext.get()") == "NIFTY"

            page.evaluate("NiftyIndexContext.set('FINNIFTY')")
            page.reload()

            assert page.evaluate("NiftyIndexContext.get()") == "FINNIFTY"
        finally:
            context.close()
            browser.close()


def test_invalid_saved_index_falls_back_to_nifty_after_reload():
    with sync_playwright() as playwright:
        browser, context = _browser_context(playwright)
        try:
            page = context.new_page()
            page.goto("http://index-sync.test/")
            page.evaluate(
                "() => localStorage.setItem('niftyProSelectedIndexV1', 'INVALID')"
            )
            page.reload()

            assert page.evaluate("NiftyIndexContext.get()") == "NIFTY"
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("template_name", INDEX_PAGES)
def test_index_page_templates_register_cross_tab_storage_sync(template_name):
    template = ROOT / "app" / "templates" / template_name
    content = template.read_text(encoding="utf-8")
    assert "NiftyIndexContext.onStorage" in content, template_name
    assert "NiftyIndexContext.set" in content, template_name
