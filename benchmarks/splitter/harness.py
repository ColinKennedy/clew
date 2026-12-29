"""Scoring harness for intent splitters."""

from __future__ import annotations

import importlib
import pkgutil
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeGuard, cast

from . import splitters as _pkg
from .cases import CASES, Case
from .typos import LEVELS, SCRAMBLE_LEVELS, level_of

_WORD = re.compile(r"[A-Za-z0-9_]+")
_ID_PATTERNS = [
    re.compile(r"[A-Za-z]+_[A-Za-z0-9_]+"),
    re.compile(r"\bsh\d+\b"),
    re.compile(r"\b[A-Z]{3,}\b"),
]
_PHRASES = ["pending review", "in progress"]

SKIPPED: dict[str, str] = {}

SET_NAMES = (
    "dev",
    "holdout",
    "typo-dev",
    "typo-holdout",
    "id-typos",
    "scramble-dev",
    "scramble-holdout",
)


@dataclass
class Result:
    """What a splitter returned for one case."""
    case: Case
    got: object
    error: str | None
    ms: float
    deterministic: bool


def words(text: str) -> list[str]:
    """Return the lowercased words of the text."""
    return [w.lower() for w in _WORD.findall(text)]


def identifiers(text: str) -> list[tuple[str, bool]]:
    """(identifier, case_sensitive) pairs found in text."""
    found: list[tuple[str, bool]] = []

    for pat in _ID_PATTERNS:
        found += [(m, True) for m in pat.findall(text)]

    low = text.lower()
    found += [(p, False) for p in _PHRASES if p in low]

    return found


def load_cases(name: str) -> list[Case]:
    """Case list for a --set name. The generated sets are built at import (see typos.py)."""
    if name == "dev":
        return CASES

    if name == "holdout":
        # NOTE: held-out data is loaded only on request, so development runs never see it.
        from .cases_holdout import HOLDOUT

        return HOLDOUT

    # NOTE: `cases_typos` imports `typos` and the held-out cases, so it is loaded on demand.
    from . import cases_typos

    table = {
        "typo-dev": "TYPO_DEV",
        "typo-holdout": "TYPO_HOLDOUT",
        "id-typos": "ID_TYPOS",
        "scramble-dev": "SCRAMBLE_DEV",
        "scramble-holdout": "SCRAMBLE_HOLDOUT",
    }

    if name not in table:
        raise ValueError(f"unknown set {name!r}; choose from {', '.join(SET_NAMES)}")

    return cast(list[Case], getattr(cases_typos, table[name]))


def level_order(cases: list[Case]) -> list[str]:
    """Levels present in a generated set, in a stable order ([] for the clean sets)."""
    present = {level_of(c.id) for c in cases} - {""}
    known = list(LEVELS) + list(SCRAMBLE_LEVELS) + ["id"]

    return [lv for lv in known if lv in present] + sorted(present - set(known))


def by_level(results: list[Result]) -> dict[str, list[Result]]:
    """Group results by difficulty level."""
    out: dict[str, list[Result]] = {}

    for r in results:
        out.setdefault(level_of(r.case.id), []).append(r)

    return out


def no_answers(results: list[Result]) -> int:
    """How many cases a recorded splitter has no answer for (it raises KeyError on unseen texts)."""
    return sum(1 for r in results if r.error and r.error.startswith("KeyError"))


def discover() -> dict[str, Callable[[str], object]]:
    """Every module in splitters/ that defines a callable `split`.

    A module whose optional dependency is missing sets `SKIP_REASON` to a string; it is left
    out and recorded in SKIPPED. A module that sets `MEASURED_ONLY = True` (the recorded
    baseline) is scored but exempt from the hard rules in test_splitters.
    """
    out: dict[str, Callable[[str], object]] = {}

    for info in pkgutil.iter_modules(_pkg.__path__):
        mod = importlib.import_module(f"{_pkg.__name__}.{info.name}")

        if getattr(mod, "SKIP_REASON", None):
            SKIPPED[info.name] = mod.SKIP_REASON

            continue

        if callable(getattr(mod, "split", None)):
            out[info.name] = mod.split

    return out


