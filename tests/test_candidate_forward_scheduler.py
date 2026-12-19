import asyncio

import pytest

from app.services import candidate_forward_outcomes
from app.services import history_collector


@pytest.mark.asyncio
async def test_candidate_scheduler_retries_after_failure_and_stops_cleanly(
    monkeypatch,
):
    processor_calls = []
    sleep_calls = []

    async def fake_process_candidate_forward_outcomes():
        processor_calls.append(True)
        if len(processor_calls) == 1:
            raise RuntimeError("temporary grading failure")
        return {
            "opportunities_seen": 5,
            "outcomes_created": 25,
            "outcomes_graded": 0,
        }

    async def controlled_sleep(seconds):
        sleep_calls.append(seconds)
        # Startup delay, first retry interval, then cancel after cycle two.
        if len(sleep_calls) == 3:
            raise asyncio.CancelledError()

    monkeypatch.setattr(
        candidate_forward_outcomes,
        "process_candidate_forward_outcomes",
        fake_process_candidate_forward_outcomes,
    )
    monkeypatch.setattr(history_collector.asyncio, "sleep", controlled_sleep)

    with pytest.raises(asyncio.CancelledError):
        await history_collector.run_periodic_candidate_forward_outcomes()

    assert len(processor_calls) == 2
    assert sleep_calls[0] == (
        history_collector.CANDIDATE_OUTCOME_GRADING_START_DELAY_SEC
    )
    assert sleep_calls[1] == pytest.approx(
        history_collector.CANDIDATE_OUTCOME_GRADING_INTERVAL_SEC,
        abs=0.01,
    )
    assert sleep_calls[2] == pytest.approx(
        history_collector.CANDIDATE_OUTCOME_GRADING_INTERVAL_SEC,
        abs=0.01,
    )
