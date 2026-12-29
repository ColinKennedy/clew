"""Generic spelling fixer: library vocabulary + a frequency dictionary + known names.

There are no domain lists.

Word sources
  1. library vocabulary: every word of the scenario library (actions, looks, tips, ids, names,
  facts)
  2. a general English frequency dictionary (`wordfreq`): "is this already a real word?"
  3. identifiers: by shape (digit, underscore, 2+ capitals, quoted) plus names loaded from the
     app's fake data (host.data) at run time
  4. a closed grammar list in the language pack (lang_en.ENGLISH)

Deterministic: no randomness, ties are never broken by chance (a tie is flagged `ambiguous`).
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from benchmarks.host_fixture import HOST_ROOT, host_module

from clew.loader import load_library

from .lang_en import ENGLISH, LanguagePack
from .lexicon import verb_gap

_REPOS = Path(__file__).resolve().parents[4]  # .../repositories
DEFAULT_SCENARIOS = Path(os.environ.get("CLEW_SCENARIOS", HOST_ROOT / "scenarios"))
DEFAULT_APP_SRC = Path(os.environ.get("CLEW_HOST_SRC", HOST_ROOT / "src"))

_TOKEN = re.compile(r"w/(?=\s|$)|[A-Za-z0-9_]+(?:'[A-Za-z]+)*")
_ALPHA = re.compile(r"[A-Za-z]+")
_REPEAT = re.compile(r"([,;])\1+|\.{2,}|[!?]{2,}")
_QUOTES = "\"'`\u201c\u201d\u2018\u2019"


@dataclass(frozen=True)
class Fixed:
    """The corrected text with its changes and flags.

    `changes` (start, end, original, replacement) and `flags` (start, end, original, kind,
    candidates) use offsets into the input. Kinds: `suspect_id`, `ambiguous`.
    """

    text: str
    changes: tuple[tuple[int, int, str, str], ...] = ()
    flags: tuple[tuple[int, int, str, str, tuple[str, ...]], ...] = ()


class _Index:
    """Deletion index (SymSpell style): finds every word within `depth` edits quickly."""

    def __init__(self, words: Iterable[str], depth: int) -> None:
        self.depth = depth
        self.words = frozenset(words)
        self._map: dict[str, list[str]] = {}

        # wanna-split: ignore[WS208] # the helper is already just this indexing loop
        for w in sorted(self.words):
            for d in _deletes(w, depth):
                self._map.setdefault(d, []).append(w)

    def near(self, word: str, max_edits: int) -> list[str]:
        seen: set[str] = set()

        for d in _deletes(word, min(max_edits, self.depth)):
            seen.update(self._map.get(d, ()))

        return sorted(w for w in seen if w != word and osa(word, w) <= max_edits)


class Fixer:
    """Correct typos using the library, a frequency dictionary and known names."""
    def __init__(
        self,
        lang: LanguagePack = ENGLISH,
        scenarios: Path | str | None = DEFAULT_SCENARIOS,
        app_src: Path | str | None = DEFAULT_APP_SRC,
        extra_words: Iterable[str] = (),
        extra_ids: Iterable[str] = (),
    ) -> None:
        """Load the known words and identifiers and build the lookup indexes."""
        # NOTE: `wordfreq` is not a project dependency; only this code path needs it.
        from wordfreq import top_n_list, zipf_frequency

        self.lang = lang
        self._zipf = lru_cache(maxsize=None)(lambda w: zipf_frequency(w, lang.code))
        self._near = _neighbors(lang.keyboard_rows)
        lib_words, lib_ids = library_vocabulary(scenarios) if scenarios else (set(), {})
        app_words, app_ids = app_names(app_src) if app_src else (set(), {})
        self.library = {w for w in lib_words | app_words | set(extra_words) if w.isalpha()}
        self.id_forms = {
            **lib_ids,
            **app_ids,
            **{i.lower(): i for i in extra_ids},
        }  # lowercase -> as defined
        self.ids = set(self.id_forms)
        self.grammar = {w for w in lang.grammar}
        common = {
            w
            for w in top_n_list(lang.code, 80000)
            if w.isalpha() and w.isascii() and len(w) >= 3 and self._zipf(w) >= lang.candidate_zipf
        }
        self.known_words = self.library | {w for w in self.grammar if w.isalpha()}
        self._pool_a = _Index({w for w in self.known_words if len(w) >= 2} - self.ids, 2)
        self._pool_b = _Index(common - self.known_words, 2)
        self._id_index = _Index({i for i in self.ids if len(i) >= 3}, 1)

    # -- word classes

    def is_real(self, low: str) -> bool:
        """Tell whether the word is already a real word."""
        return (
            low in self.known_words
            or self._zipf(low) >= self.lang.real_word_zipf
            or self._is_verb(low)
        )

    def _is_known(self, low: str) -> bool:
        return low in self.known_words or (
            (self._zipf(low) >= self.lang.real_word_zipf or self._is_verb(low)) and low.isalpha()
        )

    def _is_verb(self, low: str) -> bool:
        """A rare but valid English verb ("rename", "toggle") is not a typo.

        This needs lemminflect; without it the answer is False.
        """
        return len(low) >= 5 and verb_gap(low, self._zipf, self.lang) is not None

    # -- costs

    def _extra(self, word: str, i: int) -> float:
        """Cost of word[i] being an extra letter.

        It is cheap when it repeats or sits on a key next to a neighbor letter.
        """
        ch = word[i]
        around = word[max(i - 1, 0) : i] + word[i + 1 : i + 2]

        if ch in around:
            return self.lang.cost_double

        if any(ch in self._near.get(o, ()) for o in around):
            return self.lang.cost_neighbor

        return 1.0

    def _cost(self, a: str, b: str) -> float:
        la, lb = len(a), len(b)
        d = [[0.0] * (lb + 1) for _ in range(la + 1)]

        for i in range(la + 1):
            d[i][0] = float(i)

        for j in range(lb + 1):
            d[0][j] = float(j)

        near = self._near

        for i in range(1, la + 1):
            for j in range(1, lb + 1):
                if a[i - 1] == b[j - 1]:
                    sub = 0.0
                elif b[j - 1] in near.get(a[i - 1], ()):
                    sub = self.lang.cost_neighbor
                else:
                    sub = 1.0

                dele = self._extra(a, i - 1)
                ins = self._extra(b, j - 1)
                v = min(d[i - 1][j] + dele, d[i][j - 1] + ins, d[i - 1][j - 1] + sub)

                if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                    v = min(v, d[i - 2][j - 2] + self.lang.cost_swap)

                d[i][j] = v

        return d[la][lb]

    def _score_near(self, low: str) -> dict[str, tuple[float, float]]:
        """Give each pool word near `low` its (score, raw cost)."""
        k = self.lang.max_edits(len(low))
        # wanna-split: ignore[WS201] # the helper already holds the whole scoring pass
        ranked: dict[str, tuple[float, float]] = {}

        for pool in (self._pool_b, self._pool_a):
            for c in pool.near(low, k):
                if len(c) >= 3 and c not in ranked:
                    raw = self._cost(low, c)
                    ranked[c] = (raw - self.lang.freq_weight * self._strength(c), raw)

        return ranked


    def _rank(self, low: str) -> list[tuple[float, float, str]]:
        """(score, raw cost, word) from the library/grammar pool and common English, best first.

        score = keyboard-aware edit cost minus a frequency prior (lower is better).
        """
        ranked = self._score_near(low)

        return sorted((score, raw, c) for c, (score, raw) in ranked.items())

    def _simple_slip(self, typed: str, word: str) -> bool:
        """Tell whether `typed` is `word` with one small keyboard slip.

        The slip is two letters swapped or one letter replaced by a neighboring key.
        """
        if len(typed) != len(word) or typed == word:
            return False

        diff = [i for i, (x, y) in enumerate(zip(typed, word, strict=False)) if x != y]

        if len(diff) == 1:
            return word[diff[0]] in self._near.get(typed[diff[0]], ())

        return (
            len(diff) == 2
            and diff[1] == diff[0] + 1
            and typed[diff[0]] == word[diff[1]]
            and typed[diff[1]] == word[diff[0]]
        )

    def _close_candidates(self, low: str, ranked: list[tuple[float, float, str]]) -> list[str]:
        """List the words scoring within the margin of the best one."""
        best = ranked[0][0]
        margin = (
            self.lang.short_margin if len(low) <= self.lang.swap_only_length else self.lang.margin
        )
        close = [c for score, _, c in ranked if score < best + margin]

        return close


    def _decide(
        self, low: str, ranked: list[tuple[float, float, str]]
    ) -> tuple[str | None, list[str]]:
        """(fix or None, candidates to report when None)."""
        best_raw, _, best_c = min((raw, score, c) for score, raw, c in ranked)

        if len(low) <= self.lang.short_word_max:
            tied = [
                c
                for _, raw, c in ranked
                if raw <= best_raw + self.lang.tie_cost and osa(low, c) == osa(low, best_c)
            ]
            in_library = [c for c in tied if c in self.library]

            if (
                len(in_library) == 1
            ):  # the app's own word wins a tie with a general word ("opne": open / one)
                tied = in_library

            if (
                len(tied) > 1
            ):  # equal edit cost ("wnat": what / want): frequency alone must not decide
                top = sorted((self._zipf(c) for c in tied), reverse=True)

                if top[0] - top[1] < self.lang.tie_zipf_gap:
                    return None, tied

        close = self._close_candidates(low, ranked)

        if len(close) == 1:
            c = close[0]

            if len(low) <= self.lang.swap_only_length and not self._simple_slip(low, c):
                return None, close  # a very short word is fixed only by a swap or a neighbor key

            return c, []

        return None, close

    # -- single word

    def _suspect(self, low: str) -> list[str]:
        if len(low) < 3 or low.isdigit():
            return []

        ranked = sorted((self._cost(low, i), i) for i in self._id_index.near(low, 1))

        if not ranked:
            return []

        close = [i for cost, i in ranked if cost < ranked[0][0] + self.lang.id_margin]

        return [self.id_forms[i] for i in close]

    def _strength(self, word: str) -> float:
        """How likely a word is to be what the user meant.

        This is its frequency, plus a boost for library words.
        """
        z = self._zipf(word)

        return z + self.lang.library_boost if word in self.library else z

    def _pair_strength(self, a: str, b: str) -> float | None:
        """Give the weaker half's strength, or None if either half is not a usable word."""
        lang = self.lang
        strength = 9.0

        for h in (a, b):
            other = b if h is a else a

            if len(h) <= 2 and (h not in lang.grammar or (len(h) == 1 and len(other) < 4)):
                return None

            if not (
                h in self.known_words
                or (
                    len(h) >= 3
                    and h not in self.ids
                    and self._zipf(h) >= lang.real_word_zipf + 0.5
                )
            ):
                return None

            strength = min(strength, self._strength(h))

            if len(h) >= 3 and self._strength(h) < lang.split_half_zipf:
                return None

        return strength

    def _two_word_splits(self, low: str) -> list[tuple[float, str]]:
        """Score every way to cut `low` into two known words."""
        scored: list[tuple[float, str]] = []

        for i in range(1, len(low)):
            a, b = low[:i], low[i:]

            if not (a.isalpha() and b.isalpha()):
                continue

            if (strength := self._pair_strength(a, b)) is not None:
                scored.append((strength, f"{a} {b}"))

        return scored


    def _split(self, low: str) -> tuple[float, str] | None:
        """Split "openshot" into (strength, "open shot").

        This applies when both halves are known words and one split is clearly best.
        """
        scored = self._two_word_splits(low)

        if not scored:
            return None

        scored.sort(key=lambda t: (-t[0], t[1]))

        if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.5:
            return None

        return scored[0]

    def _grammar_half(self, low: str) -> bool:
        """Tell whether `low` starts or ends with a grammar word ("ofthe").

        A real compound ("playback") never splits.
        """
        return any(
            len(g) >= 2 and (low.startswith(g) or low.endswith(g)) for g in self.lang.function_words
        )

    def _word(
        self, text: str, quoted: bool, shouting: bool
    ) -> (
        tuple[Literal["keep"]]
        | tuple[Literal["change"], str]
        | tuple[Literal["flag"], str, list[str]]
    ):
        """-> ('keep',) | ('change', replacement) | ('flag', kind, candidates)."""
        lang = self.lang
        low = text.lower()

        if text.isdigit():
            return ("keep",)

        if not quoted and low in lang.shorthand and low not in self.ids:
            return ("change", _match_case(text, lang.shorthand[low]))

        if (
            not quoted
            and low in lang.contractions
            and low not in self.ids
            and low not in self.library
        ):
            return ("change", _match_case(text, lang.contractions[low]))

        by_shape = (
            quoted
            or any(c.isdigit() for c in text)
            or "_" in text
            or (not shouting and len(text) >= 2 and text.isalpha() and text.isupper())
        )

        if low in self.ids:
            return ("keep",)

        if by_shape:
            sus = self._suspect(low)

            if len(sus) == 1:
                return ("flag", "suspect_id", sus)

            return ("keep",)

        if "'" in text:
            return ("keep",)

        if self._is_known(low):
            if (
                low not in self.library
                and self._zipf(low) < lang.rare_merge_zipf
                and self._grammar_half(low)
            ):
                merged = self._split(
                    low
                )  # 'ofthe' is in the dictionary but far rarer than 'of' + 'the'

                if merged is not None and merged[0] >= self._zipf(low) + lang.rare_merge_gap:
                    first, second = merged[1].split(" ")

                    return ("change", _match_case(text, first) + " " + second)

            return ("keep",)

        if len(low) < lang.min_fix_length:
            return ("keep",)

        ranked = self._rank(low)
        merged = self._split(low)

        if merged is not None:
            rivals = [
                r for r in ranked if r[1] < lang.split_rival_cost
            ]  # fixes that cost about one edit

            if not rivals or (
                min(r[1] for r in rivals) >= lang.split_cost
                and merged[0] >= self._strength(rivals[0][2]) - lang.split_slack
            ):
                first, second = merged[1].split(" ")

                return ("change", _match_case(text, first) + " " + second)

        if ranked:
            fix, cands = self._decide(low, ranked)

            if fix is not None:
                return ("change", _match_case(text, fix))

            return ("flag", "ambiguous", cands)

        sus = self._suspect(low)

        if len(sus) == 1:
            return ("flag", "suspect_id", sus)

        return ("keep",)

    # -- whole text

    def fix(self, text: str) -> Fixed:
        """Correct the text and flag what is uncertain."""
        tokens = [(m.start(), m.end(), m.group()) for m in _TOKEN.finditer(text)]
        upper = [t for _, _, t in tokens if _ALPHA.fullmatch(t) and len(t) >= 2]
        shouting = len(upper) >= 2 and sum(t.isupper() for t in upper) / len(upper) >= 0.5
        changes: list[tuple[int, int, str, str]] = []
        flags: list[tuple[int, int, str, str, tuple[str, ...]]] = []
        joined = self._join_fragments(text, tokens)
        changes.extend(joined)
        skip = {
            k for k, (s, e, _) in enumerate(tokens) if any(j[0] <= s and e <= j[1] for j in joined)
        }

        for k, (s, e, tok) in enumerate(tokens):
            if k in skip:
                continue

            quoted = s > 0 and e < len(text) and text[s - 1] in _QUOTES and text[e] in _QUOTES
            r = self._word(tok, quoted, shouting)

            if r[0] == "change":
                changes.append((s, e, tok, r[1]))
            elif r[0] == "flag":
                flags.append((s, e, tok, r[1], tuple(r[2])))

        for m in _REPEAT.finditer(text):
            changes.append((m.start(), m.end(), m.group(), m.group()[0]))

        changes.sort()
        out, pos = [], 0

        for s, e, _, new in changes:
            out.append(text[pos:s])
            out.append(new)
            pos = e

        out.append(text[pos:])

        return Fixed("".join(out), tuple(changes), tuple(sorted(flags)))

    def _joined_word(self, t1: str, t2: str) -> tuple[str, bool]:
        """Join two fragments, and say whether either one is weak on its own."""
        a, b, low = t1.lower(), t2.lower(), (t1 + t2).lower()
        weak = min(self._strength(a), self._strength(b)) < self.lang.fragment_zipf

        return low, weak


    def _join_fragments(
        self, text: str, tokens: list[tuple[int, int, str]]
    ) -> list[tuple[int, int, str, str]]:
        """Join "clo se" into "close".

        This applies to two neighbours, at least one not a word, whose join is a known word.
        """
        found = []
        k = 0

        while k + 1 < len(tokens):
            (s1, e1, t1), (s2, e2, t2) = tokens[k], tokens[k + 1]

            if text[e1:s2] == " " and t1.isalpha() and t2.isalpha():
                low, weak = self._joined_word(t1, t2)

                if (
                    weak
                    and len(low) >= 4
                    and low not in self.ids
                    and self._is_known(low)
                    and self._strength(low) >= self.lang.candidate_zipf + 1
                ):
                    found.append((s1, e2, text[s1:e2], _match_case(t1, low)))
                    k += 2

                    continue

            k += 1

        return found


