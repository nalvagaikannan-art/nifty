"""End-to-end browser checks for the real shared-index controls on every index page."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
JQUERY = ROOT / "node_modules" / "jquery" / "dist" / "jquery.min.js"
HELPER = ROOT / "app" / "static" / "js" / "index-context.js"

PAGES = (
    ("dashboard.html", "/dashboard", "dashboard"),
    ("live.html", "/live", "tabs"),
    ("analysis.html", "/analysis", "tabs"),
    ("options.html", "/options", "select"),
    ("option-view.html", "/option-view", "tabs"),
    ("market.html", "/market", "tabs"),
    ("accuracy.html", "/accuracy", "accuracy"),
)

TEMPLATES = Environment(
    loader=FileSystemLoader(str(ROOT / "app" / "templates")),
    autoescape=select_autoescape(("html", "xml")),
)


def _render_page(template_name, path):
    """Render the real inherited Jinja template, including its page scripts."""
    request = SimpleNamespace(url=SimpleNamespace(path=path))
    html = TEMPLATES.get_template(template_name).render(request=request)

    helper_tag = '<script src="/static/js/index-context.js"></script>'
    jquery_tag = '<script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>'
    assert helper_tag in html, "base.html must load the shared index helper"
    assert jquery_tag in html, "base.html must load jQuery"
    html = html.replace(helper_tag, f"<script>{HELPER.read_text(encoding='utf-8')}</script>")
    html = html.replace(jquery_tag, f"<script>{JQUERY.read_text(encoding='utf-8')}</script>")

    # The browser fixture intentionally runs the real page code without making
    # network requests for CSS, Plotly, app.js, fonts, or service-worker assets.
    html = re.sub(
        r"<script\b(?=[^>]*\bsrc=)[^>]*>.*?</script>",
        "",
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    html = html.replace(
        "</head>",
        "<script>window.Plotly = window.Plotly || {"
        "newPlot: function(){ return Promise.resolve(); }, "
        "react: function(){ return Promise.resolve(); }, "
        "purge: function(){}"
        "};</script></head>",
    )
    return html


def _open_page(browser_context, template_name, path):
    html = _render_page(template_name, path)
    page = browser_context.new_page()

    def serve_fixture(route):
        request = route.request
        if request.resource_type == "document":
            route.fulfill(status=200, content_type="text/html", body=html)
        elif "/api/" in request.url:
            route.fulfill(status=200, content_type="application/json", body="{}")
        else:
            route.abort()

    page.route("**/*", serve_fixture)
    page.goto(f"http://index-sync.test{path}", wait_until="domcontentloaded")
    page.wait_for_function(
        "() => document.readyState === 'complete' && "
        "window.NiftyIndexContext && window.jQuery"
    )
    return page


def _activate_accuracy_single_mode(page):
    page.locator("#accuracy-single-mode").click()


def _select_index(page, control_kind):
    if control_kind == "dashboard":
        page.locator('.lt-sym-btn[data-sym="FINNIFTY"]').click()
    elif control_kind == "tabs":
        page.locator('.sym-tab[data-sym="FINNIFTY"]').click()
    elif control_kind == "select":
        page.locator("#symbol-select").select_option("FINNIFTY")
    elif control_kind == "accuracy":
        _activate_accuracy_single_mode(page)
        page.locator("#symbol-select").select_option("FINNIFTY")
    else:
        raise AssertionError(f"Unknown index control kind: {control_kind}")


def _assert_index_selected(page, control_kind):
    if control_kind == "dashboard":
        return page.locator('.lt-sym-btn[data-sym="FINNIFTY"]').evaluate(
            "(el) => el.classList.contains('active')"
        )
    if control_kind == "tabs":
        return page.locator('.sym-tab[data-sym="FINNIFTY"]').evaluate(
            "(el) => el.classList.contains('active')"
        )
    return page.locator("#symbol-select").input_value() == "FINNIFTY"


@pytest.mark.parametrize("template_name,path,control_kind", PAGES)
def test_real_page_index_control_syncs_to_second_browser_tab(
    template_name, path, control_kind
):
    """Click each page's actual UI control and verify the peer page reacts."""
    assert JQUERY.is_file(), "Install the repository's jquery dependency before browser QA"
    assert HELPER.is_file(), "Shared index helper must exist"

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context()
        try:
            first = _open_page(context, template_name, path)
            second = _open_page(context, template_name, path)

            if control_kind == "accuracy":
                _activate_accuracy_single_mode(first)
                _activate_accuracy_single_mode(second)

            _select_index(first, control_kind)

            second.wait_for_function(
                "() => window.NiftyIndexContext.get() === 'FINNIFTY'"
            )
            assert first.evaluate("NiftyIndexContext.get()") == "FINNIFTY"
            assert _assert_index_selected(second, control_kind), (
                f"{template_name} did not update its visible control after "
                "the other tab changed the shared index"
            )
        finally:
            context.close()
            browser.close()
