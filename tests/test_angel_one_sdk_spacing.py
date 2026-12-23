import asyncio
import time
from types import SimpleNamespace

import pytest

import app.services.angel_one as angel_one_module
from app.services.angel_one import (
    ANGEL_PRIORITY_BACKGROUND,
    ANGEL_PRIORITY_HIGH,
    AngelOneSession,
    reset_angel_call_priority,
    set_angel_call_priority,
)


@pytest.mark.asyncio
async def test_sdk_calls_keep_minimum_gap_between_actual_starts(monkeypatch):
    monkeypatch.setattr(angel_one_module, "_MIN_CALL_INTERVAL", 0.05)
    session = AngelOneSession()
    starts = []

    def broker_call():
        starts.append(time.monotonic())
        time.sleep(0.005)
        return {"status": True}

    session._obj = SimpleNamespace(ping=broker_call)

    results = await asyncio.gather(
        session._run_sdk_call("ping"),
        session._run_sdk_call("ping"),
    )

    assert all(result["status"] is True for result in results)
    assert len(starts) == 2
    assert starts[1] - starts[0] >= 0.045


@pytest.mark.asyncio
async def test_sdk_call_waits_for_shared_rate_limit_cooldown(monkeypatch):
    monkeypatch.setattr(angel_one_module, "_MIN_CALL_INTERVAL", 0.0)
    session = AngelOneSession()
    session._rate_limit_cooldown_until = time.time() + 0.06
    starts = []

    def broker_call():
        starts.append(time.monotonic())
        return {"status": True}

    session._obj = SimpleNamespace(ping=broker_call)
    before = time.monotonic()

    await session._run_sdk_call("ping")

    assert starts[0] - before >= 0.05


def test_new_rate_limit_event_never_shortens_existing_cooldown():
    session = AngelOneSession()
    existing_deadline = time.time() + 20.0
    session._rate_limit_cooldown_until = existing_deadline

    session._record_rate_limit("concurrent_retry")

    assert session._rate_limit_cooldown_until >= existing_deadline


@pytest.mark.asyncio
async def test_foreground_sdk_call_overtakes_queued_background_call(monkeypatch):
    monkeypatch.setattr(angel_one_module, "_MIN_CALL_INTERVAL", 0.0)
    session = AngelOneSession()
    session._rate_limit_cooldown_until = time.time() + 0.08
    order = []
    session._obj = SimpleNamespace(
        background=lambda: order.append("background"),
        foreground=lambda: order.append("foreground"),
    )

    background_token = set_angel_call_priority(ANGEL_PRIORITY_BACKGROUND)
    background_task = asyncio.create_task(session._run_sdk_call("background"))
    reset_angel_call_priority(background_token)

    await asyncio.sleep(0.01)
    foreground_token = set_angel_call_priority(ANGEL_PRIORITY_HIGH)
    foreground_task = asyncio.create_task(session._run_sdk_call("foreground"))
    reset_angel_call_priority(foreground_token)

    await asyncio.gather(background_task, foreground_task)

    assert order == ["foreground", "background"]


@pytest.mark.asyncio
async def test_sdk_boundary_applies_shared_cooldown_for_rate_limit_json_response(monkeypatch):
    monkeypatch.setattr(angel_one_module, "_MIN_CALL_INTERVAL", 0.0)
    session = AngelOneSession()
    session._obj = SimpleNamespace(
        ping=lambda: {
            "status": False,
            "errorcode": "AB1021",
            "message": "Exceeding access rate",
        }
    )

    before = time.time()
    response = await session._run_sdk_call("ping")

    assert response["status"] is False
    assert session._rate_limit_cooldown_until >= before + 7.5


@pytest.mark.asyncio
async def test_sdk_boundary_applies_shared_cooldown_when_sdk_raises(monkeypatch):
    monkeypatch.setattr(angel_one_module, "_MIN_CALL_INTERVAL", 0.0)
    session = AngelOneSession()

    def broker_call():
        raise RuntimeError("AB1021: Exceeding access rate")

    session._obj = SimpleNamespace(ping=broker_call)

    before = time.time()
    with pytest.raises(RuntimeError, match="AB1021"):
        await session._run_sdk_call("ping")

    assert session._rate_limit_cooldown_until >= before + 7.5


@pytest.mark.asyncio
async def test_sdk_boundary_does_not_cooldown_successful_response_with_rate_limit_word(monkeypatch):
    monkeypatch.setattr(angel_one_module, "_MIN_CALL_INTERVAL", 0.0)
    session = AngelOneSession()
    session._obj = SimpleNamespace(
        ping=lambda: {
            "status": True,
            "data": {"note": "rate limit configuration metadata"},
        }
    )

    response = await session._run_sdk_call("ping")

    assert response["status"] is True
    assert session._rate_limit_cooldown_until == 0.0


@pytest.mark.parametrize(
    "message, expected",
    [
        ("Access denied because of exceeding access rate", True),
        ("Access denied: invalid token", False),
        ("Access denied by account permissions", False),
    ],
)
def test_rate_limit_matcher_requires_specific_access_denied_message(message, expected):
    session = AngelOneSession()
    assert session._is_rate_limit_error(message) is expected
