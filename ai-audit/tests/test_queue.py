"""The queue: one job at a time for one object, a cancelled job ends together with its thread."""

import asyncio
import time

from audit.core.queue import JobQueue, in_thread


async def test_repeated_job_waits_for_the_cancelled_one(env):
    q, log = JobQueue(4), []

    def work(n):
        log.append(f"start {n}")
        time.sleep(0.4)
        log.append(f"end {n}")

    async def handler(ref, payload):
        await in_thread(work, payload["n"])
    q.register("x", handler)
    await q.start()
    q.enqueue("x", 1, n=1)
    while not log:
        await asyncio.sleep(0.01)
    q.cancel("x", 1)
    q.enqueue("x", 1, n=2)
    await q.idle(10)
    await q.stop()
    assert log == ["start 1", "end 1", "start 2", "end 2"]


async def test_other_objects_do_not_wait(env):
    q, live, peak = JobQueue(3), 0, 0

    async def handler(ref, _payload):
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        await asyncio.sleep(0.2)
        live -= 1
    q.register("x", handler)
    await q.start()
    for i in range(6):
        q.enqueue("x", i)
    await q.idle(10)
    await q.stop()
    assert peak == 3


async def test_stop_returns_after_the_threads(env):
    q, done = JobQueue(2), []

    async def handler(ref, _payload):
        await in_thread(lambda: (time.sleep(0.5), done.append(ref)))
    q.register("x", handler)
    await q.start()
    q.enqueue("x", 7)
    await asyncio.sleep(0.2)
    await q.stop()
    assert done == [7] and q.depth()["queued"] == 1, "an interrupted job continues after a restart"


async def test_stop_is_not_lost_when_a_job_arrives_at_the_same_moment(env):
    """On Python 3.11 the program could hang on closing: `asyncio.wait_for` swallowed the cancellation."""
    for steps in range(6):
        q = JobQueue(2)
        await q.start()
        await asyncio.sleep(0.02)
        q._wake.set()
        for _ in range(steps):
            await asyncio.sleep(0)
        await _stops(q, f"{steps} steps after the job")


async def test_stop_is_not_lost_when_a_job_is_cancelled_at_the_same_moment(env):
    for steps in range(6):
        q, live = JobQueue(1), asyncio.Event()

        async def handler(ref, _payload):
            live.set()
            await asyncio.sleep(30)
        q.register("x", handler)
        await q.start()
        q.enqueue("x", steps)
        await asyncio.wait_for(live.wait(), 5)
        q.cancel("x", steps)
        for _ in range(steps):
            await asyncio.sleep(0)
        await _stops(q, f"{steps} steps after the cancel")
        assert q.depth() == {"queued": 0, "running": 0}, "a job cancelled by a person does not come back"


async def _stops(q, when):
    tasks, stop = list(q._tasks), asyncio.ensure_future(q.stop())
    done, _ = await asyncio.wait({stop}, timeout=3)
    for t in tasks:  # so that a failure does not hang the test itself
        t.cancel()
    assert done, f"the queue did not stop: {when}"
