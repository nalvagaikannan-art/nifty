"""Daily NSE closing report; observational only, no broker actions."""
import asyncio
import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.database import AsyncSessionLocal
from app.models import AnalysisResult, DailyClosingReport, MarketData

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc
SYMBOLS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")
REPORT_TYPE = "daily_closing_report"
_REPORT_LOCK = asyncio.Lock()


def _utc_naive(value):
    return value.astimezone(UTC).replace(tzinfo=None)


async def _has_session_data(report_date):
    start_ist = datetime.combine(report_date, time(9, 15), tzinfo=IST)
    end_ist = datetime.combine(report_date, time(15, 30), tzinfo=IST)
    start_utc = _utc_naive(start_ist)
    end_utc = _utc_naive(end_ist)

    async with AsyncSessionLocal() as session:
        count = await session.scalar(
            select(func.count(MarketData.id))
            .where(MarketData.timestamp >= start_utc)
            .where(MarketData.timestamp <= end_utc)
            .where(MarketData.symbol.in_(SYMBOLS))
        )
    return int(count or 0)


async def _has_symbol_session_data(report_date, symbol):
    """Require in-session cash data for this symbol before grading it."""
    start_ist = datetime.combine(report_date, time(9, 15), tzinfo=IST)
    end_ist = datetime.combine(report_date, time(15, 30), tzinfo=IST)
    start_utc = _utc_naive(start_ist)
    end_utc = _utc_naive(end_ist)

    async with AsyncSessionLocal() as session:
        count = await session.scalar(
            select(func.count(MarketData.id))
            .where(MarketData.timestamp >= start_utc)
            .where(MarketData.timestamp <= end_utc)
            .where(MarketData.symbol == symbol)
        )
    return int(count or 0)


async def _existing_report(report_date):
    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(DailyClosingReport.id)
                .where(DailyClosingReport.report_date_ist == report_date.isoformat())
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is not None:
            return True

        # Preserve idempotency for reports written by the earlier AnalysisResult format.
        legacy_rows = (
            await session.execute(
                select(AnalysisResult.result)
                .where(AnalysisResult.symbol == "ALL")
                .where(AnalysisResult.analysis_type == REPORT_TYPE)
                .order_by(AnalysisResult.id.desc())
                .limit(30)
            )
        ).scalars().all()

    return any(
        isinstance(result, dict)
        and result.get("report_date_ist") == report_date.isoformat()
        for result in legacy_rows
    )


MIN_BEST_CALL_SAMPLES = 5


def _historical_best_call(symbols, min_samples=MIN_BEST_CALL_SAMPLES):
    """Rank only matured, risk-approved option outcomes after estimated costs.

    This is a historical paper-performance leaderboard, not a live signal.
    """
    candidates = []
    for symbol in SYMBOLS:
        item = symbols.get(symbol) or {}
        if item.get("status") != "ok":
            continue
        coverage = item.get("data_coverage") or {}
        if int(coverage.get("market_data_rows") or 0) <= 0:
            continue
        performance = item.get("ledger_performance") or {}
        fresh = performance.get("fresh_entry_performance") or {}
        outcomes = fresh.get("contract_episode_results") or []
        grouped = {}
        for outcome in outcomes:
            if outcome.get("status") != "graded":
                continue
            action = str(outcome.get("action") or "").upper().strip()
            if action not in {"BUY CE", "BUY PE"}:
                continue
            grade = outcome.get("premium_net_grade")
            if grade not in {"correct", "wrong"}:
                continue
            try:
                net_return = float(outcome.get("premium_net_return_pct"))
            except (TypeError, ValueError):
                continue
            bucket = grouped.setdefault(action, {"correct": 0, "wrong": 0, "returns": []})
            bucket[grade] += 1
            bucket["returns"].append(net_return)

        for action, values in grouped.items():
            sample = values["correct"] + values["wrong"]
            if sample < min_samples:
                continue
            candidates.append({
                "symbol": symbol,
                "action": action,
                "sample_count": sample,
                "correct": values["correct"],
                "wrong": values["wrong"],
                "net_accuracy_pct": round(values["correct"] / sample * 100, 1),
                "average_net_return_pct": round(sum(values["returns"]) / sample, 4),
                "basis": "matured_v2_risk_approved_option_paper_outcomes_after_estimated_round_trip_cost",
            })

    candidates.sort(
        key=lambda row: (
            row["net_accuracy_pct"],
            row["average_net_return_pct"],
            row["sample_count"],
        ),
        reverse=True,
    )
    return {
        "status": "available" if candidates else "insufficient_data",
        "is_live_signal": False,
        "minimum_samples_per_symbol_action": min_samples,
        "ranking_basis": "net_accuracy_then_average_net_return_then_sample_count",
        "candidates": candidates,
        "best": candidates[0] if candidates else None,
    }


