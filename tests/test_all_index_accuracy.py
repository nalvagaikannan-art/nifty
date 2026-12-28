from app.services.all_index_accuracy import (
    INDEX_SYMBOLS,
    build_all_index_accuracy_comparison,
)


def _outcome(action, status, grade=None):
    return {
        "action": action,
        "status": status,
        "premium_net_grade": grade,
    }


def _item(outcomes, *, status="ok", market_rows=12):
    return {
        "status": status,
        "data_coverage": {"market_data_rows": market_rows},
        "ledger_performance": {
            "fresh_entry_performance": {
                "contract_episode_results": outcomes,
            },
        },
    }


def test_comparison_keeps_symbol_denominators_and_requires_five_matured_samples():
    report = {
        "report_date_ist": "2026-12-27",
        "generated_at_ist": "2026-12-27T16:00:00+05:30",
        "data_basis": {"ledger_performance_days": 15, "ledger_horizon_minutes": 60},
        "symbols": {
            "NIFTY": _item(
                [_outcome("BUY CE", "graded", "correct") for _ in range(4)]
                + [_outcome("BUY CE", "graded", "wrong")]
            ),
            "BANKNIFTY": _item(
                [_outcome("BUY CE", "graded", "correct") for _ in range(4)]
            ),
            "FINNIFTY": _item([], status="partial"),
            "SENSEX": {
                "status": "no_session_data",
                "data_coverage": {"market_data_rows": 0},
            },
        },
    }

    result = build_all_index_accuracy_comparison(
        report,
        today_ist="2026-12-28",
    )
    by_symbol = {row["symbol"]: row for row in result["symbols"]}

    assert tuple(by_symbol) == INDEX_SYMBOLS
    assert result["report_age"] == "older"
    assert result["data_basis"] == report["data_basis"]
    assert by_symbol["NIFTY"]["actions"]["BUY CE"]["sample_count"] == 5
    assert by_symbol["NIFTY"]["actions"]["BUY CE"]["accuracy_pct"] == 80.0
    assert by_symbol["BANKNIFTY"]["actions"]["BUY CE"]["sample_count"] == 4
    assert by_symbol["BANKNIFTY"]["actions"]["BUY CE"]["accuracy_pct"] is None
    assert by_symbol["FINNIFTY"]["status"] == "partial"
    assert by_symbol["FINNIFTY"]["actions"]["BUY CE"]["sample_count"] == 0
    assert by_symbol["FINNIFTY"]["actions"]["BUY CE"]["accuracy_pct"] is None
    assert by_symbol["SENSEX"]["status"] == "no_session_data"
    assert by_symbol["SENSEX"]["market_data_rows"] == 0
    assert by_symbol["SENSEX"]["actions"]["BUY CE"]["sample_count"] is None


def test_comparison_reports_flat_pending_and_unavailable_counts_separately():
    report = {
        "report_date_ist": "2026-12-28",
        "symbols": {
            "NIFTY": _item([
                _outcome("BUY PE", "graded", "correct"),
                _outcome("BUY PE", "graded", "flat"),
                _outcome("BUY PE", "pending"),
                _outcome("BUY PE", "session_unavailable"),
                _outcome("BUY PE", "no_data"),
            ]),
        },
    }

    result = build_all_index_accuracy_comparison(
        report,
        today_ist="2026-12-28",
    )
    put = result["symbols"][0]["actions"]["BUY PE"]

    assert result["report_age"] == "same_day_historical"
    assert put["correct"] == 1
    assert put["flat"] == 1
    assert put["pending"] == 1
    assert put["session_unavailable"] == 1
    assert put["no_data"] == 1
    assert put["sample_count"] == 1
    assert put["accuracy_pct"] is None


def test_missing_report_does_not_turn_missing_values_into_zero():
    result = build_all_index_accuracy_comparison(None, today_ist="2026-12-28")

    assert result["status"] == "not_available"
    assert result["report_age"] == "unavailable"
    assert tuple(row["symbol"] for row in result["symbols"]) == INDEX_SYMBOLS
    for row in result["symbols"]:
        assert row["market_data_rows"] is None
        assert row["actions"]["BUY CE"]["sample_count"] is None
        assert row["actions"]["BUY CE"]["accuracy_pct"] is None


def test_future_or_invalid_report_dates_are_never_current():
    outcomes = [
        _outcome(action, "graded", "correct")
        for action in ("BUY CE", "BUY PE")
        for _ in range(5)
    ]
    report = {
        "report_date_ist": "2026-12-29",
        "symbols": {
            symbol: _item(outcomes)
            for symbol in INDEX_SYMBOLS
        },
    }
    future = build_all_index_accuracy_comparison(
        report,
        today_ist="2026-12-28",
    )
    invalid = build_all_index_accuracy_comparison(
        {**report, "report_date_ist": "not-a-date"},
        today_ist="2026-12-28",
    )

    assert future["report_age"] == "future_dated"
    assert invalid["report_age"] == "date_unavailable"
    for comparison in (future, invalid):
        for row in comparison["symbols"]:
            for action in ("BUY CE", "BUY PE"):
                summary = row["actions"][action]
                assert summary["accuracy_pct"] is None
