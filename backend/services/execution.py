"""Bounded workers with cooperative cancellation for local I/O."""
import asyncio
from backend.services.workers import BoundedWorkers
import threading
import time

_executor = BoundedWorkers(2, 8, "chat-io")


def check_deadline(deadline=None, cancelled=None):
    if (cancelled is not None and cancelled.is_set()) or (deadline is not None and time.monotonic() >= deadline):
        raise TimeoutError("Local I/O deadline exceeded")


async def run_blocking(operation, *args, deadline):
    check_deadline(deadline)
    cancelled = threading.Event()

    def invoke():
        check_deadline(deadline, cancelled)
        return operation(*args, deadline=deadline, cancelled=cancelled)

    future = asyncio.wrap_future(_executor.submit(invoke))
    try:
        return await asyncio.wait_for(future, timeout=max(0, deadline - time.monotonic()))
    except BaseException:
        # Cancelling an asyncio Future alone cannot stop a running thread.
        cancelled.set()
        raise
