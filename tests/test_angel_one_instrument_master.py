"""Unit tests for the filtered Angel One instrument master.

These tests use synthetic instrument rows only; no broker or network calls.
"""
import asyncio
import json
import pytest
from datetime import date

from app.services.angel_one import AngelOneSession, AngelOneError


def _master_rows():
    rows = []
    for name, exchange in (
        ("NIFTY", "NFO"),
        ("BANKNIFTY", "NFO"),
        ("FINNIFTY", "NFO"),
        ("SENSEX", "BFO"),
    ):
        rows.append({
            "name": name,
            "exch_seg": exchange,
            "instrumenttype": "OPTIDX",
            "expiry": "31DEC2099",
            "token": f"IDX-{name}",
        })

    rows.extend([
        {
            "name": "RELIANCE", "exch_seg": "NFO",
            "instrumenttype": "OPTSTK", "expiry": "31DEC2099",
            "token": "OPT-RELIANCE", "symbol": "RELIANCE31DEC20992500CE",
        },
        {
            "name": "RELIANCE", "exch_seg": "NFO",
            "instrumenttype": "FUTSTK", "expiry": "31DEC2099",
            "token": "FUT-RELIANCE", "symbol": "RELIANCE31DEC2099FUT",
        },
        {
            "name": "RELIANCE", "exch_seg": "NSE",
            "instrumenttype": "", "token": "EQ-RELIANCE",
            "symbol": "RELIANCE-EQ",
        },
        {
            "name": "TCS", "exch_seg": "NSE",
            "instrumenttype": "", "token": "EQ-TCS",
            "symbol": "TCS-EQ",
        },
        {
            "name": "ABC", "exch_seg": "NFO",
            "instrumenttype": "OPTSTK", "expiry": "31DEC2099",
            "token": "OPT-ABC", "symbol": "ABC31DEC2099100CE",
        },
        {
            "name": "NIFTY", "exch_seg": "NFO",
            "instrumenttype": "OPTSTK", "expiry": "31DEC2099",
            "token": "BAD-INDEX-STOCK", "symbol": "NIFTY31DEC2099CE",
        },
        {
            "name": "GOLDPETAL", "exch_seg": "MCX",
            "instrumenttype": "FUTCOM", "expiry": "31DEC2099",
            "token": "MCX-FUT-GOLDPETAL", "symbol": "GOLDPETAL31DEC2099FUT",
        },
        {
            "name": "COPPER", "exch_seg": "MCX",
            "instrumenttype": "OPTFUT", "expiry": "31DEC2099",
            "token": "MCX-OPT-COPPER", "symbol": "COPPER31DEC2099CE",
        },
    ])
    return rows


def test_filter_keeps_all_indices_and_only_fno_stock_contracts_and_cash():
    filtered = AngelOneSession._filter_instrument_master_rows(_master_rows())

    assert {row["name"] for row in filtered if row["instrumenttype"] == "OPTIDX"} == {
        "NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"
    }
    assert {
        row["instrumenttype"] for row in filtered
        if row.get("name") == "RELIANCE"
    } == {"OPTSTK", "FUTSTK", ""}
    assert any(
        row.get("symbol") == "RELIANCE-EQ" and row.get("exch_seg") == "NSE"
        for row in filtered
    )
    assert not any(row.get("symbol") == "TCS-EQ" for row in filtered)
    assert not any(row.get("token") == "BAD-INDEX-STOCK" for row in filtered)


def test_versioned_cache_round_trip_keeps_stock_and_sensex_rows(tmp_path):
    rows = AngelOneSession._filter_instrument_master_rows(_master_rows())
    cache_file = tmp_path / "instruments.json"
    today = date(2026, 11, 23)

    AngelOneSession._save_persistent_instrument_cache(
        cache_file, today, rows
    )
    loaded = AngelOneSession._load_persistent_instrument_cache(
        cache_file, today
    )

    assert loaded == rows
    assert any(
        row.get("name") == "SENSEX" and row.get("exch_seg") == "BFO"
        for row in loaded
    )
    assert any(
        row.get("name") == "RELIANCE"
        and row.get("instrumenttype") == "OPTSTK"
        for row in loaded
    )
    assert any(
        row.get("symbol") == "RELIANCE-EQ" for row in loaded
    )
    mcx_rows = [row for row in loaded if row.get("exch_seg") == "MCX"]
    assert {row.get("instrumenttype") for row in mcx_rows} == {"FUTCOM", "OPTFUT"}
    assert {row.get("token") for row in mcx_rows} == {
        "MCX-FUT-GOLDPETAL", "MCX-OPT-COPPER"
    }


@pytest.mark.parametrize(
    "missing_index",
    ["NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"],
)
def test_cache_missing_any_supported_index_is_rejected(tmp_path, missing_index):
    rows = [
        row for row in AngelOneSession._filter_instrument_master_rows(_master_rows())
        if row.get("name") != missing_index
    ]
    cache_file = tmp_path / f"missing-{missing_index}.json"
    today = date(2026, 11, 23)

    AngelOneSession._save_persistent_instrument_cache(
        cache_file, today, rows
    )

    assert AngelOneSession._load_persistent_instrument_cache(
        cache_file, today
    ) is None


def test_legacy_index_only_cache_is_rejected(tmp_path):
    cache_file = tmp_path / "legacy.json"
    cache_file.write_text(
        json.dumps({
            "cache_day": "2026-11-23",
            "rows": _master_rows()[:4],
        }),
        encoding="utf-8",
    )

    assert AngelOneSession._load_persistent_instrument_cache(
        cache_file, date(2026, 11, 23)
    ) is None



def test_incomplete_chunked_master_uses_complete_whole_file_fallback(
    tmp_path, monkeypatch
):
    session = AngelOneSession()
    monkeypatch.setattr(
        AngelOneSession, "_INSTRUMENT_CACHE_FILE",
        tmp_path / "instrument-cache.json",
    )

    partial = [
        row for row in _master_rows()
        if row.get("name") != "FINNIFTY"
    ]
    full = _master_rows()
    calls = {"chunked": 0, "whole": 0}

    async def chunked():
        calls["chunked"] += 1
        return partial

    async def whole():
        calls["whole"] += 1
        return full

    session._download_instrument_master_chunked = chunked
    session._download_instrument_master_whole = whole

    asyncio.run(session._ensure_instruments())

    assert calls == {"chunked": 1, "whole": 1}
    assert AngelOneSession._instrument_master_is_complete(
        session._instruments
    )
    assert session._INSTRUMENT_CACHE_FILE.is_file()


def test_incomplete_chunked_and_whole_master_are_rejected_without_caching(
    tmp_path, monkeypatch
):
    session = AngelOneSession()
    cache_file = tmp_path / "instrument-cache.json"
    monkeypatch.setattr(
        AngelOneSession, "_INSTRUMENT_CACHE_FILE", cache_file
    )

    partial = [
        row for row in _master_rows()
        if row.get("name") != "SENSEX"
    ]

    async def chunked():
        return partial

    async def whole():
        return partial

    session._download_instrument_master_chunked = chunked
    session._download_instrument_master_whole = whole

    with pytest.raises(AngelOneError, match="Instrument master incomplete"):
        asyncio.run(session._ensure_instruments())

    assert session._instruments is None
    assert not cache_file.exists()
