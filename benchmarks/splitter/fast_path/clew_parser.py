"""The benchmark's rule-based simplifier as a ``clew.gates.IntentParser``.

``simplify`` and ``base_verb`` come from ``simplifiers/rules_simple.py``; "is this typed word real
English?" comes from the spelling fixer's word-frequency check (``None`` when wordfreq is missing).
"""

from __future__ import annotations

from ..e2e.matchers._core import _is_modifier_word, _lemma, _strong_verb, parse_intent
from ..simplifiers import rules_simple
from ..spelling.fixer import get_fixer
from ..spelling.lang_en import ENGLISH


class RulesParser:
    def __init__(self) -> None:
        self.is_real_word = _real_word()

    def simplify(self, text: str) -> object:
        return rules_simple.simplify(text)

    def base_verb(self, word: str) -> object:
        return rules_simple.base_verb(word)

    # ---- the extra English knowledge the flex gates ask for (clew.gates.FlexParser)

    def parse(self, text: str) -> object:
        got = parse_intent(text)

        return dict(
            verb=got.verb,
            object_words=got.object_words,
            question=got.question,
            has_value=got.has_value,
        )

    def lemma(self, word: str) -> str:
        return _lemma(word)

    def is_modifier(self, word: str) -> bool:
        return _is_modifier_word(word)

    def is_strong_verb(self, word: str) -> bool:
        return _strong_verb(word)

    def is_determiner(self, word: str) -> bool:
        return word in ENGLISH.determiners


def _real_word() -> object:
    try:
        return get_fixer().is_real
    except Exception:
        return None
