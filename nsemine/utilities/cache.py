"""Small process-local TTL/LRU cache for nsemine's synchronous public APIs.

The public batch-quote function may run async work internally. It is cached at
its synchronous API boundary; async helpers are deliberately not decorated.
"""

from __future__ import annotations

import copy
import functools
import inspect
import math
import threading
import time
from collections import OrderedDict
from datetime import date, datetime, time as datetime_time, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN = datetime_time(9, 15)
MARKET_CLOSE = datetime_time(16, 0)
DEFAULT_MARKET_TTL_SECONDS = 30
DEFAULT_MAX_CACHE_ENTRIES = 100

_MARKET_TTL_SECONDS = DEFAULT_MARKET_TTL_SECONDS
_MAX_CACHE_ENTRIES = DEFAULT_MAX_CACHE_ENTRIES
_UNSUPPORTED = object()
_COPY_FAILED = object()

_CACHE: OrderedDict[tuple, tuple[float, Any]] = OrderedDict()
_IN_FLIGHT: set[tuple] = set()
_CONDITION = threading.Condition()
_HITS = 0
_MISSES = 0


def _as_ist(value: datetime | None = None) -> datetime:
    value = value or datetime.now(IST)
    return value.replace(tzinfo=IST) if value.tzinfo is None else value.astimezone(IST)


def get_cache_timeout_seconds(now: datetime | None = None) -> float:
    """Return the TTL for the current NSE market period (IST; holidays ignored)."""
    current = _as_ist(now)
    clock = current.time().replace(tzinfo=None)

    if current.weekday() < 5 and MARKET_OPEN <= clock <= MARKET_CLOSE:
        return float(_MARKET_TTL_SECONDS)

    if current.weekday() < 5 and clock < MARKET_OPEN:
        next_open = current.replace(hour=9, minute=15, second=0, microsecond=0)
    else:
        days_ahead = 3 if current.weekday() == 4 else 2 if current.weekday() == 5 else 1
        next_day = current.date() + timedelta(days=days_ahead)
        next_open = datetime.combine(next_day, MARKET_OPEN, tzinfo=IST)

    return max(0.0, (next_open - current).total_seconds())


def _freeze(value: Any) -> Any:
    """Convert supported arguments into hashable, order-stable cache keys."""
    if value is None or isinstance(value, (str, bytes, int, bool)):
        return (type(value).__qualname__, value)
    if isinstance(value, float):
        return ("float", repr(value))
    if isinstance(value, (datetime, date)):
        return (type(value).__qualname__, value.isoformat())

    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_freeze(item) for item in value]
        if any(item is _UNSUPPORTED for item in items):
            return _UNSUPPORTED
        if isinstance(value, (set, frozenset)):
            items.sort(key=repr)
        return (type(value).__qualname__, tuple(items))

    if isinstance(value, dict):
        items = [(_freeze(key), _freeze(item)) for key, item in value.items()]
        if any(key is _UNSUPPORTED or item is _UNSUPPORTED for key, item in items):
            return _UNSUPPORTED
        return ("dict", tuple(sorted(items, key=repr)))

    try:
        hash(value)
    except (TypeError, ValueError):
        return _UNSUPPORTED
    return (type(value).__qualname__, value)


def _clone(value: Any) -> Any:
    try:
        return copy.deepcopy(value)
    except Exception:
        return _COPY_FAILED


def _remove_expired(now: float) -> None:
    for key, (expires_at, _) in list(_CACHE.items()):
        if expires_at <= now:
            _CACHE.pop(key, None)


def _validate_timeout(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("market_timeout must be a finite number greater than 0")
    return float(value)


def configure_cache(*, market_timeout: float | None = None, max_entries: int | None = None) -> None:
    """Configure the process-wide market TTL and total number of cached entries."""
    global _MARKET_TTL_SECONDS, _MAX_CACHE_ENTRIES

    if market_timeout is not None:
        market_timeout = _validate_timeout(market_timeout)
    if max_entries is not None and (
        isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries < 1
    ):
        raise ValueError("max_entries must be an integer greater than or equal to 1")

    with _CONDITION:
        if market_timeout is not None and market_timeout != _MARKET_TTL_SECONDS:
            _MARKET_TTL_SECONDS = market_timeout
            _CACHE.clear()
        if max_entries is not None:
            _MAX_CACHE_ENTRIES = max_entries
            while len(_CACHE) > _MAX_CACHE_ENTRIES:
                _CACHE.popitem(last=False)


def cache(function: Callable) -> Callable:
    """Cache successful results of a synchronous function using the global policy."""
    if inspect.iscoroutinefunction(function):
        raise TypeError("@cache supports synchronous public functions; cache async work at its sync API boundary")

    signature = inspect.signature(function)

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        global _HITS, _MISSES

        try:
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            frozen_args = _freeze(tuple(bound.arguments.items()))
        except (TypeError, ValueError):
            return function(*args, **kwargs)

        if frozen_args is _UNSUPPORTED:
            return function(*args, **kwargs)

        key = (function, frozen_args)
        with _CONDITION:
            while True:
                _remove_expired(time.monotonic())
                cached = _CACHE.get(key)
                if cached is not None:
                    result = _clone(cached[1])
                    if result is not _COPY_FAILED:
                        _CACHE.move_to_end(key)
                        _HITS += 1
                        return result
                    _CACHE.pop(key, None)

                if key not in _IN_FLIGHT:
                    _IN_FLIGHT.add(key)
                    _MISSES += 1
                    break
                _CONDITION.wait()

        expires_at = time.monotonic() + get_cache_timeout_seconds()
        try:
            result = function(*args, **kwargs)
            if result is not None:
                cached_result = _clone(result)
                if cached_result is not _COPY_FAILED and expires_at > time.monotonic():
                    with _CONDITION:
                        _CACHE[key] = (expires_at, cached_result)
                        _CACHE.move_to_end(key)
                        while len(_CACHE) > _MAX_CACHE_ENTRIES:
                            _CACHE.popitem(last=False)
            return result
        finally:
            with _CONDITION:
                _IN_FLIGHT.discard(key)
                _CONDITION.notify_all()

    return wrapper


def clear_cache(function: Callable | None = None) -> None:
    """Clear all entries, or only entries belonging to one decorated function."""
    with _CONDITION:
        if function is None:
            _CACHE.clear()
        else:
            namespace = getattr(function, "__wrapped__", function)
            for key in list(_CACHE):
                if key[0] is namespace:
                    _CACHE.pop(key, None)


def cache_info() -> dict[str, int]:
    """Return process-wide cache hit, miss, size, and capacity statistics."""
    with _CONDITION:
        _remove_expired(time.monotonic())
        return {
            "hits": _HITS,
            "misses": _MISSES,
            "size": len(_CACHE),
            "max_size": _MAX_CACHE_ENTRIES,
        }
