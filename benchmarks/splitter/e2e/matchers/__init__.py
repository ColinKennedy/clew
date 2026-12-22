"""Matchers: intent text -> step ref or REFUSE. One module per matcher; see `registry()`."""
from __future__ import annotations

import importlib
import pkgutil


def registry() -> dict[str, type]:
    """name -> matcher class, for every public module in this package that defines `Matcher_`."""
    out = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        mod = importlib.import_module(f"{__name__}.{info.name}")
        cls = getattr(mod, "Matcher_", None)
        if cls is not None:
            out[cls.name] = cls
    return out


ORDER = ["current", "verb_gate", "object_gate", "tuned", "ngram", "phrase", "flex"]