# --------------------------------------------------------------------------- edit distance


def _adjacent_keys(rows: tuple[str, ...]) -> dict[str, set[str]]:
    """Collect the keys touching each key."""
    near: dict[str, set[str]] = {c: set() for row in rows for c in row}

    for r, row in enumerate(rows):
        for i, c in enumerate(row):
            if i + 1 < len(row):
                near[c].add(row[i + 1])
                near[row[i + 1]].add(c)

            if r + 1 < len(rows):
                below = rows[r + 1]

                for j in (i - 1, i):
                    if 0 <= j < len(below):
                        near[c].add(below[j])
                        near[below[j]].add(c)

    return near


def _neighbors(rows: tuple[str, ...]) -> dict[str, frozenset[str]]:
    near = _adjacent_keys(rows)

    return {k: frozenset(v) for k, v in near.items()}


def osa(a: str, b: str) -> int:
    """Damerau-Levenshtein (adjacent transpositions count 1)."""
    la, lb = len(a), len(b)
    d = [[0] * (lb + 1) for _ in range(la + 1)]

    for i in range(la + 1):
        d[i][0] = i

    for j in range(lb + 1):
        d[0][j] = j

    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            c = 0 if a[i - 1] == b[j - 1] else 1
            v = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + c)

            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, d[i - 2][j - 2] + 1)

            d[i][j] = v

    return d[la][lb]


