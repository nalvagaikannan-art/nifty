from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = (ROOT / "app/templates/dashboard.html").read_text(encoding="utf-8")
ANALYSIS = (ROOT / "app/templates/analysis.html").read_text(encoding="utf-8")


def test_dashboard_does_not_request_mcx_quote_without_exact_contract():
    assert 'id="mcx-goldpetal-widget"' not in DASHBOARD
    assert "/api/market/mcx/quote/" not in DASHBOARD
    assert "/api/market/mcx/analysis/" not in DASHBOARD


def test_dashboard_keeps_link_to_verified_mcx_futures_workspace():
    assert 'href="/analysis#mcx-workspace"' in DASHBOARD
    assert "Select an exact verified FUTCOM contract" in ANALYSIS
    assert "selectedContract" in ANALYSIS
    assert "tradingsymbol=" in ANALYSIS


def test_dashboard_explains_mcx_futures_and_options_scope():
    assert "MCX FUTCOM quotes and analysis require an exact verified contract" in DASHBOARD
    assert "OPTFUT is catalogue-only" in DASHBOARD
