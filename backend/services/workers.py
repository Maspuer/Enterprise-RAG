"""Bound submitted + running sync work, including work whose async caller timed out."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
from backend.services.errors import ServiceFailure


class BoundedWorkers:
    def __init__(self, workers, capacity, name):
        if workers < 1 or capacity < workers:
            raise ValueError("Invalid worker limits")
        self.executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)
        self.slots = threading.BoundedSemaphore(capacity)

    def submit(self, operation, *args):
        if not self.slots.acquire(blocking=False):
            raise ServiceFailure("service_busy")
        try:
            future = self.executor.submit(operation, *args)
        except BaseException:
            self.slots.release()
            raise
        # A cancelled asyncio wrapper cannot free a slot still used by a running thread.
        future.add_done_callback(lambda _: self.slots.release())
        return future

    async def run(self, operation, *args):
        return await asyncio.wrap_future(self.submit(operation, *args))

    def shutdown(self):
        self.executor.shutdown(wait=True, cancel_futures=True)
