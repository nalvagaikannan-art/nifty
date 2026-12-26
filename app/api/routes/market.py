from typing import Optional
from fastapi import APIRouter, Depends, Query, HTTPException
from app.services.data_fetcher import DataFetcher
from app.exceptions import MarketDataError
from app.api.deps import get_fetcher, get_angel_session
from app.services.angel_one import AngelOneSession
from app.schemas import (MarketOptionChainResponse, MarketSpotResponse, MarketCandlesResponse, MarketVixResponse, MarketBreadthResponse)

router = APIRouter()

VALID_SYMBOLS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"}
VALID_INTERVALS = {"ONE_MINUTE", "THREE_MINUTE", "FIVE_MINUTE", "FIFTEEN_MINUTE", "THIRTY_MINUTE", "ONE_HOUR"}

@router.get("/fno-stock-scan")
async def fno_stock_scan(
    force_refresh: bool = Query(False),
    angel: AngelOneSession = Depends(get_angel_session),
):
    """Cached Angel One batch quote scan for the verified NSE F&O stock universe.

    This is a market-move shortlist, not an options trade recommendation.
    """
    try:
        return await angel.get_fno_stock_market_scan(cache_ttl=0 if force_refresh else 45)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"F&O stock scan unavailable: {e}")


@router.get("/symbols")
async def get_market_symbols(fetcher: DataFetcher = Depends(get_fetcher)):
    """Current supported indices and broker-master-verified NSE F&O stocks."""
    return await fetcher.get_market_symbol_universe()


@router.get("/spot/{symbol}", response_model=MarketSpotResponse)
async def get_spot(symbol: str, fetcher: DataFetcher = Depends(get_fetcher)):
    sym = symbol.strip().upper()
    if not await fetcher.is_supported_market_symbol(sym):
        raise HTTPException(400, detail=f"Unsupported or unavailable NSE F&O symbol: {symbol}")
    try:
        return await fetcher.get_spot(sym)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except MarketDataError as e:
        raise HTTPException(status_code=502, detail=str(e))

@router.get("/candles/{symbol}", response_model=MarketCandlesResponse)
async def get_candles(
    symbol: str,
    interval: str = Query("FIVE_MINUTE"),
    bars: int = Query(100, ge=10, le=300),
    fetcher: DataFetcher = Depends(get_fetcher),
):
    """Real intraday OHLCV series for charting (Live page price chart).
    Reuses the same Angel One/Zerodha intraday path multi-timeframe analysis
    already relies on (see MarketAnalyzer._safe_multi_timeframe) — this
    endpoint just exposes the raw series instead of collapsing it into
    indicators, since a chart needs the series itself.
    Returns {"available": false, "reason": ...} (HTTP 200, not an error)
    when no intraday-capable provider is configured — same "honest
    unavailable, never fabricated" convention used everywhere else in this
    app, so the frontend can show a clear message instead of a broken chart."""
    sym = symbol.strip().upper()
    if not await fetcher.is_supported_market_symbol(sym):
        raise HTTPException(400, detail=f"Unsupported or unavailable NSE F&O symbol: {symbol}")
    iv = interval.upper()
    if iv not in VALID_INTERVALS:
        raise HTTPException(400, detail=f"Unsupported interval: {interval}")
    try:
        return await fetcher.get_intraday_ohlc(sym, interval=iv, bars=bars)
    except MarketDataError as e:
        raise HTTPException(status_code=502, detail=str(e))

@router.get("/option-chain/{symbol}", response_model=MarketOptionChainResponse)
async def get_option_chain(symbol: str, expiry: Optional[str] = Query(None), fetcher: DataFetcher = Depends(get_fetcher)):
    sym = symbol.strip().upper()
    if not await fetcher.is_supported_market_symbol(sym):
        raise HTTPException(status_code=400, detail=f"Unsupported or unavailable NSE F&O symbol: {symbol}")
    try:
        return await fetcher.get_option_chain(sym, expiry)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except MarketDataError as e:
        raise HTTPException(status_code=502, detail=str(e))

