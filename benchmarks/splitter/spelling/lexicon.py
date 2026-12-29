"""Does a word start an action? Library action verbs + a generic English verb lexicon.

There are no word lists.

Sources
  1. library verbs: the first verb of every scenario step ("the user opens shot ..." -> open,
  "looks at" -> look),
     read from the scenario library at run time
  2. library nouns: every other word that the steps use ("shot", "list", "monitor", "frame"). A
  word the
     library uses as a noun is a *weak* verb: it counts only when a determiner, pronoun or
     identifier follows
  3. a general English lexicon, `lemminflect` (bundled data, works offline once installed): is
  the word
     a base-form verb, and is its "-ing" form nearly as common (wordfreq) as the word itself?
     Common and verb-dominant: *strong*. Verb-capable but noun-leaning: *weak*.
Without `lemminflect` only library verbs are known (strong); everything else is not a verb.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from clew.loader import load_library

from .lang_en import ENGLISH, LanguagePack

getAllInflections: Callable[[str, str], dict[str, tuple[str, ...]]] | None
getAllLemmas: Callable[[str], dict[str, tuple[str, ...]]] | None
getLemma: Callable[[str, str], tuple[str, ...]] | None

try:  # optional: `uv run --with lemminflect ...`
    from lemminflect import getAllInflections as getAllInflections
    from lemminflect import getAllLemmas as getAllLemmas
    from lemminflect import getLemma as getLemma
except Exception:
    getAllInflections = None
    getAllLemmas = None
    getLemma = None

HAVE_LEXICON = getLemma is not None
_WORD = re.compile(r"[A-Za-z]+")


class VerbLexicon:
    """Decide whether a word starts an action."""
    def __init__(
        self,
        directory: Path | str | None,
        zipf: Callable[[str], float],
        lang: LanguagePack = ENGLISH,
    ) -> None:
        """Load the library's verbs and nouns."""
        self.lang = lang
        self._zipf = zipf
        self.verbs, self.nouns = library_roles(directory) if directory else (set(), set())
        self.strong = lru_cache(maxsize=None)(self._strong)

    # -- the lexicon

    def _score(self, word: str) -> float | None:
        return verb_gap(word, self._zipf, self.lang)

    def _strong(self, word: str) -> bool:
        if word in self.lang.grammar or word in self.lang.function_all:
            return False

        if word in self.verbs:
            return True

        if word in self.nouns:
            return False

        gap = self._score(word)

        if (
            gap is None and len(word) > 5 and word[:2] in self.lang.verb_prefixes
        ):  # "undock", "reopen"
            gap = self._score(word[2:])

        return gap is not None and gap <= self.lang.verb_gap_strong

    def weak(self, word: str) -> bool:
        """Verb-capable word that the library uses as a noun, or a noun-leaning English verb."""
        if word in self.lang.grammar or word in self.lang.function_all or word in self.verbs:
            return False

        gap = self._score(word)

        return gap is not None and gap <= self.lang.verb_gap_weak

    def is_verb(self, word: str, next_word: str = "", next_is_id: bool = False) -> bool:
        """Tell whether `word` begins an action here.

        `word` is a lowercase base form and `next_word` is the word after it.
        """
        if self.strong(word):
            return True

        if not self.weak(word):
            return False

        lang = self.lang

        if (
            word in self.nouns
        ):  # "project ORBIT", "task ORBIT_sh0040_anim": a noun naming its identifier
            return next_word in lang.determiners or next_word in lang.pronouns

        return next_is_id or next_word in lang.determiners or next_word in lang.pronouns


def _third_person(word: str) -> str:
    """'chooses' -> 'choose' when no lexicon is available."""
    if word.endswith("es") and word[:-2].endswith(("s", "x", "z", "ch", "sh")):
        return word[:-2]

    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]

    return word


def _base(word: str) -> str:
    if getLemma is not None:
        got = getLemma(word, "VERB")

        if got:
            return got[0]

    return _third_person(word)


def _step_words(directory: Path | str) -> tuple[set[str], set[str]]:
    """Collect the leading verbs and all other words of every step."""
    verbs: set[str] = set()
    nouns: set[str] = set()

    for scenario in load_library(directory).values():
        for step in scenario.steps:
            lead = re.split(r"[-_ ]", step.id)[
                0
            ].lower()  # step ids are written verb first: "check-review"

            if lead.isalpha() and len(lead) > 2:
                verbs.add(_base(lead))

            for sentence in (step.action, step.look):
                words = [
                    w.lower()
                    for w in _WORD.findall(re.sub(r"<[^>]*>|\"[^\"]*\"", " ", sentence or ""))
                ]

                if words and words[0] == "the" and len(words) > 2 and words[1] == "user":
                    verbs.add(_base(words[2]))
                    nouns.update(words[3:])
                else:
                    nouns.update(words)

    return verbs, nouns


def library_roles(directory: Path | str) -> tuple[set[str], set[str]]:
    """(action verbs, other words) used by the steps of the scenario library."""
    verbs, nouns = _step_words(directory)

    return verbs, nouns - verbs


def _gerunds(word: str) -> frozenset[str] | None:
    """Find distinct -ing forms only for a recognized English base verb."""
    if (
        getAllLemmas is None
        or getLemma is None
        or getAllInflections is None
        or len(word) < 3
        or not word.isalpha()
    ):
        return None

    if "VERB" not in getAllLemmas(word):
        return None

    got = getLemma(word, "VERB")

    if not got or got[0] != word:
        return None

    return frozenset(getAllInflections(word, "VERB").get("VBG", ())) - {word}


def verb_gap(word: str, zipf: Callable[[str], float], lang: LanguagePack = ENGLISH) -> float | None:
    """Measure the frequency gap between a verb and its most common -ing form."""
    forms = _gerunds(word)

    if forms is None:
        return None

    best = max((zipf(form) for form in forms), default=0.0)

    if best < lang.verb_form_zipf:
        return None

    return zipf(word) - best
