"""Recorded local Gemma 4 (gemma4:e4b) splits from the capability study setup.

Replays benchmarks/splitter/baseline_cache/gemma4_e4b.json; made by record_baseline.py.
"""

import json
from pathlib import Path
from typing import TypedDict

MEASURED_ONLY = True
SKIP_REASON = None
_CACHE = Path(__file__).resolve().parent.parent / "baseline_cache" / "gemma4_e4b.json"


class _Row(TypedDict):
    failed: bool
    intents: list[str]
    ms: float


# Stays here because it needs _Row at import.
_ROWS: dict[str, _Row] = {}  # colint: ignore[STY-004]

# Stays here because it needs _ROWS at import.
if _CACHE.exists():  # colint: ignore[STY-004]
    _ROWS = json.loads(_CACHE.read_text(encoding="utf-8"))["rows"]
else:
    SKIP_REASON = "run record_baseline.py first"


def split(text: str) -> list[str] | None:
    """Replay the recorded Gemma split of the text."""
    row = _ROWS[text]

    return None if row["failed"] else list(row["intents"])