def _deletes(word: str, depth: int) -> set[str]:
    out = {word}
    layer = {word}

    for _ in range(depth):
        layer = {w[:i] + w[i + 1 :] for w in layer for i in range(len(w))}
        out |= layer

    return out


# --------------------------------------------------------------------------- vocabulary sources


def _scenario_words(directory: Path | str) -> tuple[list[str], list[str | None]]:
    """Collect the names and the texts of every scenario in the library."""
    texts: list[str | None] = []
    names: list[str] = []

    for key, scenario in load_library(directory).items():
        names += [key, scenario.name]

        for chunk in scenario.chunks:
            names.append(chunk.name)

        for step in scenario.steps:
            names.append(step.id)
            texts += [step.action, step.look, step.action_tip or "", step.explanation_tip or ""]

            for fact in (*step.requires, *step.results_in):
                texts.append(fact.name)
                texts += [
                    str(a)
                    for pair in fact.args
                    for a in (pair if isinstance(pair, tuple) else (pair,))
                ]

    return names, texts


def library_vocabulary(
    directory: Path | str = DEFAULT_SCENARIOS,
) -> tuple[set[str], dict[str, str]]:
    """(words lowercased, identifiers) of every scenario in the library."""
    names, texts = _scenario_words(directory)

    return _split_tokens(texts, names)


