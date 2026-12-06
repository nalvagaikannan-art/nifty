import asyncio
from fastapi import APIRouter, Depends
from sqlalchemy import select
from app.services.market_analyzer import MarketAnalyzer
from app.services.history_service import save_market_snapshot
from app.api.deps import get_analyzer, get_angel_session, get_ai_engine
from app.services.angel_one import AngelOneSession
from app.services.ai_engine import AIEngine
from app.utils.helpers import is_market_hours_ist, now_ist, NSE_HOLIDAYS
from app.utils.market_session import derivative_chain_close_ist
from app.schemas import DashboardStatusResponse, DashboardSummaryResponse
from app.database import AsyncSessionLocal
from app.models import AnalysisResult, DailyClosingReport

router = APIRouter()


def _is_derivatives_chain_open_ist(now=None):
    """Whether the mixed-expiry index option-chain session is open."""
    now = now or now_ist()
    if now.tzinfo is not None:
        now = now.astimezone(now_ist().tzinfo)
    if now.weekday() >= 5 or now.date() in NSE_HOLIDAYS.get(now.year, set()):
        return False
    market_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
    close_time = derivative_chain_close_ist(now.date())
    market_close = now.replace(
        hour=close_time.hour, minute=close_time.minute, second=0, microsecond=0
    )
    return market_open <= now <= market_close


@router.get("/status", response_model=DashboardStatusResponse)
async def dashboard_status(
    angel: AngelOneSession = Depends(get_angel_session),
    ai: AIEngine = Depends(get_ai_engine),
):
    """Separate, honest status for the 3 things the dashboard's single
    static 'LIVE' badge used to conflate: AI provider, Angel One broker
    session, and whether the market is actually open right now. Each is
    reported independently so the UI can show 'AI: down, Angel One: up,
    Market: closed' instead of one misleading always-on 'LIVE' dot.
    Best-effort: any attribute this app version doesn't have yet degrades
    to False/unknown rather than 500ing the whole dashboard."""
    try:
        angel_connected = bool(getattr(angel, "is_configured", False))
    except Exception:
        angel_connected = False

    return {
        "ai_provider_configured": bool(ai.order),
        "ai_providers_available": ai.order,
        "angel_one_connected": angel_connected,
        "market_open": is_market_hours_ist(),
        "derivatives_chain_open": _is_derivatives_chain_open_ist(),
    }


@router.get("/summary", response_model=DashboardSummaryResponse)
async def dashboard_summary(analyzer: MarketAnalyzer = Depends(get_analyzer)):
    symbols = ["NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"]

    async def _one(sym):
        try:
            data = await analyzer.get_full_market_overview(sym)
            dec  = data.get("decision", {})
            return sym, {
                "price":       data["spot"]["price"],
                "change":      data["spot"].get("change_percent", 0),
                "high":        data["spot"].get("high", 0),
                "low":         data["spot"].get("low", 0),
                "pcr":         data.get("pcr", 0),
                "vix":         data.get("vix", 0),
                "max_pain":    data.get("max_pain", 0),
                "market_open": data["spot"].get("market_open", False),
                "market_bias":         dec.get("market_bias", "Sideways"),
                "bullish_probability": dec.get("bullish_probability", 50),
                "bearish_probability": dec.get("bearish_probability", 50),
                "preferred_side":      dec.get("preferred_side", "NONE"),
                "bull_score":  dec.get("bull_score", 0),
                "bear_score":  dec.get("bear_score", 0),
                "confidence":  dec.get("confidence", 0),
                "forecast":    dec.get("forecast", "Neutral"),
                "risk":        dec.get("risk", "Medium"),
            }
        except Exception as e:
            return sym, {"error": str(e)}

    pairs = await asyncio.gather(*(_one(s) for s in symbols))
    return dict(pairs)


@router.get("/daily-closing-report")
async def dashboard_daily_closing_report():
    """Return the latest persisted daily closing report; read-only."""
    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(DailyClosingReport)
                .order_by(DailyClosingReport.report_date_ist.desc())
                .limit(1)
            )
        ).scalars().first()

    if row is not None:
        return {
            "available": True,
            "timestamp": row.created_at.isoformat() if row.created_at else None,
            "report": row.payload if isinstance(row.payload, dict) else {},
        }

    # Backward compatibility for any report saved before the dedicated table existed.
    async with AsyncSessionLocal() as session:
        legacy = (
            await session.execute(
                select(AnalysisResult)
                .where(AnalysisResult.symbol == "ALL")
                .where(AnalysisResult.analysis_type == "daily_closing_report")
                .order_by(AnalysisResult.id.desc())
                .limit(1)
            )
        ).scalars().first()

    if legacy is None:
        return {"available": False, "report": None}

    return {
        "available": True,
        "timestamp": legacy.timestamp.isoformat() if legacy.timestamp else None,
        "report": legacy.result if isinstance(legacy.result, dict) else {},
    }