async def generate_daily_closing_report(now=None):
    now = now or datetime.now(IST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=IST)
    now = now.astimezone(IST)
    report_date = now.date()

    # session_study observes the option-exit window through 15:50 IST
    # (15:40 +/- 10 minutes). Do not label it complete before that boundary.
    if now.time() <= time(15, 50):
        return {
            "status": "option_exit_window_pending",
            "report_date_ist": report_date.isoformat(),
            "required_after_ist": "15:50",
        }

    if await _has_session_data(report_date) == 0:
        return {"status": "no_session_data", "report_date_ist": report_date.isoformat()}

    async with _REPORT_LOCK:
        if await _existing_report(report_date):
            return {"status": "already_exists", "report_date_ist": report_date.isoformat()}

        from app.services.ledger_performance import compute_ledger_performance
        from app.services.session_study import compute_session_study

        symbols = {}
        for symbol in SYMBOLS:
            item = {"symbol": symbol}
            symbol_rows = await _has_symbol_session_data(report_date, symbol)
            item["data_coverage"] = {
                "market_data_rows": symbol_rows,
                "window_ist": "09:15-15:30",
            }
            if symbol_rows == 0:
                item["status"] = "no_session_data"
                item["session_study_error"] = "no_symbol_market_data_in_cash_session"
                item["ledger_performance_error"] = "not_graded_without_symbol_market_data"
                item["futures_closing_vwap_estimate"] = {
                    "status": "unavailable",
                    "reason": "no_symbol_market_data_in_cash_session",
                    "vwap_estimate": None,
                    "quality": "broker_candle_derived_estimate_not_exchange_trade_vwap",
                }
                symbols[symbol] = item
                continue
            try:
                study = await compute_session_study(symbol, days=30)
                item["session_study"] = study
                profiles = study.get("daily_profiles", [])
                # Existing service exposes its daily profile via the study result
                # when available; summary metrics remain preserved regardless.
                item["latest_session_profile"] = next(
                    (
                        profile for profile in reversed(profiles)
                        if profile.get("session_date") == report_date.isoformat()
                    ),
                    None,
                )
            except Exception as exc:
                logger.exception("Daily report session study failed for %s", symbol)
                item["session_study_error"] = str(exc)

            try:
                item["ledger_performance"] = await compute_ledger_performance(
                    symbol, days=15, horizon_minutes=60
                )
            except Exception as exc:
                logger.exception("Daily report ledger performance failed for %s", symbol)
                item["ledger_performance_error"] = str(exc)

            try:
                from app.services.futures_candle_store import get_daily_futures_vwap_estimate
                item["futures_closing_vwap_estimate"] = await get_daily_futures_vwap_estimate(
                    symbol, report_date
                )
            except Exception as exc:
                logger.exception("Daily report futures VWAP estimate failed for %s", symbol)
                item["futures_closing_vwap_estimate"] = {
                    "status": "unavailable",
                    "reason": "futures_candle_estimate_query_failed",
                    "vwap_estimate": None,
                    "quality": "broker_candle_derived_estimate_not_exchange_trade_vwap",
                }

            item["status"] = (
                "ok"
                if "session_study" in item and "ledger_performance" in item
                else "partial"
            )
            symbols[symbol] = item

        historical_best_call = _historical_best_call(symbols)
        payload = {
            "report_type": REPORT_TYPE,
            "historical_best_call": historical_best_call,
            "report_date_ist": report_date.isoformat(),
            "generated_at_ist": now.isoformat(),
            "timezone": "Asia/Kolkata",
            "market_session": "Equity cash CTS: 09:15-15:30 IST",
            "market_sessions": {
                "effective_from_ist_date": "2026-12-07",
                "equity_cash_cts": "09:15-15:30 IST",
                "equity_cash_closing_auction": "15:30-15:40 IST",
                "equity_cash_matching": "15:40-15:45 IST",
                "equity_cash_transition": "15:45-15:50 IST",
                "equity_cash_post_close": "15:50-16:00 IST",
                "equity_derivatives_normal_session": "09:15-15:45 IST",
                "index_derivatives_expiry_day_exception": "09:15-15:30 IST",
                "stock_derivatives_expiry_day": "09:15-15:45 IST",
                "derivatives_daily_closing_price_vwap": "15:15-15:45 IST",
                "cash_cas_reference_price_vwap": "15:15-15:30 IST",
                "futures_cas_reference_price_vwap": "15:15-15:30 IST; respective futures contract trades",
                "index_expiry_settlement_underlying_vwap": "15:00-15:30 IST; underlying constituent securities",
                "vwap_windows_are_distinct": True,
                "cas_applies_to": "eligible equity cash securities; not index option contracts",
            },
            "option_exit_window_completed_before_generation": True,
            "symbols": symbols,
            "data_basis": {
                "session_study_days": 30,
                "ledger_performance_days": 15,
                "ledger_horizon_minutes": 60,
                "execution": "read_only_observation; no broker orders",
                "futures_closing_vwap": (
                    "broker 1-minute OHLCV candle-derived estimate only; "
                    "15:15-15:45 from CAS 2.0; unavailable for expiring index "
                    "contracts that cease trading at 15:30; never substitute "
                    "the 15:15-15:30 futures reference-price window or the "
                    "15:00-15:30 underlying-index settlement VWAP"
                ),
            },
        }

        async with AsyncSessionLocal() as session:
            session.add(
                DailyClosingReport(
                    report_date_ist=report_date.isoformat(),
                    payload=payload,
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                # Another worker/process won the unique report-date insert.
                await session.rollback()
                return {
                    "status": "already_exists",
                    "report_date_ist": report_date.isoformat(),
                }

        logger.info(
            "Daily closing report saved: date=%s symbols=%s",
            report_date.isoformat(),
            ",".join(SYMBOLS),
        )
        return {"status": "created", "report_date_ist": report_date.isoformat()}


async def run_daily_closing_report():
    """Check once a minute; create one report after 15:55 IST on weekdays."""
    attempted_date = None
    while True:
        now = datetime.now(IST)
        if (
            now.weekday() < 5
            and now.time() >= time(15, 55)
            and now.time() < time(18, 0)
            and attempted_date != now.date()
        ):
            try:
                result = await generate_daily_closing_report(now)
                logger.info("Daily closing report scheduler: %s", result)
                if result.get("status") in {"created", "already_exists"}:
                    attempted_date = now.date()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Daily closing report generation failed")
        if now.time() >= time(18, 0):
            attempted_date = now.date()
        await asyncio.sleep(60)
