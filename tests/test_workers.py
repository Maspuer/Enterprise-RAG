import asyncio
import threading
import unittest
from backend.services.workers import BoundedWorkers
from backend.services.errors import ServiceFailure


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_continuous_timeouts_keep_running_capacity_until_work_finishes(self):
        pool = BoundedWorkers(2, 2, "test")
        release = threading.Event()
        entered = [threading.Event(), threading.Event()]
        def slow(index):
            entered[index].set()
            release.wait(2)
        try:
            for index in range(2):
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(pool.run(slow, index), .05)
                self.assertTrue(entered[index].is_set())
            for _ in range(10):
                with self.assertRaises(ServiceFailure) as raised:
                    await pool.run(lambda: "must not enqueue")
                self.assertEqual(raised.exception.code, "service_busy")
            release.set()
            # Wait for actual worker completion, not only cancelled async wrappers.
            await asyncio.to_thread(pool.shutdown)
        finally:
            release.set()
            pool.shutdown()

    async def test_queued_cancellation_frees_only_queued_slot_then_service_recovers(self):
        pool = BoundedWorkers(1, 2, "test")
        release, entered = threading.Event(), threading.Event()
        ran = threading.Event()
        def slow():
            entered.set()
            release.wait(2)
        first = asyncio.create_task(pool.run(slow))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(pool.run(ran.set), .02)
            self.assertFalse(ran.is_set())
            release.set()
            await first
            self.assertEqual(await pool.run(lambda: "healthy"), "healthy")
        finally:
            release.set()
            await asyncio.to_thread(pool.shutdown)
