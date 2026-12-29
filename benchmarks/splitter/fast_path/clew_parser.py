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
    """Present the rules splitter's parsing functions as the planner's intent parser."""
    def __init__(self) -> None:
        """Load the real-word check."""
        self.is_real_word = _real_word()

    def simplify(self, text: str) -> object:
        """Simplify the request text."""
        return rules_simple.simplify(text)

    def base_verb(self, word: str) -> object:
        """Return the base form of a verb."""
        return rules_simple.base_verb(word)

    # ---- the extra English knowledge the flex gates ask for (clew.gates.FlexParser)

    def parse(self, text: str) -> object:
        """Parse an intent into its verb, object words and flags."""
        got = parse_intent(text)

        return dict(
            verb=got.verb,
            object_words=got.object_words,
            question=got.question,
            has_value=got.has_value,
        )

    def lemma(self, word: str) -> str:
        """Return the lemma of a word."""
        return _lemma(word)

    def is_modifier(self, word: str) -> bool:
        """Tell whether the word modifies a noun."""
        return _is_modifier_word(word)

    def is_strong_verb(self, word: str) -> bool:
        """Tell whether the word is a strong verb."""
        return _strong_verb(word)

    def is_determiner(self, word: str) -> bool:
        """Tell whether the word is an English determiner."""
        return word in ENGLISH.determiners


def _real_word() -> object:
    try:
        return get_fixer().is_real
    except Exception:
        return None
