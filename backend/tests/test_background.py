"""settle() returns even when a finished task's callback never ran."""
import asyncio
import signal

import pytest

from app.background import settle


@pytest.fixture(autouse=True)
def no_spinning():
    """A spin never yields, so an asyncio timeout can't end it; a signal can."""
    def stop(*_):
        raise AssertionError("settle() is spinning")
    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, 5)
    yield
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, before)


async def _nothing():
    pass


def test_a_finished_task_from_a_closed_loop_does_not_hang_it():
    running: set[asyncio.Task] = set()

    async def leave_one():
        task = asyncio.create_task(_nothing())
        await task
        running.add(task)

    asyncio.run(leave_one())
    asyncio.run(settle(running))
    assert not running


def test_an_unfinished_task_from_a_closed_loop_does_not_hang_it():
    running: set[asyncio.Task] = set()
    old = asyncio.new_event_loop()
    task = old.create_task(asyncio.sleep(0))
    running.add(task)
    asyncio.run(settle(running))
    assert not running
    old.run_until_complete(task)
    old.close()


async def test_it_waits_for_running_tasks_even_ones_that_fail():
    running: set[asyncio.Task] = set()
    finished = []

    async def work(fail):
        await asyncio.sleep(0.01)
        finished.append(fail)
        if fail:
            raise RuntimeError("store refused")

    tasks = [asyncio.create_task(work(fail)) for fail in (False, True)]
    for task in tasks:
        running.add(task)
        task.add_done_callback(running.discard)
    await settle(running)
    assert sorted(finished) == [False, True] and not running
    assert isinstance(tasks[1].exception(), RuntimeError)
