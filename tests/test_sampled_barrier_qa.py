from datetime import datetime, timedelta

import pytest

from app.services.forward_paper_outcomes import _sampled_stop_loss_outcome


T0 = datetime(2026, 12, 4, 10, 0, 0)


@pytest.mark.parametrize("action", ["BUY CE", "BUY PE"])
def test_buy_stop_crossing(action):
    result = _sampled_stop_loss_outcome(
        action, 100, {"sl": 90},
        [(T0, 95), (T0 + timedelta(minutes=1), 90)],
    )
    assert result["status"] == "STOP_LOSS_CROSSED_IN_SAMPLED_QUOTES"
    assert result["first_barrier"] == "STOP_LOSS"
    assert result["stop_loss_sampled_price"] == 90


@pytest.mark.parametrize("action", ["SELL CE", "SELL PE"])
def test_sell_stop_crossing(action):
    result = _sampled_stop_loss_outcome(
        action, 100, {"sl": 110},
        [(T0, 105), (T0 + timedelta(minutes=1), 110)],
    )
    assert result["status"] == "STOP_LOSS_CROSSED_IN_SAMPLED_QUOTES"
    assert result["first_barrier"] == "STOP_LOSS"


@pytest.mark.parametrize(
    "action,stop,prices",
    [
        ("BUY CE", 90, [95, 91, 92]),
        ("SELL PE", 110, [105, 109, 108]),
    ],
)
def test_stop_not_observed(action, stop, prices):
    rows = [(T0 + timedelta(minutes=i), p) for i, p in enumerate(prices)]
    result = _sampled_stop_loss_outcome(action, 100, {"sl": stop}, rows)
    assert result["status"] == "STOP_NOT_TOUCHED_IN_SAMPLED_QUOTES"


@pytest.mark.parametrize(
    "action,entry,stop,reason",
    [
        ("BUY CE", 100, 100, "BUY_STOP_LEVEL_NOT_BELOW_ENTRY"),
        ("SELL CE", 100, 100, "SELL_STOP_LEVEL_NOT_ABOVE_ENTRY"),
        ("WAIT", 100, 90, "UNSUPPORTED_ACTION"),
        ("BUY PE", 0, 90, "ENTRY_OR_STOP_LEVEL_MISSING_OR_INVALID"),
    ],
)
def test_invalid_levels_or_action(action, entry, stop, reason):
    result = _sampled_stop_loss_outcome(action, entry, {"sl": stop}, [(T0, 80)])
    assert result["status"] == "UNAVAILABLE"
    assert result["reason"] == reason


def test_empty_samples_are_unavailable():
    result = _sampled_stop_loss_outcome("BUY CE", 100, {"sl": 90}, [])
    assert result["status"] == "UNAVAILABLE"
    assert result["reason"] == "NO_HORIZON_BOUNDED_SAMPLED_QUOTES"


def test_first_crossing_uses_timestamp_order():
    rows = [
        (T0 + timedelta(minutes=2), 85),
        (T0 + timedelta(minutes=1), 90),
    ]
    result = _sampled_stop_loss_outcome("BUY CE", 100, {"sl": 90}, rows)
    assert result["stop_loss_sampled_price"] == 90
    assert result["stop_loss_at"] == (T0 + timedelta(minutes=1)).isoformat() + "Z"


def test_sampled_crossing_never_claims_execution():
    result = _sampled_stop_loss_outcome(
        "BUY CE", 100, {"sl": 90}, [(T0, 90)]
    )
    assert result["actual_trade"] is False
    assert result["execution_confirmed"] is False
    assert "cannot establish" in result["limitation"]
