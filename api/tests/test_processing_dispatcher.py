"""Concurrency contract for the in-process queued-attempt dispatcher."""

import asyncio
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services import processing


def test_processing_concurrency_setting_is_bounded() -> None:
    assert Settings().processing_max_concurrency == 2
    assert Settings(processing_max_concurrency=8).processing_max_concurrency == 8
    with pytest.raises(ValidationError):
        Settings(processing_max_concurrency=9)
    with pytest.raises(ValidationError):
        Settings(processing_max_concurrency=0)


def test_dispatcher_starts_only_available_slots_and_drains_over_cycles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def execute() -> None:
        started: list[tuple[object, object]] = []
        release = asyncio.Event()

        async def fake_process(invoice_id: object, attempt_id: object) -> None:
            started.append((invoice_id, attempt_id))
            await release.wait()

        monkeypatch.setattr(processing, "process_invoice_attempt", fake_process)
        queued = [(uuid4(), uuid4()) for _ in range(7)]
        in_flight: set[asyncio.Task[None]] = set()

        first_started = await processing._start_queued_attempts(
            queued, in_flight, max_concurrency=2
        )
        await asyncio.sleep(0)
        assert first_started == 2
        assert len(in_flight) == 2
        assert len(started) == 2

        # Release both workers, then let a later dispatch cycle refill the pool.
        tasks = list(in_flight)
        release.set()
        await asyncio.gather(*tasks)
        await asyncio.sleep(0)
        assert not in_flight

        second_started = await processing._start_queued_attempts(
            queued[2:], in_flight, max_concurrency=2
        )
        await asyncio.sleep(0)
        assert second_started == 2
        assert len(in_flight) <= 2
        assert len(started) == 4

        tasks = list(in_flight)
        release.set()
        await asyncio.gather(*tasks)
        await asyncio.sleep(0)

        # After completed workers are removed, the remaining queue is eligible next poll.
        third_started = await processing._start_queued_attempts(
            queued[4:], in_flight, max_concurrency=2
        )
        await asyncio.sleep(0)
        assert third_started == 2
        assert len(in_flight) <= 2
        assert len(started) == 6
        tasks = list(in_flight)
        release.set()
        await asyncio.gather(*tasks)
        await asyncio.sleep(0)

        final_started = await processing._start_queued_attempts(
            queued[6:], in_flight, max_concurrency=2
        )
        await asyncio.sleep(0)
        assert final_started == 1
        assert len(started) == 7
        assert len(in_flight) <= 2
        tasks = list(in_flight)
        release.set()
        await asyncio.gather(*tasks)

    asyncio.run(execute())


def test_dispatcher_never_starts_more_than_remaining_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def execute() -> None:
        release = asyncio.Event()

        async def fake_process(_invoice_id: object, _attempt_id: object) -> None:
            await release.wait()

        monkeypatch.setattr(processing, "process_invoice_attempt", fake_process)
        in_flight: set[asyncio.Task[None]] = set()
        queued = [(uuid4(), uuid4()) for _ in range(5)]

        await processing._start_queued_attempts(queued[:1], in_flight, max_concurrency=2)
        await asyncio.sleep(0)
        assert len(in_flight) == 1
        started = await processing._start_queued_attempts(
            queued[1:], in_flight, max_concurrency=2
        )
        await asyncio.sleep(0)
        assert started == 1
        assert len(in_flight) == 2

        tasks = list(in_flight)
        release.set()
        await asyncio.gather(*tasks)
        await asyncio.sleep(0)
        assert not in_flight

    asyncio.run(execute())


def test_dispatcher_wakeup_is_safe_from_fastapi_background_threads() -> None:
    async def execute() -> None:
        wakeup = asyncio.Event()
        processing._dispatcher_wakeup = wakeup
        processing._dispatcher_loop = asyncio.get_running_loop()
        try:
            await asyncio.to_thread(processing.notify_queued_attempts)
            await asyncio.wait_for(wakeup.wait(), timeout=0.5)
        finally:
            processing._dispatcher_wakeup = None
            processing._dispatcher_loop = None

    asyncio.run(execute())
