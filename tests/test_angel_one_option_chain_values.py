"""Option-chain quote value normalization tests; no broker calls."""

from app.services.angel_one import _optional_quote_float


def test_missing_option_quote_fields_remain_unavailable():
    assert _optional_quote_float({}, "ltp") is None
    assert _optional_quote_float({"ltp": None}, "ltp") is None
    assert _optional_quote_float({"ltp": ""}, "ltp") is None


def test_real_zero_option_quote_value_is_preserved():
    assert _optional_quote_float({"opnInterestChange": 0}, "opnInterestChange") == 0.0


def test_option_quote_field_alias_falls_through_missing_primary_key():
    assert _optional_quote_float(
        {"opnInterest": None, "openInterest": "1250"},
        "opnInterest", "openInterest",
    ) == 1250.0


def test_invalid_and_non_finite_option_quote_values_are_unavailable():
    assert _optional_quote_float({"ltp": "not-a-number"}, "ltp") is None
    assert _optional_quote_float({"ltp": float("nan")}, "ltp") is None

