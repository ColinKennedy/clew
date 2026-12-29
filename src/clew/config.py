"""Ranking configuration: factor weights, thresholds and search settings.

All knobs of the C4 planner live in one dataclass so C7 can sweep them. Load from YAML or TOML::

    # ranking.yaml
    fusion: score          # or "rrf"
    beam_width: 4
    weights:
      keyword: 1.0
      meaning: 1.0
      ui: 0.5

Unknown keys are an error, so typos don't silently fall back to defaults.
"""

from __future__ import annotations

import enum
import json
import math
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, cast

import yaml

from clew.telemetry import span

__all__ = [
    "DEFAULT_CATEGORIES",
    "EXPERIMENTAL_CATEGORIES",
    "FactorWeights",
    "FactorWeightsData",
    "Fusion",
    "Matching",
    "RankingConfig",
    "RankingConfigData",
    "weight_grid",
]

Matching = Literal["classic", "batched", "ai"]

DEFAULT_CATEGORIES = ("keyword", "meaning", "ui", "followed")
EXPERIMENTAL_CATEGORIES = (
    "ui_disruption", "selection_continuity", "prerequisite_readiness", "chunk_continuity",
)


class Fusion(enum.StrEnum):
    """How per-factor scores are combined into one candidate score.

    ``score``: weighted mean of normalized factor scores (each in 0..1). The default: scores
    stay absolute, so a path's score (sum over its segments) compares fairly across beam
    states that saw different candidate sets.

    ``rrf``: weighted reciprocal rank fusion, ``sum(w / (rrf_k + rank)) / sum(w / (rrf_k + 1))``,
    ranks taken among the candidates of one expansion. Robust to badly scaled factors, but
    relative: a candidate's score depends on its competitors.
    """

    SCORE = "score"
    RRF = "rrf"


@dataclass(frozen=True)
class FactorWeights:
    """Weight of each ranking factor. A weight of 0 switches the factor off.

    The defaults of the four fused factors (``keyword``, ``meaning``, ``ui``, ``followed``) add
    up to 1. Hosts may set any non-negative values: fusion divides by the total, so only the
    ratios matter. ``judge`` is a separate absolute bonus and is not part of that sum.
    """

    keyword: float = 1 / 3
    """BM25 between the intent step and the candidate's text."""
    meaning: float = 1 / 3
    """Cosine similarity of embeddings. Ignored when no embedding model is available."""
    ui: float = 1 / 6  # noqa: DC06 - set by name by the host (with_weights(ui=...))
    """UI continuity: fewer widget changes from the current screen is better."""
    followed: float = 1 / 6
    """Followed-before / same-chunk bonus: the step follows the previous one in a scenario."""
    judge: float = 0.3
    """Bonus from the AI judge, only used when the top candidates are within ``judge_margin``."""
    ui_disruption: float = 1 / 6  # noqa: DC06 - accessed by category name
    selection_continuity: float = 1 / 6  # noqa: DC06 - accessed by category name
    prerequisite_readiness: float = 1 / 6  # noqa: DC06 - accessed by category name
    chunk_continuity: float = 1 / 6  # noqa: DC06 - accessed by category name
    ui_preference: float = 0.25
    """Weight of the request-level surface preference, active only when supplied."""

    def __post_init__(self) -> None:
        """Reject negative weights."""
        for key, value in vars(self).items():
            _nonnegative(key, value)


class _RankingOptions(TypedDict, total=False):
    categories: tuple[str, ...]
    async_facts: tuple[str, ...]
    ui_show_cost: float
    ui_hide_cost: float
    ui_collapse_cost: float
    ui_expand_cost: float
    weights: FactorWeights
    fusion: Fusion
    rrf_k: float
    min_keyword: float
    min_coverage: float
    min_meaning: float
    meaning_floor: float
    use_meaning: bool
    retrieve_top_k: int
    max_span: int
    beam_width: int
    span_bonus: float
    extra_step_penalty: float
    fill_penalty: float
    requirement_gap_penalty: float
    repeat_penalty: float
    gap_score: float
    max_fill_depth: int
    ui_scale: float
    judge_margin: float
    judge_top_k: int
    max_judge_calls: int
    pin_content_facts: tuple[str, ...]
    model_cache_dir: str | None
    model_path: str | None
    near_run: float
    near_run_lead: float
    near_ask: float
    near_ask_lead: float
    example_model: str | None
    example_model_run: float
    example_model_run_lead: float
    example_model_ask: float
    example_model_ask_lead: float
    refused_requests: tuple[str, ...]


