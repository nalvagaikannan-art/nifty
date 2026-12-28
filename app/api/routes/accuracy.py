"""
Accuracy API — Spec §29 (Prediction vs Actual) + §30 (Adaptive Weight hints)

Two complementary views, both computed on-demand from data this app has
already saved (AnalysisResult + MarketData) — no new external data source
needed:

  GET /api/accuracy/indicators/{symbol}  — per-indicator hit rate
      (accuracy_engine.py — was already fully written but never wired to
      any route; wiring it in here, unchanged).

  GET /api/accuracy/signals/{symbol}     — per-SIGNAL/action accuracy:
      overall, CALL BUY, PUT BUY, by market regime, by confidence range,
      at 5/10/15/30/60-minute horizons (signal_accuracy.py, new).
"""
import asyncio
from datetime import datetime, timedelta
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select, func
from app.database import AsyncSessionLocal
from app.models import MarketData, AnalysisResult, OptionData, AIProviderEvent, DailyClosingReport

from app.services.accuracy_engine import compute_indicator_accuracy
from app.services.signal_accuracy import (
    compute_signal_accuracy, compute_premium_accuracy, calibrate_confidence, HORIZONS_MINUTES,
)
from app.services.error_log import record_error, recent_errors
from app.services.ledger_performance import compute_ledger_performance
from app.services.session_study import compute_session_study
from app.services.adaptive_learning import compute_shadow_learning_report
from app.services.all_index_accuracy import build_all_index_accuracy_comparison
from app.schemas import (
    AccuracyIndicatorsResponse,
    AccuracySignalsResponse,
    AccuracyPremiumResponse,
    AccuracyLedgerPerformanceResponse,
    SessionStudyResponse,
    ConfidenceCalibrationResponse,
    AccuracyStatusResponse,
)
import logging

router = APIRouter()
logger = logging.getLogger(__name__)

VALID_SYMBOLS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"}

# Each accuracy computation scans up to 60 days of MarketData/AnalysisResult
# rows in-process. Left unbounded, a slow/heavy computation on Render's free
# tier (shared CPU, 512MB) can run long enough that Render's own proxy kills
# the connection with an HTML 502/504 — which the browser can't parse as
# JSON, so it shows a blank "server error" with no useful detail. Failing
# fast here instead, with a real JSON error, is strictly better: the user
# gets an honest "try fewer days" message instead of a dead connection.
COMPUTE_TIMEOUT_SECONDS = 20


async def _check_symbol(symbol: str) -> str:
    sym = str(symbol or "").strip().upper()
    if sym in VALID_SYMBOLS:
        return sym
    try:
        from app.services.angel_one import angel_session
        if angel_session.is_configured:
            stock_symbols = await angel_session.get_fno_stock_symbols()
            if sym in {str(item).strip().upper() for item in stock_symbols}:
                return sym
    except Exception as exc:
        logger.warning("Accuracy F&O symbol validation failed for %s: %s", sym, exc)
    raise HTTPException(400, detail=f"Unsupported or unavailable NSE F&O symbol: {symbol}")


