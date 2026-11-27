"""A small in-process TTL cache with single-flight (plan 17-06, T-17-22).

Learner notes
-------------
* Public pages can ask for a preview as often as visitors arrive, and each preview is a model fit. Two guards
  keep that cheap: a time-to-live cache (a result is reused for `ttl` seconds) and single-flight (when several
  callers miss at the same moment, one computes and the rest wait for its answer, so N callers cost one fit).
* The cache lives in this process only. With several web workers each holds its own copy, so the worst case is
  one fit per worker per TTL, which is still bounded.
* The cache is bounded (`max_entries`), so a stream of distinct keys cannot grow memory without limit.
* `compute` runs with no cache lock held, so a slow fit never blocks readers of other keys.
"""
from __future__ import annotations

import threading
from time import monotonic
from typing import Any, Callable, Hashable


class TtlSingleFlight:
    def __init__(self, ttl_seconds: float = 300.0, *, max_entries: int = 64,
                 clock: Callable[[], float] = monotonic) -> None:
        self.ttl = float(ttl_seconds)
        self.max_entries = int(max_entries)
        self.clock = clock
        self._data: dict[Hashable, tuple[float, Any]] = {}
        self._flights: dict[Hashable, threading.Lock] = {}
        self._lock = threading.Lock()

    def _fresh(self, key: Hashable):
        hit = self._data.get(key)
        if hit is not None and hit[0] > self.clock():
            return True, hit[1]
        return False, None

    def get_or_compute(self, key: Hashable, compute: Callable[[], Any]) -> Any:
        with self._lock:
            ok, value = self._fresh(key)
            if ok:
                return value
            flight = self._flights.setdefault(key, threading.Lock())
        with flight:  # one caller computes; the others wait here and then find the cached value
            with self._lock:
                ok, value = self._fresh(key)
            if ok:
                return value
            try:
                value = compute()
            except BaseException:
                with self._lock:
                    self._flights.pop(key, None)
                raise
            with self._lock:
                self._data[key] = (self.clock() + self.ttl, value)
                self._flights.pop(key, None)
                self._evict()
            return value

    def _evict(self) -> None:
        now = self.clock()
        for k in [k for k, (exp, _v) in self._data.items() if exp <= now]:
            del self._data[k]
        while len(self._data) > self.max_entries:
            del self._data[min(self._data, key=lambda k: self._data[k][0])]

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
