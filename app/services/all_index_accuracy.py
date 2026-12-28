"""Build a read-only four-index Accuracy comparison from a saved close report."""

from datetime import date


INDEX_SYMBOLS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")
BUY_ACTIONS = ("BUY CE", "BUY PE")
MIN_RELIABLE_SAMPLES = 5


def _action_summary(outcomes, action):
    rows = [
        row for row in outcomes
        if isinstance(row, dict)
        and str(row.get("action") or "").upper().strip() == action
    ]
    counts = {
        "correct": 0,
        "wrong": 0,
        "flat": 0,
        "pending": 0,
        "session_unavailable": 0,
        "no_data": 0,
        "invalid": 0,
    }
    for row in rows:
        status = str(row.get("status") or "").lower()
        grade = str(row.get("premium_net_grade") or "").lower()
        if status == "graded":
            if grade in {"correct", "wrong", "flat"}:
                counts[grade] += 1
            else:
                counts["invalid"] += 1
        elif status in {"pending", "session_unavailable", "no_data"}:
            counts[status] += 1
        else:
            counts["invalid"] += 1

    sample_count = counts["correct"] + counts["wrong"]
    reliable = sample_count >= MIN_RELIABLE_SAMPLES
    return {
        **counts,
        "sample_count": sample_count,
        "accuracy_pct": (
            round(counts["correct"] / sample_count * 100, 1)
            if reliable else None
        ),
        "minimum_samples": MIN_RELIABLE_SAMPLES,
        "reliability": "reliable" if reliable else "insufficient_data",
    }


def build_all_index_accuracy_comparison(
    report,
    *,
    report_date_ist=None,
    today_ist=None,
):
    """Derive per-index net accuracy without querying or recomputing history."""
    report = report if isinstance(report, dict) else {}
    report_date = report_date_ist or report.get("report_date_ist")
    symbols = report.get("symbols")
    symbols = symbols if isinstance(symbols, dict) else {}

    if today_ist is None:
        from app.utils.helpers import now_ist

        today_ist = now_ist().date()
    if isinstance(today_ist, date):
        today_ist = today_ist.isoformat()

    try:
        report_day = date.fromisoformat(str(report_date))
        report_date_valid = True
    except (TypeError, ValueError):
        report_day = None
        report_date_valid = False

    if not report:
        report_age = "unavailable"
    elif not report_date_valid:
        report_age = "date_unavailable"
    elif report_day.isoformat() < str(today_ist):
        report_age = "older"
    elif report_day.isoformat() > str(today_ist):
        report_age = "future_dated"
    else:
        report_age = "same_day_historical"

    withhold_accuracy = report_age in {"future_dated", "date_unavailable"}

    rows = []
    for symbol in INDEX_SYMBOLS:
        item = symbols.get(symbol)
        item = item if isinstance(item, dict) else None
        performance = (item or {}).get("ledger_performance")
        fresh = performance.get("fresh_entry_performance") if isinstance(performance, dict) else None
        outcomes = fresh.get("contract_episode_results") if isinstance(fresh, dict) else None
        has_outcomes = isinstance(outcomes, list)
        coverage = (item or {}).get("data_coverage")
        market_rows = coverage.get("market_data_rows") if isinstance(coverage, dict) else None
        actions = {}
        for action in BUY_ACTIONS:
            summary = _action_summary(outcomes, action) if has_outcomes else {
                "correct": None,
                "wrong": None,
                "flat": None,
                "pending": None,
                "session_unavailable": None,
                "no_data": None,
                "invalid": None,
                "sample_count": None,
                "accuracy_pct": None,
                "minimum_samples": MIN_RELIABLE_SAMPLES,
                "reliability": "unavailable",
            }
            if withhold_accuracy:
                summary["accuracy_pct"] = None
            actions[action] = summary

        rows.append({
            "symbol": symbol,
            "status": (item or {}).get("status") or "unavailable",
            "market_data_rows": market_rows,
            "ledger_status": (
                "available" if has_outcomes
                else (
                    "failed" if (item or {}).get("ledger_performance_error")
                    else "unavailable"
                )
            ),
            "actions": actions,
        })

    return {
        "status": "available" if report else "not_available",
        "report_date_ist": report_date,
        "generated_at_ist": report.get("generated_at_ist"),
        "report_age": report_age,
        "data_basis": report.get("data_basis"),
        "is_live_signal": False,
        "minimum_samples_per_symbol_action": MIN_RELIABLE_SAMPLES,
        "symbols": rows,
    }
