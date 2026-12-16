import asyncio

import pytest
from fastapi import HTTPException

from app.api.routes.market import get_option_chain


class FakeStockChainFetcher:
    def __init__(self, supported=True, result=None):
        self.supported = supported
        self.result = result or {
            "symbol": "RELIANCE",
            "expiry": "31DEC2099",
            "all_expiries": ["31DEC2099"],
            "underlying_price": 2500.0,
            "data": [
                {
                    "strikePrice": 2500.0,
                    "expiryDate": "31DEC2099",
                    "CE": {
                        "lastPrice": 125.5,
                        "openInterest": None,
                        "changeinOpenInterest": 0.0,
                        "totalTradedVolume": None,
                    },
                    "PE": None,
                }
            ],
        }
        self.chain_calls = []

    async def is_supported_market_symbol(self, symbol):
        return self.supported

    async def get_option_chain(self, symbol, expiry=None):
        self.chain_calls.append((symbol, expiry))
        return self.result


def test_stock_option_chain_route_normalizes_symbol_and_passes_expiry():
    fetcher = FakeStockChainFetcher()

    result = asyncio.run(get_option_chain(" reliance ", "31DEC2099", fetcher))

    assert fetcher.chain_calls == [("RELIANCE", "31DEC2099")]
    assert result["symbol"] == "RELIANCE"
    assert result["data"][0]["CE"]["lastPrice"] == 125.5
    assert result["data"][0]["CE"]["openInterest"] is None
    assert result["data"][0]["CE"]["changeinOpenInterest"] == 0.0
    assert result["data"][0]["PE"] is None


def test_stock_option_chain_route_rejects_unverified_symbol_before_fetch():
    fetcher = FakeStockChainFetcher(supported=False)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_option_chain("UNKNOWN", None, fetcher))

    assert exc.value.status_code == 400
    assert fetcher.chain_calls == []
