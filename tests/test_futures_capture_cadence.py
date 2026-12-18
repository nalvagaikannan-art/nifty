from app.services import futures_candle_store as store


def test_lookback_covers_at_least_two_polls():
    assert store.FETCH_LOOKBACK_MINUTES * 60 >= 2 * store.POLL_INTERVAL_SECONDS


def test_capture_is_not_polled_faster_than_three_minutes():
    assert store.POLL_INTERVAL_SECONDS >= 180
