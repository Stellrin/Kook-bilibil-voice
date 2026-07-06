import asyncio
from concurrent.futures import Future
from typing import Any, Coroutine

from voice.models import Status
import voice.settings as settings


events: dict[Status, list] = {}
original_loop: asyncio.AbstractEventLoop | None = None


def on_event(event: Status):
    def _on_event_wrapper(func):
        events.setdefault(event, []).append(func)
        return func

    return _on_event_wrapper


async def trigger_event(event: Status, *args, **kwargs) -> None:
    for func in events.get(event, []):
        await func(*args, **kwargs)


def emit_event(event: Status, *args: Any, **kwargs: Any) -> Future | None:
    loop = original_loop
    if loop and loop.is_running():
        future = asyncio.run_coroutine_threadsafe(trigger_event(event, *args, **kwargs), loop)
        future.add_done_callback(_log_event_failure)
        return future
    return None


def _log_event_failure(future: Future) -> None:
    try:
        future.result()
    except Exception:
        if settings.log_enabled:
            settings.logger.exception("event handler failed")


async def start() -> None:
    global original_loop
    original_loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(1000)


async def run_async(task: Coroutine, timeout=10):
    if original_loop is None:
        raise RuntimeError("voice.start() has not been called")
    return asyncio.run_coroutine_threadsafe(task, original_loop).result(timeout=timeout)


def run() -> None:
    asyncio.run(start())