async def _run_with_timeout(coro, *, endpoint: str, sym: str, timeout_detail: str, error_detail: str):
    try:
        return await asyncio.wait_for(coro, timeout=COMPUTE_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.warning(f"{endpoint} accuracy timed out for {sym} after {COMPUTE_TIMEOUT_SECONDS}s")
        record_error(endpoint, sym, timeout_detail)
        raise HTTPException(504, detail=timeout_detail)
    except Exception as e:
        logger.error(f"{endpoint} accuracy failed for {sym}: {e}")
        record_error(endpoint, sym, f"{error_detail}: {e}")
        raise HTTPException(500, detail=error_detail)


@router.get("/indicators/{symbol}", response_model=AccuracyIndicatorsResponse)
async def indicator_accuracy(symbol: str, days: int = Query(15, ge=1, le=60)):
    sym = await _check_symbol(symbol)
    return await _run_with_timeout(
        compute_indicator_accuracy(sym, days=days),
        endpoint="indicators", sym=sym,
        timeout_detail=f"Indicator accuracy for {days} days is taking too long — try a smaller range (7 days).",
        error_detail="Accuracy computation failed",
    )


@router.get("/signals/{symbol}", response_model=AccuracySignalsResponse)
async def signal_accuracy(
    symbol: str,
    days: int = Query(15, ge=1, le=60),
    horizon_minutes: int = Query(60, description=f"one of {HORIZONS_MINUTES}"),
):
    sym = await _check_symbol(symbol)
    return await _run_with_timeout(
        compute_signal_accuracy(sym, days=days, horizon_minutes=horizon_minutes),
        endpoint="signals", sym=sym,
        timeout_detail=f"Signal accuracy for {days} days is taking too long — try a smaller range (7 days).",
        error_detail="Accuracy computation failed",
    )


@router.get("/premium/{symbol}", response_model=AccuracyPremiumResponse)
async def premium_accuracy(
    symbol: str,
    days: int = Query(15, ge=1, le=60),
    horizon_minutes: int = Query(60, description=f"one of {HORIZONS_MINUTES}"),
):
    """Review #1: option-PREMIUM-based accuracy (would buying the actually-
    recommended contract have made money), as a distinct metric from
    /signals' spot-direction accuracy — see signal_accuracy.compute_premium_accuracy."""
    sym = await _check_symbol(symbol)
    return await _run_with_timeout(
        compute_premium_accuracy(sym, days=days, horizon_minutes=horizon_minutes),
        endpoint="premium", sym=sym,
        timeout_detail=f"Premium accuracy for {days} days is taking too long — try a smaller range (7 days).",
        error_detail="Accuracy computation failed",
    )


@router.get("/ledger/{symbol}", response_model=AccuracyLedgerPerformanceResponse)
async def ledger_performance(
    symbol: str,
    days: int = Query(15, ge=1, le=60),
    horizon_minutes: int = Query(60, description=f"one of {HORIZONS_MINUTES}"),
):
    """Read-only DailySignalLedger replay.

    Separates underlying/index-direction returns from selected-option
    premium returns and reports exact rupee P&L only when the entry ledger
    snapshot contains the frozen historical lot size.
    """
    sym = await _check_symbol(symbol)
    return await _run_with_timeout(
        compute_ledger_performance(
            sym,
            days=days,
            horizon_minutes=horizon_minutes,
        ),
        endpoint="ledger",
        sym=sym,
        timeout_detail=f"Ledger performance for {days} days is taking too long ? try a smaller range (7 days).",
        error_detail="Ledger performance computation failed",
    )


@router.get("/session-study/{symbol}", response_model=SessionStudyResponse)
async def session_study(
    symbol: str,
    days: int = Query(30, ge=1, le=90),
):
    """Read-only intraday Session Study.

    Reports opening behaviour, closing-window coverage, and the dedicated
    14:40 IST late-session actionable-signal bucket without changing strategy
    scores, gates, lifecycle state, or the production DailySignalLedger.
    """
    sym = await _check_symbol(symbol)
    return await _run_with_timeout(
        compute_session_study(sym, days=days),
        endpoint="session-study",
        sym=sym,
        timeout_detail=(
            f"Session Study for {days} days is taking too long — "
            "try a smaller range (7 days)."
        ),
        error_detail="Session Study computation failed",
    )


@router.get("/calibration/{symbol}", response_model=ConfidenceCalibrationResponse)
async def confidence_calibration(
    symbol: str,
    confidence: float = Query(..., ge=0, le=100, description="Current Signal Strength (0-100) to look up"),
    days: int = Query(30, ge=1, le=60),
    horizon_minutes: int = Query(60, description=f"one of {HORIZONS_MINUTES}"),
):
    """Review #4/#46: 'Signal Strength 85% ≠ 85% win probability.' Returns
    the historical win-rate for the confidence bucket `confidence` falls
    into, plus the full calibration curve (every bucket), computed from
    past graded signals — see signal_accuracy.calibrate_confidence.
    (Note: /api/analysis/ai/{symbol} already attaches this automatically
    under `confidence_calibration` — this endpoint is for looking it up
    standalone, e.g. for a different confidence value than the live one.)"""
    sym = await _check_symbol(symbol)
    return await _run_with_timeout(
        calibrate_confidence(sym, confidence, days=days, horizon_minutes=horizon_minutes),
        endpoint="calibration", sym=sym,
        timeout_detail=f"Calibration for {days} days is taking too long — try a smaller range.",
        error_detail="Calibration computation failed",
    )


@router.get("/adaptive-learning")
async def adaptive_learning_report(
    symbol: str = Query(None),
    days: int = Query(60, ge=1, le=60),
):
    """Read-only shadow learner: regime/action outcome cohorts, no live reweighting."""
    sym = await _check_symbol(symbol) if symbol else None
    return await _run_with_timeout(
        compute_shadow_learning_report(symbol=sym, days=days),
        endpoint="adaptive-learning",
        sym=sym or "ALL",
        timeout_detail="Adaptive learning report is taking too long.",
        error_detail="Adaptive learning report failed",
    )


@router.get("/ai-provider-events")
async def ai_provider_events(
    limit: int = Query(50, ge=1, le=100),
    hours: int = Query(24, ge=1, le=168),
):
    """Recent sanitized provider attempts; no prompts, credentials, or raw errors."""
    cutoff = datetime.utcnow() - timedelta(hours=hours)
    try:
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(AIProviderEvent)
                .where(AIProviderEvent.timestamp >= cutoff)
                .order_by(AIProviderEvent.timestamp.desc(), AIProviderEvent.id.desc())
                .limit(limit)
            )
            events = result.scalars().all()
            return {
                "window_hours": hours,
                "returned": len(events),
                "events": [
                    {
                        "timestamp_utc": event.timestamp.isoformat() + "Z",
                        "provider": event.provider,
                        "outcome": event.outcome,
                        "latency_ms": round(float(event.latency_ms or 0), 2),
                        "error_category": event.error_category,
                        "attempt_number": event.attempt_number,
                    }
                    for event in events
                ],
                "note": "Only actual provider attempts are listed. Empty events means no recorded attempt in this window, not a successful connection.",
            }
    except Exception as exc:
        logger.exception("AI provider telemetry query failed (%s)", type(exc).__name__)
        raise HTTPException(500, detail="AI provider telemetry is unavailable")


