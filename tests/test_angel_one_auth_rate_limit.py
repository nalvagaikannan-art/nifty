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



def test_smartapi_log_filter_redacts_credentials_and_preserves_error_code(monkeypatch):
    import logging

    monkeypatch.setattr(angel_one_module.settings, "angel_api_key", "api-key-secret")
    monkeypatch.setattr(angel_one_module.settings, "angel_password", "password-secret")
    monkeypatch.setattr(angel_one_module.settings, "angel_totp_secret", "totp-seed-secret")
    message = (
        "Error AG8001 Headers: {'X-PrivateKey': 'private-key-secret', "
        "'Authorization': 'Bearer jwt-secret', 'api_key': 'api-key-secret'}, Request: "
        "{'clientcode': 'client-secret', 'password': 'password-secret', "
        "'totp': '123456'}, seed=totp-seed-secret"
    )
    record = logging.LogRecord(
        name="logzero_default", level=logging.ERROR, pathname=__file__,
        lineno=1, msg=message, args=(), exc_info=None,
    )

    assert angel_one_module._SmartApiSecretRedactionFilter().filter(record)
    rendered = record.getMessage()
    for secret in (
        "private-key-secret", "jwt-secret", "client-secret",
        "password-secret", "123456", "api-key-secret", "totp-seed-secret",
    ):
        assert secret not in rendered
    assert "AG8001" in rendered
    assert "[REDACTED]" in rendered