@router.get("/mcx/catalog")
async def get_mcx_catalog(angel: AngelOneSession = Depends(get_angel_session)):
    """Dynamically discovered MCX commodities and their actual derivative coverage."""
    try:
        return await angel.get_mcx_commodity_catalog()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"MCX catalogue unavailable: {exc}")


@router.get("/mcx/contracts")
async def get_mcx_contracts(
    commodity: str = Query("GOLDPETAL", min_length=2, max_length=30),
    angel: AngelOneSession = Depends(get_angel_session),
):
    """Verified Angel One MCX FUTCOM contracts; isolated from NSE/BSE indices."""
    key = commodity.strip().upper()
    if not key.isalnum() or not 2 <= len(key) <= 24:
        raise HTTPException(status_code=400, detail="Invalid MCX commodity name")
    try:
        contracts = await angel.get_mcx_futures_contracts(key)
        return {"exchange": "MCX", "commodity": key, "available": bool(contracts), "contracts": contracts}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"MCX contract master unavailable: {exc}")


@router.get("/mcx/quote/{commodity}")
async def get_mcx_quote(
    commodity: str,
    tradingsymbol: Optional[str] = Query(None, min_length=3, max_length=40),
    angel: AngelOneSession = Depends(get_angel_session),
):
    """Angel One MCX FUTCOM LTP. No NSE, Yahoo or Zerodha substitution."""
    key = commodity.strip().upper()
    if not key.isalnum() or not 2 <= len(key) <= 24:
        raise HTTPException(status_code=400, detail="Invalid MCX commodity name")
    if not tradingsymbol:
        return {"available": False, "exchange": "MCX", "commodity": key,
                "reason": "Select an exact verified MCX FUTCOM contract first"}
    try:
        quote = await angel.get_mcx_futures_ltp(key, tradingsymbol=tradingsymbol)
        if not quote:
            return {"available": False, "exchange": "MCX", "commodity": key, "reason": "Angel One MCX quote unavailable"}
        return {"available": True, **quote}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"MCX quote unavailable: {exc}")


@router.get("/mcx/option-quote-probe/{commodity}")
async def probe_mcx_option_quote(
    commodity: str,
    angel: AngelOneSession = Depends(get_angel_session),
):
    """Temporary authenticated QA-only MCX OPTFUT quote probe; one CE/PE pair max."""
    key = commodity.strip().upper()
    if not key.isalnum() or key not in {
        "COPPER", "CRUDEOIL", "CRUDEOILM", "GOLD", "GOLDM",
        "NATGASMINI", "NATURALGAS", "SILVER", "SILVERM", "ZINC",
    }:
        raise HTTPException(status_code=400, detail="Unsupported MCX option commodity")
    try:
        return await angel.probe_mcx_optfut_quotes(key)
    except Exception as exc:
        # Do not expose broker internals, credentials, or response bodies.
        raise HTTPException(status_code=502, detail="MCX OPTFUT quote probe failed") from exc


@router.get("/mcx/candles/{commodity}")
async def get_mcx_candles(
    commodity: str,
    interval: str = Query("FIVE_MINUTE"),
    bars: int = Query(100, ge=10, le=300),
    tradingsymbol: Optional[str] = Query(None, min_length=3, max_length=40),
    angel: AngelOneSession = Depends(get_angel_session),
):
    """Historical candles from the resolved MCX FUTCOM contract only."""
    key = commodity.strip().upper()
    if not key.isalnum() or not 2 <= len(key) <= 24:
        raise HTTPException(status_code=400, detail="Invalid MCX commodity name")
    iv = interval.upper()
    if iv not in VALID_INTERVALS:
        raise HTTPException(status_code=400, detail=f"Unsupported interval: {interval}")
    if not tradingsymbol:
        return {"available": False, "exchange": "MCX", "commodity": key,
                "interval": iv, "candles": [],
                "reason": "Select an exact verified MCX FUTCOM contract first"}
    try:
        candles = await angel.get_mcx_futures_candle_data(key, iv, tradingsymbol=tradingsymbol)
        return {"available": bool(candles), "exchange": "MCX", "commodity": key, "interval": iv, "candles": candles[-bars:]}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"MCX candles unavailable: {exc}")


