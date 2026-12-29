"""Record local Gemma's split of every dev and holdout case (the study's "baseline" setup).

Run once with the study's interpreter, not clewkit's own:

    ../host/.venv/Scripts/python.exe -m benchmarks.splitter.record_baseline [--resume]

Needs Ollama serving gemma4:e4b. Mirrors host's benchmarks/split_requests.py.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import random
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from importlib.abc import Loader
    from importlib.machinery import ModuleSpec

    from clew.model import Scenario

import difflib

from benchmarks.host_fixture import HOST_ROOT

from clew.loader import load_library
from clew.local_llm import LocalLLM, OpenAICompatBackend

HERE = Path(__file__).resolve().parent
OUT = HERE / "baseline_cache" / "gemma4_e4b.json"
STUDY_SPLITS = Path(os.getenv("BASELINE_SPLITS", HOST_ROOT / ".local/splits.json"))
SCENARIOS = os.getenv("BASELINE_SCENARIOS", str(HOST_ROOT / "scenarios"))
URL, MODEL = "http://127.0.0.1:11434", "gemma4:e4b"
OPTIONS: dict[str, bool | str | float | int] = {
    "think": False,
    "reasoning_effort": "none",
    "temperature": 0.0,
    "seed": 0,
}

SETS = {
    "typo-holdout": "TYPO_HOLDOUT",
    "scramble-holdout": "SCRAMBLE_HOLDOUT",
    "id-typos": "ID_TYPOS",
}


class StudyModel(Protocol):
    """The local model interface the study uses."""
    itemize_prompt: str
    stats: dict[str, int]

    def configure_library(
        self,
        library: Mapping[str, Scenario],
        *,
        include_examples: bool = True,
        unsupported: Sequence[tuple[str, str]] = (),
        grounded: bool = False,
    ) -> None:
        """Give the model the scenario library to ground its splits."""
        ...

    def itemize(self, request: str) -> list[str]:
        """Split a request into intents."""
        ...


class CacheRow(TypedDict):
    """One recorded split and its latency."""
    intents: list[str]
    failed: bool
    ms: float


class Cache(TypedDict):
    """The cache file of recorded splits and how they were made."""
    model: str
    options: dict[str, bool | str | float | int]
    prompt_sha256: str
    prompt: str
    wall_seconds: float
    rows: dict[str, CacheRow]


def _case_spec(name: str) -> tuple[ModuleSpec, Loader]:
    """Describe one case file as a member of the private `_splitcases` package."""
    spec = importlib.util.spec_from_file_location(f"_splitcases.{name}", HERE / f"{name}.py")

    # wanna-split: ignore[WS202]  # the check belongs with the lookup it narrows
    if not (spec is not None and spec.loader is not None):
        raise RuntimeError("Could not load the module from its file.")

    return spec, spec.loader


def load_cases(extra: tuple[str, ...] = ()) -> list[str]:
    """Import the stdlib-only case files by path.

    They load as a private package because they use a relative import.
    """
    pkg = types.ModuleType("_splitcases")
    pkg.__path__ = [str(HERE)]
    sys.modules["_splitcases"] = pkg
    # wanna-split: ignore[WS201]  # the lines are nearly the whole function
    mods = {}

    for name in ("cases", "cases_holdout", "typos", "cases_typos", *extra):
        spec, loader = _case_spec(name)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        loader.exec_module(mod)
        mods[name] = mod

    texts = [c.text for c in mods["cases"].CASES] + [c.text for c in mods["cases_holdout"].HOLDOUT]

    return list(dict.fromkeys(texts))


def near_miss_texts() -> list[str]:
    """Texts of the dev and holdout near-miss cases (texts only; labels are never touched here)."""
    load_cases(("step_gold", "step_gold_holdout"))
    dev = sys.modules["_splitcases.step_gold"].NEAR_MISS
    hold = sys.modules["_splitcases.step_gold_holdout"].NEAR_MISS_HOLDOUT

    return [c.text for c in dev] + [c.text for c in hold]


def sample_texts(set_name: str, n: int, seed: int) -> list[str]:
    """Take a fixed stratified sample of cases.

    It takes equal counts per level, using random.Random(seed) over the sorted case ids.
    """
    load_cases()
    cases = getattr(sys.modules["_splitcases.cases_typos"], SETS[set_name])
    level_of = sys.modules["_splitcases.typos"].level_of
    levels = sorted({level_of(c.id) for c in cases})
    per = n // len(levels)
    rng = random.Random(seed)
    texts = []

    for lv in levels:
        ids = sorted(c.id for c in cases if level_of(c.id) == lv)
        picked = set(rng.sample(ids, min(per, len(ids))))
        texts += [c.text for c in cases if c.id in picked]

    return texts


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--resume", action="store_true", help="only record texts missing from the cache"
    )
    parser.add_argument(
        "--check-prompt", action="store_true", help="only compare the prompt with the study's"
    )
    parser.add_argument(
        "--set",
        choices=[*sorted(SETS), "near-miss"],
        help="record a sample of this generated set, or all near-miss texts (appends to the cache)",
    )
    parser.add_argument("--sample", type=int, help="total cases to sample, split equally per level")
    parser.add_argument("--seed", type=int, default=0)

    args = parser.parse_args()

    if args.set and args.set != "near-miss" and not args.sample:
        parser.error("--set needs --sample N")

    return args


def _report_prompt_match(prompt: str) -> None:
    """Print whether the prompt still equals the study's, with the start of any difference."""
    study = json.loads(STUDY_SPLITS.read_text(encoding="utf-8"))["prompt"]
    print("prompt matches study:", prompt == study)

    if prompt != study:
        for line in list(
            difflib.unified_diff(
                study.splitlines(), prompt.splitlines(), "study", "now", lineterm=""
            )
        )[:40]:
            print(line)


