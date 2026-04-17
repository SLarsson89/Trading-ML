"""In-process event bus for live-streaming progress to the UI.

Per run_id we keep a deque of recent events + a list of queues that each SSE
subscriber drains. `publish` pushes a dict to every subscriber and the recent
history so new subscribers get the current state.
"""
from __future__ import annotations

import queue
import threading
import time
from collections import defaultdict, deque
from typing import Dict, Iterable, Optional


class EventBus:
    def __init__(self, history_size: int = 200):
        self._lock = threading.RLock()
        self._history: Dict[str, deque] = defaultdict(lambda: deque(maxlen=history_size))
        self._subs: Dict[str, list[queue.Queue]] = defaultdict(list)
        self._closed: set[str] = set()

    def publish(self, run_id: str, event: dict) -> None:
        event = {**event, "ts": event.get("ts") or time.time()}
        with self._lock:
            self._history[run_id].append(event)
            for q in list(self._subs[run_id]):
                try:
                    q.put_nowait(event)
                except queue.Full:
                    pass

    def close(self, run_id: str) -> None:
        with self._lock:
            self._closed.add(run_id)
            for q in list(self._subs[run_id]):
                try:
                    q.put_nowait({"type": "_done"})
                except queue.Full:
                    pass

    def subscribe(self, run_id: str) -> "Subscription":
        q: queue.Queue = queue.Queue(maxsize=1000)
        with self._lock:
            for ev in self._history[run_id]:
                try:
                    q.put_nowait(ev)
                except queue.Full:
                    break
            self._subs[run_id].append(q)
            if run_id in self._closed:
                q.put_nowait({"type": "_done"})
        return Subscription(self, run_id, q)

    def _unsubscribe(self, run_id: str, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs[run_id]:
                self._subs[run_id].remove(q)

    def history(self, run_id: str) -> list[dict]:
        with self._lock:
            return list(self._history[run_id])


class Subscription:
    def __init__(self, bus: EventBus, run_id: str, q: queue.Queue):
        self.bus = bus
        self.run_id = run_id
        self.q = q

    def iter_events(self, timeout: float = 30.0) -> Iterable[dict]:
        while True:
            try:
                ev = self.q.get(timeout=timeout)
            except queue.Empty:
                yield {"type": "heartbeat", "ts": time.time()}
                continue
            if ev.get("type") == "_done":
                break
            yield ev

    def close(self) -> None:
        self.bus._unsubscribe(self.run_id, self.q)


BUS = EventBus()