@router.get("/status/{symbol}", response_model=AccuracyStatusResponse)
async def accuracy_status(symbol: str):
    """Persistence diagnostics: proves whether history is actually being stored."""
    sym = await _check_symbol(symbol)
    try:
        async with AsyncSessionLocal() as session:
            market_count = await session.scalar(
                select(func.count()).select_from(MarketData).where(MarketData.symbol == sym)
            )
            analysis_count = await session.scalar(
                select(func.count()).select_from(AnalysisResult)
                .where(AnalysisResult.symbol == sym)
                .where(AnalysisResult.analysis_type == "ai")
            )
            option_count = await session.scalar(
                select(func.count()).select_from(OptionData).where(OptionData.symbol == sym)
            )
            last_market = await session.scalar(
                select(func.max(MarketData.timestamp)).where(MarketData.symbol == sym)
            )
            last_analysis = await session.scalar(
                select(func.max(AnalysisResult.timestamp))
                .where(AnalysisResult.symbol == sym)
                .where(AnalysisResult.analysis_type == "ai")
            )
            return {
                "symbol": sym,
                "saved": {
                    "market_snapshots": int(market_count or 0),
                    "ai_signals": int(analysis_count or 0),
                    "option_rows": int(option_count or 0),
                },
                "last_saved_utc": {
                    "market": last_market.isoformat() if last_market else None,
                    "analysis": last_analysis.isoformat() if last_analysis else None,
                },
                "database_configured": bool(__import__("app.config", fromlist=["settings"]).settings.database_url),
                "note": "If DATABASE_URL is empty on Render, SQLite is local/ephemeral and history can disappear after restart/redeploy.",
                # Review (Tamil bug report): "ஒவ்வொரு call-உம் save பண்ணி
                # பேஜ்ல warning கொடுக்கணும்" — every accuracy-route failure
                # (from any of the 4 endpoints this page calls) is recorded
                # by _run_with_timeout()/record_error() above, and surfaced
                # here so the page itself shows *why* things failed instead
                # of a dead "server error".
                "recent_errors": recent_errors(sym, limit=5),
            }
    except Exception as e:
        logger.exception("Persistence status failed for %s", sym)
        record_error("status", sym, f"Persistence status failed: {e}")
        raise HTTPException(500, detail="Persistence status failed")