def _split_tokens(
    texts: Iterable[str | None], words_only: Iterable[str | None] = ()
) -> tuple[set[str], dict[str, str]]:
    """Return lowercased words and {lowercase: as-typed} identifiers.

    `words_only` texts contribute words only.
    """
    words: set[str] = set()
    ids: dict[str, str] = {}

    for text in filter(None, words_only):
        words.update(w.lower() for w in re.findall(r"[A-Za-z]+", text))

    for text in filter(None, texts):
        for tok in re.findall(r"[A-Za-z0-9_]+", text):
            if tok.isalpha() and tok.isupper() and len(tok) >= 2:
                ids.setdefault(tok.lower(), tok)  # PDF, ORBIT: capitals are an identifier shape
            elif any(c.isdigit() for c in tok) or "_" in tok:
                ids.setdefault(tok.lower(), tok)

                for part in tok.split("_"):
                    if any(c.isdigit() for c in part) and part.isalnum():
                        ids.setdefault(part.lower(), part)
                    elif part.isalpha():
                        words.add(part.lower())
            elif tok.isalpha():
                words.add(tok.lower())

    return words, ids


def _name_vocabulary(ids: list[str], names: list[str]) -> tuple[set[str], dict[str, str]]:
    """Split the names and identifiers into words, keeping identifiers whole."""
    words, _ = _split_tokens([], names)
    id_words, id_ids = _split_tokens(ids)

    for i in ids:  # plain names such as ORBIT or akim are identifiers too
        id_ids.setdefault(i.lower(), i)

    return words | id_words, id_ids