def main() -> None:
    """Record the model's split of every case into the cache file."""
    args = _parse_args()

    library = load_library(SCENARIOS)

    def model() -> StudyModel:
        # The study checkout extends LocalLLM with its library-specific prompt.
        llm = cast(
            StudyModel,
            LocalLLM(OpenAICompatBackend(URL, MODEL, timeout=300.0, extra=dict(OPTIONS))),
        )
        llm.configure_library(library, include_examples=True, unsupported=[], grounded=True)

        return llm

    prompt = model().itemize_prompt
    _report_prompt_match(prompt)

    if args.check_prompt:
        return

    data: Cache = {
        "model": MODEL,
        "options": OPTIONS,
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "prompt": prompt,
        "wall_seconds": 0.0,
        "rows": {},
    }

    if (args.resume or args.set) and OUT.exists():
        data = cast(Cache, json.loads(OUT.read_text(encoding="utf-8")))

    if args.set:
        if data["prompt_sha256"] != hashlib.sha256(prompt.encode()).hexdigest():
            sys.exit("prompt differs from the stored recording; not appending")

        wanted = (
            near_miss_texts()
            if args.set == "near-miss"
            else sample_texts(args.set, args.sample, args.seed)
        )
    else:
        wanted = load_cases()

    texts = [t for t in dict.fromkeys(wanted) if t not in data["rows"]]
    print(f"{len(texts)} requests to record")

    def one(text: str) -> tuple[str, CacheRow]:
        llm = model()
        t0 = time.perf_counter()
        intents = llm.itemize(text)

        return text, {
            "intents": intents,
            "failed": bool(llm.stats["itemize_failed"]),
            "ms": (time.perf_counter() - t0) * 1000,
        }

    started = time.perf_counter()

    with ThreadPoolExecutor(max_workers=4) as pool:
        for text, row in pool.map(one, texts):
            data["rows"][text] = row

    data["wall_seconds"] += time.perf_counter() - started
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    failed = sum(r["failed"] for r in data["rows"].values())
    print(f"{len(data['rows'])} rows, {failed} failed, wall {data['wall_seconds']:.1f}s -> {OUT}")


if __name__ == "__main__":
    main()
