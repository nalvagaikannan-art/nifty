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