@router.get("/mcx/analysis/{commodity}")
async def get_mcx_analysis(
    commodity: str,
    tradingsymbol: Optional[str] = Query(None, min_length=3, max_length=40),
    angel: AngelOneSession = Depends(get_angel_session),
):
    """Conservative MCX futures-only technical analysis; never NSE options logic."""
    key = commodity.strip().upper()
    if not key.isalnum() or not 2 <= len(key) <= 24:
        raise HTTPException(status_code=400, detail="Invalid MCX commodity name")
    try:
        from app.services.mcx_analysis import analyze_mcx_futures
        contract_rows = await angel.get_mcx_futures_contracts(key)
        wanted = str(tradingsymbol or "").strip().upper()
        contract = (
            next((row for row in contract_rows if row.get("tradingsymbol") == wanted), None)
            if wanted else None
        )
        if not contract:
            return {"action": "WAIT", "eligible": False, "exchange": "MCX",
                    "instrument": key,
                    "reason": "Selected MCX FUTCOM contract is not in the active verified contract master"}
        candles = await angel.get_mcx_futures_candle_data(
            key, "FIVE_MINUTE", tradingsymbol=contract["tradingsymbol"]
        )
        result = analyze_mcx_futures(candles[-120:], contract)
        result["tradingsymbol"] = contract["tradingsymbol"]
        result["contract_expiry"] = contract["expiry"]
        return result
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"MCX analysis unavailable: {exc}")


@router.get("/vix", response_model=MarketVixResponse)
async def get_vix(fetcher: DataFetcher = Depends(get_fetcher)):
    return {"vix": await fetcher.get_volatility()}

@router.get("/breadth", response_model=MarketBreadthResponse)
async def get_breadth(fetcher: DataFetcher = Depends(get_fetcher)):
    return await fetcher.get_market_breadth()


@router.get("/universe")
async def get_unified_market_universe(
    fetcher: DataFetcher = Depends(get_fetcher),
    angel: AngelOneSession = Depends(get_angel_session),
):
    """Read-only market registry. NSE and MCX universes stay source-isolated."""
    result = {
        "nse": {"available": False, "indices": [], "stocks": [], "source": "nse_broker_verified"},
        "mcx": {
            "available": False,
            "source": "angel_one_instrument_master",
            "futures": [],
            "options_catalog": [],
            "options_live_supported": False,
        },
    }
    try:
        nse = await fetcher.get_market_symbol_universe()
        result["nse"] = {
            "available": bool(nse.get("indices") or nse.get("stocks")),
            "indices": list(nse.get("indices") or []),
            "stocks": list(nse.get("stocks") or []),
            "source": "nse_broker_verified",
        }
    except Exception as exc:
        result["nse"]["reason"] = f"NSE universe unavailable: {str(exc)[:240]}"

    try:
        mcx = await angel.get_mcx_commodity_catalog()
        commodities = list(mcx.get("commodities") or [])
        result["mcx"] = {
            "available": bool(mcx.get("available")),
            "source": mcx.get("source") or "angel_one_instrument_master",
            "futures": [
                item for item in commodities
                if int(item.get("futures_contracts") or 0) > 0
            ],
            "options_catalog": [
                item for item in commodities
                if int(item.get("options_contracts") or 0) > 0
            ],
            "options_live_supported": False,
        }
    except Exception as exc:
        result["mcx"]["reason"] = f"MCX catalogue unavailable: {str(exc)[:240]}"

    return result