class FactorWeightsData(TypedDict):
    """``FactorWeights`` in its JSON form."""
    ui_preference: NotRequired[float]  # noqa: DC06 - accessed by category name
    ui_disruption: NotRequired[float]  # noqa: DC06 - accessed by category name
    selection_continuity: NotRequired[float]  # noqa: DC06 - accessed by category name
    prerequisite_readiness: NotRequired[float]  # noqa: DC06 - accessed by category name
    chunk_continuity: NotRequired[float]  # noqa: DC06 - accessed by category name
    keyword: float
    meaning: float
    ui: float  # noqa: DC06 - key of a JSON record, read by name from stored data
    followed: float
    judge: float


class RankingConfigData(TypedDict):
    """``RankingConfig`` in its JSON form."""
    categories: list[str]
    async_facts: list[str]
    ui_show_cost: float
    ui_hide_cost: float
    ui_collapse_cost: float
    ui_expand_cost: float
    weights: FactorWeightsData
    fusion: str
    rrf_k: float
    min_keyword: float
    min_coverage: float
    min_meaning: float
    meaning_floor: float
    use_meaning: bool
    retrieve_top_k: int
    max_span: int
    beam_width: int
    span_bonus: float
    extra_step_penalty: float
    fill_penalty: float
    requirement_gap_penalty: float
    repeat_penalty: float
    gap_score: float
    max_fill_depth: int
    ui_scale: float
    judge_margin: float
    judge_top_k: int
    max_judge_calls: int
    pin_content_facts: list[str]
    model_cache_dir: str | None
    model_path: str | None
    near_run: float
    near_run_lead: float
    near_ask: float
    near_ask_lead: float
    example_model: str | None
    example_model_run: float
    example_model_run_lead: float
    example_model_ask: float
    example_model_ask_lead: float
    refused_requests: list[str]


def _nonnegative(key: str, value: object) -> None:
    if (
        not isinstance(value, int | float)
        or isinstance(value, bool)
        or value < 0
        or not math.isfinite(value)
    ):
        raise ValueError(f"{key} must be a finite non-negative number")


