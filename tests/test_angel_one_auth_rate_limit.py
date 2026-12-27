import sys
from types import ModuleType, SimpleNamespace

import pytest

import app.services.angel_one as angel_one_module
from app.services.angel_one import AngelOneSession


@pytest.mark.asyncio
async def test_login_and_logout_route_every_auth_sdk_call_through_shared_gate(monkeypatch):
    calls = []
    broker = SimpleNamespace(
        generateSession=lambda client, password, totp: {
            "status": True,
            "data": {"jwtToken": "jwt", "refreshToken": "refresh"},
        },
        getfeedToken=lambda: "feed",
        terminateSession=lambda client: {"status": True},
    )
    smart_api = ModuleType("SmartApi")
    smart_api.SmartConnect = lambda api_key: broker
    monkeypatch.setitem(sys.modules, "SmartApi", smart_api)

    for name, value in (
        ("angel_api_key", "key"),
        ("angel_client_id", "client"),
        ("angel_password", "password"),
        ("angel_totp_secret", "totp-secret"),
    ):
        monkeypatch.setattr(angel_one_module.settings, name, value)
    session = AngelOneSession()
    monkeypatch.setattr(session, "_get_totp", lambda: "123456")

    async def record_throttle(priority=None, call_name="unknown"):
        calls.append(("throttle", call_name))

    async def run_sdk(method_name, *args, **kwargs):
        calls.append(("sdk", method_name))
        return getattr(session._obj, method_name)(*args, **kwargs)

    monkeypatch.setattr(session, "_throttle", record_throttle)
    monkeypatch.setattr(session, "_run_sdk_call", run_sdk)

    login = await session.login()
    assert login["status"] == "success"
    await session.logout()

    assert calls == [
        ("throttle", "generateSession"),
        ("sdk", "generateSession"),
        ("throttle", "getfeedToken"),
        ("sdk", "getfeedToken"),
        ("throttle", "terminateSession"),
        ("sdk", "terminateSession"),
    ]



def test_smartapi_log_filter_redacts_credentials_and_keeps_diagnostic_context():
    import logging

    redactor = angel_one_module._SmartApiLogRedactionFilter()
    record = logging.LogRecord(
        "logzero_default",
        logging.ERROR,
        __file__,
        1,
        "SDK error Headers: {'X-PrivateKey': 'private-key-value', "
        "'Authorization': 'Bearer jwt-value'} Request: "
        "{'clientcode': 'client-value', 'password': 'password-value', "
        "'totp': 'totp-value'} Response: {'errorcode': 'AG8001'}",
        (),
        None,
    )

    assert redactor.filter(record) is True
    rendered = record.getMessage()
    for secret in (
        "private-key-value",
        "jwt-value",
        "client-value",
        "password-value",
        "totp-value",
    ):
        assert secret not in rendered
    assert "[REDACTED]" in rendered
    assert "AG8001" in rendered


def test_smartapi_log_redaction_install_is_idempotent():
    import logging

    sdk_logger = logging.getLogger("logzero_default")
    original = list(sdk_logger.filters)
    try:
        sdk_logger.filters = [
            item for item in sdk_logger.filters
            if not isinstance(item, angel_one_module._SmartApiLogRedactionFilter)
        ]
        angel_one_module._install_smartapi_log_redaction()
        angel_one_module._install_smartapi_log_redaction()
        assert sum(
            isinstance(item, angel_one_module._SmartApiLogRedactionFilter)
            for item in sdk_logger.filters
        ) == 1
    finally:
        sdk_logger.filters = original


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ({"status": False, "errorcode": "AG8001", "message": "Invalid Token"}, "invalid_token"),
        ({"status": False, "errorcode": "AG8002", "message": "Token Expired"}, "token_expired"),
        ({"status": False, "errorcode": "AG8003", "message": "Token missing"}, "token_missing"),
        ({"status": False, "errorcode": "AB2001", "message": "Internal Error"}, "provider_internal_error"),
        ({"status": False, "message": "Access denied because of exceeding access rate"}, "rate_limit"),
        (TimeoutError("provider timeout"), "timeout"),
    ],
)
def test_broker_error_classification_is_specific_and_safe(response, expected):
    assert AngelOneSession._broker_error_reason(response) == expected
