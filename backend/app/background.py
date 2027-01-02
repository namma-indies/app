"""Waiting for background tasks that modules start after a response has gone."""
import asyncio


async def settle(running: set[asyncio.Task]) -> None:
    """Wait until every task in `running` has finished.

    Finished tasks are dropped here rather than left to their done callback. A
    callback only runs when its loop turns, and gathering tasks that are all
    finished returns without letting it turn, so waiting for the callback can
    spin for ever. Tasks from another loop are dropped too: that loop has
    stopped, or this one cannot wait on it.
    """
    loop = asyncio.get_running_loop()
    while True:
        running.difference_update([t for t in running if t.done() or t.get_loop() is not loop])
        if not running:
            return
        await asyncio.wait(list(running))