# Stays here because it needs _nonnegative at import.
@dataclass(frozen=True)  # colint: ignore[STY-004]
class RankingConfig:
    """Every knob of retrieval, ranking and path search. Defaults are starting points for C7."""

    weights: FactorWeights = field(default_factory=FactorWeights)
    fusion: Fusion = Fusion.SCORE
    rrf_k: float = 60.0

    # Weak-match rejection on RAW scores, before fusion. An (intent, text) pair is usable if
    # (BM25 >= min_keyword AND keyword coverage >= min_coverage) OR cosine >= min_meaning.
    min_keyword: float = 0.8
    min_coverage: float = 0.5
    """Share of the intent's words (words with digits, likely data values, don't count) that
    appear in the text."""
    min_meaning: float = 0.72
    meaning_floor: float = 0.6
    """Cosine mapped to 0 when normalizing the meaning factor (1.0 maps to 1)."""
    use_meaning: bool = True

    # Retrieval and path search.
    retrieve_top_k: int = 8
    """Per intent and per level (scenario, chunk, step): keep this many usable texts."""
    max_span: int = 4
    """Most intent steps one scenario or chunk match may cover."""
    beam_width: int = 4
    """Partial plans kept per position. 1 is greedy."""

    # Score adjustments (added to a segment's fused score, which is roughly 0..1).
    span_bonus: float = 0.1
    """Per extra intent step covered by one multi-step match (prefers the longest good match)."""
    extra_step_penalty: float = 0.04
    """Per step a scenario or chunk match adds beyond the intent steps it covers."""
    fill_penalty: float = 0.15
    """Per curated step inserted to supply a missing requirement."""
    requirement_gap_penalty: float = 0.3
    """Per step whose missing requirement no curated step can supply (handed to the gap-filler)."""
    repeat_penalty: float = 0.3
    """Per step that is already in the partial plan (running the same step twice is rare)."""
    gap_score: float = 0.15
    """Fused score of covering one intent step with a gap (free AI)."""
    max_fill_depth: int = 2
    """How many curated steps may be chained to supply one missing requirement."""

    ui_scale: float = 2.0
    """UI factor = 1 / (1 + changes / ui_scale)."""

    # AI judge (tiebreaker).
    judge_margin: float = 0.03
    """Call the judge only when the runner-up's fused score is within this of the best."""
    judge_top_k: int = 3
    max_judge_calls: int = 3

    # Pins.
    pin_content_facts: tuple[str, ...] = ("selected",)
    """Fact names whose change counts as a content change of the widget that sets them
    (learned from the library: the action target widget of steps resulting in such facts)."""

    # Meaning model (runtime query embedding).
    model_cache_dir: str | None = None
    """Where fastembed looks for / stores the model. For offline VMs, point at a copied cache."""
    model_path: str | None = None
    """A local model directory to load directly (fastembed ``specific_model_path``)."""

    # Korean requests that no example line explains fully. See docs/languages.md.
    refused_requests: tuple[str, ...] = ()
    """Requests the app cannot do, such as "delete the shot". Listing them turns on matching by
    similar wording. Without any, an example line must explain every word."""
    near_run: float = 0.6
    """Run the most similar example without asking when its similarity is at least this."""
    near_run_lead: float = 0.4
    """It must also beat the most similar refused request by this much."""
    near_ask: float = 0.35
    """Ask the user to approve the most similar example when its similarity is at least this."""
    near_ask_lead: float = 0.04
    """It must also beat the most similar refused request by this much."""
    example_model: str | None = None
    """An embedding model that reads English and Korean, to compare meaning as well as letters.
    Its files must be on this computer. If they are not, letters decide alone."""
    example_model_run: float = 0.75
    """Like ``near_run``, for the model's similarity."""
    example_model_run_lead: float = 0.12
    example_model_ask: float = 0.75
    example_model_ask_lead: float = 0.02

    categories: tuple[str, ...] = DEFAULT_CATEGORIES
    """Complete set of fused signals. A judge remains a separate host-supplied tiebreaker."""
    async_facts: tuple[str, ...] = ("finished",)
    ui_show_cost: float = 1.0
    ui_hide_cost: float = 3.0
    ui_collapse_cost: float = 2.0
    ui_expand_cost: float = 0.5

    def __post_init__(self) -> None:
        """Validate the categories and store them as a tuple."""
        names = self.categories

        if not isinstance(names, (list, tuple)) or not names or not all(
            isinstance(name, str) for name in names
        ):
            raise ValueError("categories must be a nonempty list of strings")

        allowed = DEFAULT_CATEGORIES + EXPERIMENTAL_CATEGORIES

        if unknown := set(names).difference(allowed):
            raise ValueError(f"unknown ranking categories {sorted(unknown)}. Choose from {allowed}")

        if len(set(names)) != len(names):
            raise ValueError("categories must be distinct")

        object.__setattr__(self, "categories", tuple(names))

        if not isinstance(self.async_facts, (list, tuple)) or not all(
            isinstance(name, str) and name for name in self.async_facts
        ):
            raise ValueError("async_facts must contain fact names")

        object.__setattr__(self, "async_facts", tuple(self.async_facts))

        if not isinstance(self.refused_requests, (list, tuple)) or not all(
            isinstance(text, str) and text.strip() for text in self.refused_requests
        ):
            raise ValueError("refused_requests must be a list of requests")

        object.__setattr__(self, "refused_requests", tuple(self.refused_requests))

        if self.example_model and not self.refused_requests:
            raise ValueError("example_model needs refused_requests, which lists what to refuse")

        for kind, cost in self.ui_costs.items():
            _nonnegative(f"ui_{kind}_cost", cost)

        object.__setattr__(self, "fusion", Fusion(self.fusion))
        object.__setattr__(self, "pin_content_facts", tuple(self.pin_content_facts))

        if self.beam_width < 1:
            raise ValueError("beam_width must be at least 1")

        if self.max_span < 1:
            raise ValueError("max_span must be at least 1")

        if self.retrieve_top_k < 1:
            raise ValueError("retrieve_top_k must be at least 1")

    @property
    def ui_costs(self) -> dict[str, float]:
        """The cost of each kind of widget change, keyed by its name."""
        return {
            "show": self.ui_show_cost,
            "hide": self.ui_hide_cost,
            "collapse": self.ui_collapse_cost,
            "expand": self.ui_expand_cost,
        }

    # ------------------------------------------------------------------ (de)serialization

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> RankingConfig:
        """Build a config from a mapping, such as parsed JSON. Unknown keys are errors."""
        known = {f.name for f in fields(cls)}

        if unknown := set(data) - known:
            raise ValueError(f"unknown ranking config key(s): {sorted(unknown)}")

        values = dict(data)

        if "weights" in values:
            values["weights"] = _factor_weights(values["weights"])

        if "fusion" in values:
            values["fusion"] = Fusion(str(values["fusion"]))

        if "pin_content_facts" in values:
            values["pin_content_facts"] = tuple(
                cast(list[str] | tuple[str, ...], values["pin_content_facts"])
            )

        return cls(**cast(_RankingOptions, values))

    @classmethod
    def load(cls, path: Path | str) -> RankingConfig:
        """Read a ``.toml``, ``.json`` or YAML (any other suffix) config file."""
        path = Path(path)

        with span("clew.config.load", clew_path=path.as_posix()):
            text = path.read_text(encoding="utf-8")

            if path.suffix == ".toml":
                data: object = tomllib.loads(text)
            elif path.suffix == ".json":
                data = json.loads(text)
            else:
                data = yaml.safe_load(text) or {}

        if not isinstance(data, Mapping):
            raise ValueError(f"{path}: ranking config must be a mapping")

        return cls.from_mapping(data)

    def to_dict(self) -> RankingConfigData:
        """JSON-serializable form; ``from_mapping(to_dict())`` round-trips."""
        data = asdict(self)
        data["fusion"] = self.fusion.value
        data["pin_content_facts"] = list(self.pin_content_facts)
        data["categories"] = list(self.categories)
        data["async_facts"] = list(self.async_facts)
        data["refused_requests"] = list(self.refused_requests)

        return cast(RankingConfigData, data)

    def report_weights(self) -> FactorWeightsData:
        """Keep dormant experiments out of the report and mark excluded defaults as zero."""
        return cast(FactorWeightsData, {
            key: value if key in self.categories or key == "judge" else 0.0
            for key, value in vars(self.weights).items()
            if key in DEFAULT_CATEGORIES or key in self.categories or key == "judge"
        })

    @staticmethod
    def numeric_settings() -> dict[str, type[int] | type[float]]:
        """Every tunable number and its type. ``weights.keyword`` names one weight."""
        base = RankingConfig()
        found: dict[str, type[int] | type[float]] = {
            f"weights.{name}": float for name in vars(base.weights)
        }

        for item in fields(base):
            kind = type(getattr(base, item.name))

            if kind in (int, float):
                found[item.name] = kind

        return found

    def _overridden(
        self, changes: Mapping[str, object]
    ) -> tuple[dict[str, object], dict[str, object]]:
        """Check each change and apply it to copies of the settings and the weights."""
        data: dict[str, object] = dict(self.to_dict())
        weights: dict[str, object] = dict(self.to_dict()["weights"])
        numeric = self.numeric_settings()

        for name, value in changes.items():
            if name in numeric:
                allowed = (int,) if numeric[name] is int else (int, float)

                if type(value) not in allowed:
                    raise ValueError(f"{name} must be {allowed[-1].__name__}, got {value!r}")

                _nonnegative(name, value)

            if name.startswith("weights."):
                weights[name.removeprefix("weights.")] = value
            else:
                data[name] = value

        return data, weights

    def with_settings(self, changes: Mapping[str, object]) -> RankingConfig:
        """Override settings by name, checking names, number types and signs."""
        data, weights = self._overridden(changes)

        return self.from_mapping({**data, "weights": weights})

    def with_weights(self, **weights: float) -> RankingConfig:  # noqa: DC04 - called by the host
        """Return a copy with the given factor weights replaced."""
        return replace(self, weights=replace(self.weights, **weights))


