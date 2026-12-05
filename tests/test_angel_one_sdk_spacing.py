import asyncio
import time
from types import SimpleNamespace

import pytest

import app.services.angel_one as angel_one_module
from app.services.angel_one import AngelOneSession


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
