from pathlib import Path


def test_dashboard_surfaces_market_timing_and_early_watch_as_non_entry():
    root = Path(__file__).resolve().parents[1]
    dashboard = (root / "app/templates/dashboard.html").read_text(encoding="utf-8")
    decision = (root / "app/services/decision_engine.py").read_text(encoding="utf-8")
    analysis = (root / "app/api/routes/analysis.py").read_text(encoding="utf-8")

    assert "market_regime_intraday_window_ta" in decision
    assert "market_regime_neutral_detected" in analysis
    assert "Early Move Watch" in dashboard
    assert "இது BUY அல்ல" in dashboard
    assert "இந்த நேரத்தில் புதிய Entry வேண்டாம்" in dashboard