def _factor_weights(weights: object) -> FactorWeights:
    """Build factor weights from a config mapping, rejecting unknown names."""
    if not isinstance(weights, Mapping):
        raise ValueError("'weights' must be a mapping")

    weight_names = {f.name for f in fields(FactorWeights)}

    if unknown := set(weights) - weight_names:
        raise ValueError(f"unknown weight(s): {sorted(unknown)}")

    return FactorWeights(**weights)


def _compositions(total: int, parts: int) -> Iterator[tuple[int, ...]]:
    """Every way to split ``total`` units over ``parts`` slots (zeros allowed)."""
    if parts == 1:
        yield (total,)

        return

    for first in range(total + 1):
        for rest in _compositions(total - first, parts - 1):
            yield (first, *rest)


def weight_grid(
    base: RankingConfig | None = None,
    factors: Sequence[str] | None = None,
    step: float = 0.25,
) -> list[RankingConfig]:
    """Configs covering the weight simplex of ``factors`` in increments of ``step``.

    The chosen factors share the same total weight as in ``base`` (so ``judge``, an absolute
    bonus, and the other settings stay comparable); each gets ``total * k * step`` for
    ``k = 0, 1, ...`` with the shares summing to 1. Factors not chosen keep their base weight.
    ``step`` must divide 1 (0.5, 0.25, 0.2, 0.1 ...). With 4 factors, step 0.25 gives 35
    configs and step 0.1 gives 286.  A lone factor yields one config.
    """
    base = base or RankingConfig()
    chosen = tuple(factors) if factors is not None else base.categories
    known = {*base.categories, "judge"}

    if unknown := set(chosen) - known:
        raise ValueError(f"unknown weight factor(s): {sorted(unknown)}")

    if not chosen or len(set(chosen)) != len(chosen):
        raise ValueError("choose at least one distinct factor")

    if not 0 < step <= 1:
        raise ValueError("grid step must be in (0, 1]")

    units = round(1 / step)

    if abs(units * step - 1) > 1e-9:
        raise ValueError(f"grid step {step} does not divide 1")

    total = sum(getattr(base.weights, name) for name in chosen) or 1.0

    return [
        base.with_weights(
            **{name: round(total * k / units, 6) for name, k in zip(chosen, ks, strict=True)}
        )
        for ks in _compositions(units, len(chosen))
    ]
