"""Type-only surface of clew.gates in the capability-study checkout."""

from collections.abc import Mapping
from re import Pattern
from typing import TypedDict

from clew.model import Scenario

class Parsed(TypedDict):
    verb: str
    object_words: tuple[str, ...]
    question: bool
    has_value: bool

class Parser:
    def parse(self, text: str) -> Parsed: ...

class GateParams:
    tau_obj: float

class StepInfo:
    key: tuple[str, str]
    verb: str

class FlexPick:
    key: tuple[str, str] | None
    ask: bool
    why: str

    def __init__(self, key: tuple[str, str] | None, ask: bool = False, why: str = "") -> None: ...

class FlexGateMatcher:
    params: GateParams
    parser: Parser
    _flex_parsed: dict[str, Parsed]
    steps: list[StepInfo]
    library: Mapping[str, Scenario]

    def __post_init__(self) -> None: ...
    def _candidates(self, intent: str) -> list[tuple[StepInfo, float]]: ...
    def _id_relation(self, ids: list[str], step: StepInfo) -> str: ...
    def _verb_level(self, parsed: Parsed, step: StepInfo) -> tuple[int, float]: ...
    def _object_fit(self, words: tuple[str, ...], step: StepInfo, question: bool) -> float: ...
    def _cover(self, words: tuple[str, ...], step: StepInfo) -> float: ...
    def _own_verb(self, step: StepInfo, verb: str) -> bool: ...
    def pick(self, intent: str) -> FlexPick: ...

_TOKEN: Pattern[str]
_ID_LIKE: Pattern[str]
