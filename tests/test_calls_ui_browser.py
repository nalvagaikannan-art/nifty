from pathlib import Path
import re

from playwright.sync_api import sync_playwright


TEMPLATE = Path("app/templates/calls.html").read_text(encoding="utf-8")


def test_calls_refresh_guard_visibility_and_resume():
    match = re.search(r"<script>\s*(.*?)\s*</script>", TEMPLATE, re.S)
    assert match, "Calls page script not found"
    script = match.group(1)

    html = """
    <div id="calls-demo-banner" hidden></div>
    <div id="calls-status"></div>
    <div id="calls-grid"></div>
    <button id="calls-refresh">Refresh</button>
    """

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            page.set_content(html)
            page.evaluate("""() => {
                window.__visibility = "visible";
                Object.defineProperty(document, "visibilityState", {
                    configurable: true,
                    get: () => window.__visibility
                });
                window.__setVisibility = value => {
                    window.__visibility = value;
                    document.dispatchEvent(new Event("visibilitychange"));
                };
                window.__fetchCount = 0;
                window.__fetchRequests = [];
                window.fetch = () => {
                    window.__fetchCount++;
                    return new Promise(resolve => {
                        window.__fetchRequests.push({resolve});
                    });
                };
                window.__resolveFetch = index => {
                    window.__fetchRequests[index].resolve({
                        ok: true,
                        json: async () => ({opportunities: [], count: 0})
                    });
                };
            }""")

            page.add_script_tag(content=script)
            page.wait_for_function("window.__fetchCount === 1")

            page.locator("#calls-refresh").click()
            page.wait_for_timeout(100)
            assert page.evaluate("window.__fetchCount") == 1

            page.evaluate("window.__setVisibility('hidden')")
            page.evaluate("window.__resolveFetch(0)")
            page.get_by_text(
                "Loaded 0 latest NIFTY opportunity observations."
            ).wait_for()
            page.wait_for_timeout(100)
            assert page.evaluate("window.__fetchCount") == 1

            page.evaluate("window.__setVisibility('visible')")
            page.wait_for_function("window.__fetchCount === 2")
            assert page.evaluate("window.__fetchRequests.length") == 2
        finally:
            browser.close()