def measured_only(name: str) -> bool:
    """Tell whether a splitter module is marked `MEASURED_ONLY`."""
    return bool(getattr(importlib.import_module(f"{_pkg.__name__}.{name}"), "MEASURED_ONLY", False))


def run(split: Callable[[str], object], cases: list[Case]) -> list[Result]:
    """Run a splitter on every case, timing it and recording errors."""
    results = []

    for case in cases:
        error = None
        got = None
        t0 = time.perf_counter()

        try:
            got = split(case.text)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"

        ms = (time.perf_counter() - t0) * 1000

        try:
            again = split(case.text)
        except Exception:
            again = "<raised>"

        results.append(Result(case, got, error, ms, error is None and again == got))

    return results


def valid_shape(got: object) -> TypeGuard[list[str] | None]:
    """Tell whether the value is a list of strings or None."""
    return got is None or (isinstance(got, list) and all(isinstance(s, str) for s in got))


def is_exact(r: Result) -> bool:
    """Tell whether the result matches the expected intents exactly."""
    return r.error is None and valid_shape(r.got) and r.got == r.case.expected


def count_match(r: Result) -> bool:
    """Tell whether the result has the expected number of intents."""
    if r.error or not valid_shape(r.got):
        return False

    if r.case.expected is None or r.got is None:
        return r.got is None and r.case.expected is None

    return len(r.got) == len(r.case.expected)


def words_from_input(r: Result) -> bool:
    """Tell whether every returned word appears in the input."""
    if r.error or not valid_shape(r.got):
        return False

    if r.got is None:
        return True

    allowed = set(words(r.case.text))

    return all(w in allowed for s in r.got for w in words(s))


def ids_kept(r: Result) -> bool | None:
    """None when the case has no identifiers."""
    if r.case.expected is None:
        return None

    ids = identifiers("\n".join(r.case.expected))

    if not ids:
        return None

    if r.error or not valid_shape(r.got) or r.got is None:
        return False

    blob = "\n".join(r.got)
    low = blob.lower()

    return all((i in blob) if cs else (i in low) for i, cs in ids)


def _rate(flags: list[bool | None]) -> float | None:
    present = [f for f in flags if f is not None]

    return sum(present) / len(present) if present else None


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0

    s = sorted(values)

    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


def _summ(rs: list[Result]) -> dict[str, int | float | None]:
    ms = [r.ms for r in rs]

    return {
        "n": len(rs),
        "exact": _rate([is_exact(r) for r in rs]),
        "count": _rate([count_match(r) for r in rs]),
        "words": _rate([words_from_input(r) for r in rs]),
        "ids": _rate([ids_kept(r) for r in rs]),
        "deterministic": _rate([r.deterministic for r in rs]),
        "p50_ms": _pct(ms, 0.5),
        "p99_ms": _pct(ms, 0.99),
        "errors": sum(1 for r in rs if r.error),
    }


def score(results: list[Result]) -> dict[str | int, dict[str, int | float | None]]:
    """Summarize the results overall and per difficulty level, keyed by `total` and level."""
    out: dict[str | int, dict[str, int | float | None]] = {"total": _summ(results)}

    for tier in sorted({r.case.tier for r in results}):
        out[tier] = _summ([r for r in results if r.case.tier == tier])

    return out


def failures(results: list[Result], limit: int | None = None) -> list[dict[str, object]]:
    """Describe the results that are not exact."""
    bad = [r for r in results if not is_exact(r)]

    if limit is not None:  # colint: ignore[API-006] - zero differs from None
        bad = bad[:limit]

    return [
        {
            "id": r.case.id,
            "tier": r.case.tier,
            "input": r.case.text,
            "expected": r.case.expected,
            "got": f"<{r.error}>" if r.error else r.got,
        }
        for r in bad
    ]
