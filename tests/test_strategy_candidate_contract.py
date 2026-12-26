import pytest

from app.api.routes.strategy import _candidate_contract_snapshot


def test_assessed_candidate_uses_canonical_v2_contract_not_pre_level_copy():
    canonical = {
        "symbol": "NIFTY",
        "entry_price": 150.0,
        "sl": 120.0,
        "t1": 180.0,
        "t2": 210.0,
        "t3": 240.0,
        "rr": 2.0,
    }
    original = {
        "symbol": "NIFTY",
        "entry_price": 150.0,
        "sl": 125.0,
        "t1": 170.0,
        "t2": 190.0,
        "t3": 210.0,
        "rr": 1.5,
    }

    result = _candidate_contract_snapshot(
        "BUY CE", "BUY CE", canonical, original
    )

    assert result == canonical
    assert result is not canonical


def test_assessed_candidate_falls_back_only_when_canonical_is_unavailable():
    original = {"symbol": "NIFTY", "entry_price": 150.0}
    result = _candidate_contract_snapshot("BUY CE", "BUY CE", None, original)
    assert result == original
    assert result is not original


def test_unassessed_candidate_does_not_reuse_another_actions_contract():
    result = _candidate_contract_snapshot(
        "BUY PE",
        "BUY CE",
        {"symbol": "NIFTY", "type": "CE"},
        {"symbol": "NIFTY", "type": "CE"},
    )
    assert result is None
