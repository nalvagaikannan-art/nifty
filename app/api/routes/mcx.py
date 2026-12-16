"""Integrated read-only MCX market and analysis API.

All endpoints use the shared Angel One session and verified instrument master.
No endpoint in this module places, previews, or submits broker orders.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_angel_session
from app.services.angel_one import AngelOneAuthError, AngelOneError, AngelOneSession
from app.services.mcx_analysis import analyze_mcx_futures
from app.services.opportunity_ledger import record_opportunity

logger = logging.getLogger(__name__)
router = APIRouter()


def _broker_error(exc: Exception) -> HTTPException:
    if isinstance(exc, AngelOneAuthError):
        return HTTPException(status_code=401, detail="Angel One authentication failed")
    return HTTPException(status_code=502, detail=f"MCX market data unavailable: {type(exc).__name__}")


@router.get("/catalog")
async def mcx_catalog(session: AngelOneSession = Depends(get_angel_session)):
    """Verified active MCX FUTCOM/OPTFUT coverage from Angel One instrument master."""
    try:
        return await session.get_mcx_commodity_catalog()
    except (AngelOneAuthError, AngelOneError) as exc:
        raise _broker_error(exc) from exc
    except Exception as exc:
        logger.exception("MCX catalog failed")
        raise _broker_error(exc) from exc


@router.get("/futures/{commodity}/contracts")
async def mcx_futures_contracts(
    commodity: str,
    session: AngelOneSession = Depends(get_angel_session),
):
    key = commodity.strip().upper()
    if not key.isalnum() or not 2 <= len(key) <= 24:
        raise HTTPException(status_code=400, detail="Invalid MCX commodity")
    try:
        contracts = await session.get_mcx_futures_contracts(key)
        return {
            "exchange": "MCX",
            "commodity": key,
            "source": "angel_one_instrument_master",
            "available": bool(contracts),
            "contracts": contracts,
        }
    except (AngelOneAuthError, AngelOneError) as exc:
        raise _broker_error(exc) from exc
    except Exception as exc:
        logger.exception("MCX contract lookup failed for %s", key)
        raise _broker_error(exc) from exc


@router.get("/futures/{commodity}/analysis")
async def mcx_futures_analysis(
    commodity: str,
    contract_symbol: str | None = Query(default=None, min_length=3, max_length=40),
    session: AngelOneSession = Depends(get_angel_session),
):
    """Analyse a selected verified FUTCOM contract, or the nearest when omitted."""
    key = commodity.strip().upper()
    if not key.isalnum() or not 2 <= len(key) <= 24:
        raise HTTPException(status_code=400, detail="Invalid MCX commodity")
    try:
        contracts = await session.get_mcx_futures_contracts(key)
        if not contracts:
            raise HTTPException(status_code=404, detail=f"No active MCX FUTCOM contract for {key}")
        contract = next((item for item in contracts if item["tradingsymbol"] == contract_symbol), None) if contract_symbol else contracts[0]
        if contract is None:
            raise HTTPException(status_code=404, detail="Selected MCX FUTCOM contract is not active for this commodity")
        quote = await session.get_mcx_futures_ltp(key, tradingsymbol=contract["tradingsymbol"])
        candles = await session.get_mcx_futures_candle_data(key, interval="FIVE_MINUTE", tradingsymbol=contract["tradingsymbol"])
        # Both market-data helpers must resolve the exact selected contract. Fail
        # closed if a provider response points to a different contract.
        resolved_symbols = {
            str(value.get("tradingsymbol") or "")
            for value in (quote or {},)
            if value.get("tradingsymbol")
        }
        if resolved_symbols and contract["tradingsymbol"] not in resolved_symbols:
            raise HTTPException(status_code=409, detail="MCX contract changed during data collection; refresh required")
        analysis = analyze_mcx_futures(candles, contract)

        # Persist directional MCX observations independently of broker/order execution.
        _mcx_action = str(analysis.get("action") or "WAIT").upper()
        if _mcx_action in ("LONG_FUTURES", "SHORT_FUTURES"):
            await record_opportunity(
                timestamp=analysis.get("last_candle_at"),
                exchange="MCX",
                segment="COMMODITY_FUTURES",
                symbol=key,
                instrument_type=str(contract.get("instrument_type") or "FUTCOM"),
                instrument_token=contract.get("token"),
                tradingsymbol=contract.get("tradingsymbol"),
                direction="LONG" if _mcx_action == "LONG_FUTURES" else "SHORT",
                opportunity_action="BUY FUTURES" if _mcx_action == "LONG_FUTURES" else "SELL FUTURES",
                quality_score=0,
                confidence=0,
                reference_price=analysis.get("ltp_reference"),
                expiry=contract.get("expiry"),
                lifecycle="CONFIRMED" if analysis.get("eligible") else "WATCH",
                risk_status="UNASSESSED",
                risk_reason="Technical MCX candidate; separate entry-risk approval is not implemented",
                data_source=analysis.get("source"),
                data_quality={
                    "candle_count": len(candles),
                    "candle_age_seconds": analysis.get("candle_age_seconds"),
                    "fresh": bool(analysis.get("eligible")),
                },
                evidence={
                    "rsi14": analysis.get("rsi14"),
                    "ema9": analysis.get("ema9"),
                    "ema21": analysis.get("ema21"),
                    "atr14": analysis.get("atr14"),
                    "risk_reward": analysis.get("risk_reward"),
                    "reason": analysis.get("reason"),
                },
                invalidation={
                    "stop_reference": analysis.get("stop_reference"),
                    "target_reference": analysis.get("target_reference"),
                },
            )
        return {
            "exchange": "MCX",
            "commodity": key,
            "contract": contract,
            "quote": quote,
            "candle_count": len(candles),
            "analysis": analysis,
            "execution_enabled": False,
            "mode": "ANALYSIS_ONLY",
        }
    except HTTPException:
        raise
    except (AngelOneAuthError, AngelOneError) as exc:
        raise _broker_error(exc) from exc
    except Exception as exc:
        logger.exception("MCX futures analysis failed for %s", key)
        raise _broker_error(exc) from exc


@router.get("/options/{commodity}/quote-probe")
async def mcx_option_quote_probe(
    commodity: str,
    session: AngelOneSession = Depends(get_angel_session),
):
    """Read-only one-pair OPTFUT quote probe; it never calls an order API."""
    key = commodity.strip().upper()
    if not key.isalnum() or not 2 <= len(key) <= 24:
        raise HTTPException(status_code=400, detail="Invalid MCX commodity")
    try:
        return await session.probe_mcx_optfut_quotes(key)
    except (AngelOneAuthError, AngelOneError) as exc:
        raise _broker_error(exc) from exc
    except Exception as exc:
        logger.exception("MCX OPTFUT quote probe failed for %s", key)
        raise _broker_error(exc) from exc
