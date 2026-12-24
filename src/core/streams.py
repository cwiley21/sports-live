"""One upstream SSE producer per watched resource, with bounded per-viewer queues.

Viewers of the same resource share a single polling producer. A new viewer first receives the
latest snapshot (replay), slow viewers drop their oldest queued events rather than growing
memory, and the producer is cancelled when the last viewer disconnects or the app shuts down.
Everything here is process-local.
"""

import asyncio
import logging

logger = logging.getLogger("nfl_live.streams")

_END = object()
_QUEUE_SIZE = 4
# Errors describe a moment, not state: never replay one to a viewer who joins later.
_TRANSIENT_EVENTS = ("upstream_error",)
# Replayed first so a late joiner learns the data's provenance before the snapshot it describes.
_REPLAY_FIRST = ("provenance",)


class SharedStreams:
    def __init__(self):
        self.active: dict = {}

    async def subscribe(self, key, factory):
        """Async generator of events for `key`; `factory()` returns the producer's async iterator."""
        queue = asyncio.Queue(maxsize=_QUEUE_SIZE)
        state = self.active.get(key)
        if state is None:
            # latest: the newest non-transient event per event name, so a provenance event never
            # displaces the snapshot (and vice versa) in the replay to a late joiner.
            state = {"queues": set(), "latest": {}, "task": None}
            self.active[key] = state
        state["queues"].add(queue)
        for event in self._replay(state["latest"]):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)
        if state["task"] is None:
            state["task"] = asyncio.create_task(self._produce(key, state, factory))
        try:
            while True:
                event = await queue.get()
                if event is _END:
                    return
                yield event
        finally:
            state["queues"].discard(queue)
            if not state["queues"]:
                if self.active.get(key) is state:
                    self.active.pop(key, None)
                task = state["task"]
                task.cancel()
                # Wait for the producer's cleanup, but never swallow this viewer's own cancellation.
                await asyncio.gather(task, return_exceptions=True)

    async def _produce(self, key, state, factory):
        try:
            async for event in factory():
                name = event.get("event")
                if name not in _TRANSIENT_EVENTS:
                    state["latest"].pop(name, None)  # re-insert so replay keeps arrival order
                    state["latest"][name] = event
                self._publish(state, event)
        except Exception:
            logger.exception("shared stream producer failed for %r", key)
        finally:
            self._publish(state, _END)
            if self.active.get(key) is state:
                self.active.pop(key, None)

    @staticmethod
    def _replay(latest: dict) -> list:
        """Replay order: provenance first, then every other kept event in arrival order."""
        events = list(latest.values())
        return sorted(events, key=lambda ev: ev.get("event") not in _REPLAY_FIRST)

    @staticmethod
    def _publish(state, event):
        for queue in state["queues"]:
            if queue.full():
                queue.get_nowait()  # slow viewers keep the newest events, never unbounded history
            queue.put_nowait(event)

    async def close(self):
        """Cancel every producer (application shutdown); viewers receive end-of-stream."""
        tasks = [state["task"] for state in self.active.values() if state["task"] is not None]
        self.active.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