def app_names(app_src: Path | str = DEFAULT_APP_SRC) -> tuple[set[str], dict[str, str]]:
    """(name words, ids) from host's fake data. Empty if the app is not importable."""
    src = str(app_src)
    added = src not in sys.path

    if added:
        sys.path.insert(0, src)

    try:
        generate = host_module("data.generate").generate

        data = generate()
    except Exception:  # pragma: no cover - the app checkout is optional
        return set(), {}
    finally:
        if added:
            sys.path.remove(src)

    # wanna-split: ignore[WS213] # the helper would only collect the two lists
    ids: list[str] = []
    names: list[str] = []

    for p in data.projects:
        ids += [p.id, p.code]
        names.append(p.name)

    for u in data.users:
        ids.append(u.id)
        names.append(u.name)

    for s in data.sequences:
        ids += [s.id, s.code]
        names.append(s.name)

    for s in data.shots:
        ids += [s.id, s.code]
        names.append(s.description)

    for t in data.tasks:
        ids.append(t.id)

    for v in data.versions:
        ids.append(v.id)

    return _name_vocabulary(ids, names)


# --------------------------------------------------------------------------- the fixer


def _match_case(src: str, new: str) -> str:
    if len(src) > 1 and src.isupper():
        return new.upper()

    if src[:1].isupper():
        return new[:1].upper() + new[1:]

    return new


@lru_cache(maxsize=1)
def get_fixer() -> Fixer:
    """Build a fixer with the default sources."""
    return Fixer()


def fix(text: str) -> Fixed:
    """Spelling fix with the default library and app names (built once, on first use)."""
    return get_fixer().fix(text)
