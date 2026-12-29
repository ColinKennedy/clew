"""Stops planning from re-entering itself while ClewKit waits on host code.

A session holds its lock for a whole call, including the time a plugin or driver runs. An agent
doing that plugin's work (filling a gap, say) can call a planning tool from another thread. The
tool would wait for the session while the session waits for the agent. ``SessionLock`` refuses
that call with ``PlanningBusy`` instead.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from types import TracebackType

from clew.telemetry import annotate, span

__all__ = ["PlanningBusy", "SessionLock", "outside"]

_GRACE = 1.0
"""Seconds another thread waits before a running plugin counts as blocking it. An unrelated call,
such as a click during a quick lookup, normally gets its turn within this time."""


class PlanningBusy(ValueError):
    """A planning call arrived while the session waits for a plugin or driver to finish."""

    def __init__(self, message: str, *, operation: str = "plugin") -> None:
        """Record the message and the issue that tells the caller to finish the plugin first."""
        super().__init__(message)
        self.response: dict[str, object] | None = None
        self.issues: list[dict[str, object]] = [{
            "code": "planning_busy", "operation": operation,
            "next": "finish_plugin", "guidance": message,
        }]


class _Held(threading.local):
    """The session locks the current thread holds, outermost first."""

    def __init__(self) -> None:
        self.locks: list[SessionLock] = []


# Stays here because it needs PlanningBusy and _Held at import.
_held = _Held()  # colint: ignore[STY-004]


class SessionLock:
    """A reentrant lock that knows when its holder is waiting on host code."""

    def __init__(self) -> None:
        """Start unlocked, with the holder not waiting on host code."""
        self._lock = threading.RLock()
        self._outside: str | None = None

    def __enter__(self) -> None:
        """Acquire the lock, refusing if the holder is waiting on host code."""
        if self in _held.locks:
            self._refuse_if_outside()

        while not self._lock.acquire(timeout=_GRACE):
            self._refuse_if_outside()

        _held.locks.append(self)

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Release the lock."""
        _held.locks.pop()
        self._lock.release()

    @contextmanager
    def reading(self) -> Iterator[None]:
        """Hold the lock to look without changing anything.

        The holder's own thread may always look, even from inside a plugin, since the session is
        standing still there.
        """
        if self in _held.locks:
            yield
        else:
            with self:
                yield

    def _refuse_if_outside(self) -> None:
        if (name := self._outside) is not None:
            annotate(clew_refused_during=name)

            raise PlanningBusy(
                f"ClewKit is waiting for its {name.rpartition('.')[2].replace('_', ' ')} step to"
                " finish, so planning tools are unavailable. If you are doing that step, finish it"
                " with your other tools. Do not call a planning tool again until it is done.",
                operation=name.rpartition(".")[2],
            )


@contextmanager
def outside(name: str, **attributes: object) -> Iterator[None]:
    """Run a plugin or driver call in a span, refusing calls back into the sessions held here."""
    locks = list(dict.fromkeys(_held.locks))
    before = [lock._outside for lock in locks]

    for lock in locks:
        lock._outside = name

    try:
        with span(name, **attributes):
            yield
    finally:
        for lock, old in zip(locks, before, strict=True):
            lock._outside = old
