import pytest

from app.services.contract_specs import resolve_lot_size


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("NIFTY", 65),
        ("BANKNIFTY", 30),
        ("FINNIFTY", 60),
    ],
)
def test_current_contract_lot_size_fallbacks(symbol, expected):
    assert resolve_lot_size(symbol) == expected


@pytest.mark.parametrize("lot_size", [20, 25])
def test_sensex_uses_expiry_specific_chain_lot_size(lot_size):
    assert resolve_lot_size("SENSEX", {"lot_size": lot_size}) == lot_size


def test_sensex_without_expiry_specific_chain_lot_size_fails_closed():
    assert resolve_lot_size("SENSEX") == 0
    assert resolve_lot_size("SENSEX", {"lot_size": 0}) == 0
    assert resolve_lot_size("SENSEX", {}) == 0


def test_unknown_symbol_without_chain_metadata_returns_zero():
    assert resolve_lot_size("UNKNOWN") == 0
