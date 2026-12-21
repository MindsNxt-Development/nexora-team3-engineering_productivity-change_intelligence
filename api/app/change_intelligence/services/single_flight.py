"""Share one in-flight coroutine between concurrent callers with the same key.

Each key has its own task, so unrelated keys never wait on each other. The
entry is removed when the task finishes, whether it succeeded or failed, so a
failure never blocks a later attempt. A caller that is cancelled does not
cancel the shared work for the others.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Hashable
from typing import Generic, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class SingleFlight(Generic[K, V]):
    def __init__(self) -> None:
        self._inflight: dict[K, asyncio.Task[V]] = {}

    def in_flight(self, key: K) -> bool:
        task = self._live(key)
        return task is not None

    async def run(self, key: K, factory: Callable[[], Awaitable[V]]) -> V:
        task = self._live(key)
        if task is None:
            task = asyncio.ensure_future(factory())
            self._inflight[key] = task
            task.add_done_callback(lambda done, key=key: self._forget(key, done))
        return await asyncio.shield(task)

    def clear(self) -> None:
        self._inflight.clear()

    def _live(self, key: K) -> asyncio.Task[V] | None:
        task = self._inflight.get(key)
        if task is None:
            return None
        # Tasks from a closed or different event loop cannot be awaited here.
        if task.done() or task.get_loop() is not asyncio.get_running_loop():
            self._inflight.pop(key, None)
            return None
        return task

    def _forget(self, key: K, task: asyncio.Task[V]) -> None:
        if self._inflight.get(key) is task:
            del self._inflight[key]
        if not task.cancelled():
            # Mark the exception retrieved so an unobserved failure is not logged twice.
            task.exception()