# CALL_TRACKER_ENDPOINT_20261026
@router.get("/call-tracker")
async def call_tracker(
    symbol: str = Query("ALL", description="ALL or one supported symbol"),
    days: int = Query(15, ge=1, le=60),
):
    """Read-only call/level-touch history; it never places or records trades."""
    from app.services.call_tracker import compute_call_tracker

    sym = str(symbol or "ALL").strip().upper()
    if sym != "ALL":
        sym = await _check_symbol(sym)

    return await _run_with_timeout(
        compute_call_tracker(sym, days=days),
        endpoint="call-tracker",
        sym=sym,
        timeout_detail="Call Tracker is taking too long; try a shorter date range.",
        error_detail="Call Tracker could not be loaded",
    )


# OPPORTUNITY_LEDGER_ENDPOINT
@router.get("/opportunities")
async def opportunity_history(
    days: int = Query(15, ge=1, le=90),
    exchange: str = Query(None, max_length=16),
    segment: str = Query(None, max_length=24),
    symbol: str = Query(None, max_length=80),
    index_only: bool = Query(False, description="Restrict results to NIFTY, BANKNIFTY, FINNIFTY, and SENSEX"),
    risk_status: str = Query(None, max_length=32),
    limit: int = Query(200, ge=1, le=500),
):
    """Read-only analysis opportunities, including entry-risk-denied candidates."""
    from app.services.opportunity_ledger import list_opportunities

    try:
        return await list_opportunities(
            days=days, exchange=exchange, segment=segment,
            symbol=symbol, index_only=index_only, risk_status=risk_status, limit=limit,
        )
    except Exception:
        logger.exception("Opportunity history query failed")
        raise HTTPException(500, detail="Opportunity history is unavailable")


@router.get("/daily-closing-report/latest")
async def latest_daily_closing_report():
    """Return the latest persisted IST closing report; read-only, paper observation only."""
    try:
        async with AsyncSessionLocal() as session:
            row = (await session.execute(
                select(DailyClosingReport)
                .order_by(DailyClosingReport.report_date_ist.desc())
                .limit(1)
            )).scalar_one_or_none()
        if row is None:
            return {
                "status": "not_available",
                "message": "No daily closing report has been saved yet.",
                "all_index_comparison": build_all_index_accuracy_comparison(None),
            }
        return {
            "status": "available",
            "report_date_ist": row.report_date_ist,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "report": row.payload,
            "all_index_comparison": build_all_index_accuracy_comparison(
                row.payload,
                report_date_ist=row.report_date_ist,
            ),
            "execution": "read_only_observation; no broker orders",
        }
    except Exception:
        logger.exception("Latest daily closing report query failed")
        raise HTTPException(500, detail="Daily closing report is unavailable")
