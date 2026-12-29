"""Typo-tolerant variant of rules.py, built on the spelling package (no hand-kept word lists).

Same rule engine as rules.py. A normalisation layer gives every word a canonical form (`low`)
that is used
only for decisions (joiner? verb? filler? take-back?); the output is always cut from the user's
original
text, typos included. Where the words come from:

  * grammar words (joiners, filler, take-backs, negations, hedges, prepositions): the closed
  language pack
    `spelling/lang_en.ENGLISH`; typos of them are matched by keyboard-aware edit distance, as
    single words
    and as whole phrases ("no wat", "real qick", "once thats dne")
  * domain words: the scenario library, read at run time (`spelling.fixer`): spelling fixes go
  toward them
  * "is this a real English word?": wordfreq; "does an action start here?": the library's own action
    verbs plus a generic English verb lexicon (`spelling/lexicon.py`)
  * identifiers: by shape (digits, underscore, capitals) and the app's data

Needs wordfreq and the clew package (to read the library); `lemminflect` is optional but gives
verbs the library does not use ("print", "approve"). See rules_fuzzy_notes.md. The first call
builds the
vocabulary (a few seconds); the previous hand-list version is kept as rules_fuzzy_v1.py.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from functools import lru_cache
from typing import Literal

from ..spelling.fixer import DEFAULT_SCENARIOS, get_fixer, osa
from ..spelling.lang_en import ENGLISH
from ..spelling.lexicon import VerbLexicon

try:
    import wordfreq  # noqa: F401

    from clew.loader import load_library  # noqa: F401

    SKIP_REASON = None
except Exception as _exc:
    SKIP_REASON = f"needs wordfreq and clew ({type(_exc).__name__})"

_TOKEN = re.compile(r"[A-Za-z0-9_]+(?:['\u2019][A-Za-z]+)*|[^\sA-Za-z0-9_]")
_QUOTES = "\"'`\u201c\u201d\u2018\u2019"
_ID_RE = re.compile(r"^(?:sh\d+|[A-Za-z]+_[A-Za-z0-9_]+|[A-Z]{3,}|\w*\d\w*)$")

_IDENT_TAIL = re.compile(r"^([a-z]{2,}?)(sh\d+)$")
_INF = 99.0


class _Env:
    """Everything the splitter looks up.

    That is the language pack, the spelling fixer and the verb lexicon.
    """

    def __init__(self) -> None:
        self.lang = lang = ENGLISH
        self.fixer = fx = get_fixer()
        self.lex = VerbLexicon(DEFAULT_SCENARIOS, fx._zipf, lang)
        self.function = lang.function_all
        self.filler = _phr(lang.filler_phrases)
        self.joiners = _phr(lang.joiner_phrases)
        self.tail = sorted(_phr(lang.tail_phrases), key=lambda p: -len(p))
        self.replace = _phr(lang.replace_markers)
        self.drop = _phr(lang.drop_markers)
        self.negation = frozenset(" ".join(p) for p in _phr(lang.negation_phrases))
        self.edge = sorted({p for p in self.filler + self.joiners}, key=lambda t: -len(t))
        self.edge_any = frozenset(w for p in self.edge for w in p)
        self.grammar_phrase_words = frozenset(
            w for p in self.edge + self.replace + self.drop + self.tail for w in p
        )
        self.joiners_multi = sorted((p for p in self.joiners if len(p) >= 2), key=lambda t: -len(t))
        self.filler_join = sorted(
            (p for p in self.filler if len(p) >= 2 and p[-1] in {j[0] for j in self.joiners}),
            key=lambda t: -len(t),
        )  # "go ahead and"
        self.negation_ph = sorted(_phr(lang.negation_phrases), key=lambda t: -len(t))
        self.mid_negation = [p for p in self.negation_ph if p[0] in ("do", "don't", "dont")]
        self.object_pronouns = lang.object_pronouns
        self.strong_mid = [p for p in self.drop + self.replace if len(p) >= 2]
        self.join_words = frozenset(
            p[0] for p in self.joiners
        )  # and, then, next, also, afterwards, once, ...
        self.single_join = frozenset(p[0] for p in self.joiners if len(p) == 1)
        self.edge_single = frozenset(p[0] for p in self.edge) | self.join_words
        phrase_words = {w for p in self.edge + self.replace + self.drop for w in p}
        # words with an apostrophe: "thats" -> "that's" (only when the bare form is not a short
        # real word)
        self.apos = {
            w.replace("'", ""): w
            for w in phrase_words | set(lang.function_all)
            if "'" in w and len(w.replace("'", "")) > 3
        }
        self.targets = sorted(
            w
            for w in phrase_words
            | self.join_words
            | set(lang.negation_phrases)
            | set(lang.function_all)
            | set(lang.hedge_words)
            | {w for p in _phr(lang.hedge_phrases) for w in p}
            if len(w.replace("'", "")) >= 3 and " " not in w
        )
        self.phrases = sorted(
            {
                p
                for p in self.edge + self.replace + self.drop + self.tail + _phr(lang.hedge_phrases)
                if len(p) >= 2
            },
            key=lambda t: -len(t),
        )
        self.hedge_re = re.compile(
            r"\b("
            + "|".join(
                sorted(lang.hedge_words | {p for p in lang.hedge_phrases}, key=lambda w: -len(w))
            )
            + r")\b",
            re.I,
        )
        self.rather_re = re.compile(r"\bor rather\b", re.I)
        self.drop_re = re.compile(
            r"\b("
            + "|".join(
                p.replace(" ", r"\s+")
                for p in lang.drop_markers
                if p not in ("never mind that", "forget it")
            )
            + r")\b",
            re.I,
        )


# ---------------------------------------------------------------------------------------------
# Normalisation layer. Everything below only decides what a word MEANS; output text is always cut
# from the original input.
# ---------------------------------------------------------------------------------------------


class _Tok:
    __slots__ = ("cands", "end", "half", "low", "raw", "res", "start", "text")

    def __init__(
        self,
        text: str,
        start: int,
        low: str | None = None,
        res: int = 0,
        cands: tuple[str, ...] = (),
        half: bool = False,
    ) -> None:
        self.half = (
            half  # one piece of a word that was split to repair a missing space: never cut there
        )
        self.text = text
        self.raw = text.lower().replace("\u2019", "'")  # as typed; canonical form is `low`
        self.low = low if low is not None else self.raw
        self.start = start
        self.end = start + len(text)
        self.res = res  # 0 known, 1 normalised, 2 unknown
        self.cands = cands  # spelling candidates of an ambiguous word


def _phr(items: Iterable[str]) -> list[tuple[str, ...]]:
    return [tuple(p.replace("\u2019", "'").split()) for p in items]


@lru_cache(maxsize=1)
def _env() -> _Env:
    return _Env()


def _idish(low: str) -> bool:
    return any(c.isdigit() or c == "_" for c in low)


def _near_grammar_words(low: str) -> list[tuple[float, str]]:
    """List the grammar words close enough to `low`, with their edit costs."""
    env = _env()
    # wanna-split: ignore[WS201] # the helper is already just this search
    fx = env.fixer
    n = len(low)
    k = env.lang.max_edits(n)
    best = []

    for t in env.targets:
        if abs(len(t) - n) > k:
            continue

        key = t.replace("'", "")
        c = fx._cost(low, key)

        if c <= (0.7 if n <= 3 else 1.0 if n <= 5 else 1.6):
            best.append((c, t))

    return best


def _grammar_fix(low: str) -> tuple[float, str] | None:
    """Nearest grammar word for a word that is not real English.

    Grammar words are joiners, filler, take-backs and negations.
    """
    best = _near_grammar_words(low)

    if not best:
        return None

    best.sort()

    if len(best) > 1 and best[1][0] < best[0][0] + 0.05 and best[0][1] != best[1][1]:
        return None

    return best[0]


def _verb_split(low: str) -> tuple[str, str] | None:
    """A verb run together with its object word.

    For example "chooseproject", "adda" or "pickthe" (verb, then a determiner or real word).
    """
    env = _env()
    fx, lex = env.fixer, env.lex
    best = None

    # wanna-split: ignore[WS201] # the helper is already just this search
    for k in range(3, len(low) - 0):
        a, b = low[:k], low[k:]

        if not b or not lex.strong(a):
            continue

        if (
            b in env.lang.determiners
            or b in env.lang.pronouns
            or (len(b) >= 3 and (fx.is_real(b) or b in fx.ids))
        ) and (best is None or len(a) > len(best[0])):
            best = (a, b)

    return best


@lru_cache(maxsize=65536)
def _word(
    w: str, quoted: bool, shouting: bool
) -> (
    tuple[Literal["keep"]] | tuple[Literal["change"], str] | tuple[Literal["flag"], str, list[str]]
):
    return _env().fixer._word(w, quoted, shouting)


def _resolve(w: str, start: int, text: str, shouting: bool) -> list[_Tok]:
    """Tokens for one raw word: usually one, two when a missing space is repaired."""
    env = _env()
    fx, lex = env.fixer, env.lex
    low = w.lower().replace("\u2019", "'")

    if _idish(low):
        m = _IDENT_TAIL.match(low)

        if m and "_" not in low and (lex.strong(m.group(1)) or m.group(1) in env.join_words):
            k = len(m.group(1))

            return [
                _Tok(w[:k], start, low[:k], half=True),
                _Tok(w[k:], start + k, low[k:], half=True),
            ]

        return [_Tok(w, start, low)]

    plain = low.replace("'", "")

    if low in env.lang.shorthand and low not in fx.ids:
        return [_Tok(w, start, env.lang.shorthand[low], 1)]

    if plain in env.apos and low != env.apos[plain]:
        return [_Tok(w, start, env.apos[plain], 0)]

    quoted = (
        start > 0
        and start + len(w) < len(text)
        and text[start - 1] in _QUOTES
        and text[start + len(w)] in _QUOTES
    )
    r = _word(w, quoted, shouting)

    if r[0] == "change":
        new = r[1].lower()

        if " " in new:  # a missing space: "openshot" -> open shot
            first, second = new.split(" ")
            k = len(first)

            if k + len(second) == len(low):
                return [
                    _Tok(w[:k], start, first, 1, half=True),
                    _Tok(w[k:], start + k, second, 1, half=True),
                ]

            return [_Tok(w, start, low, 2)]

        if new == low:
            return [_Tok(w, start, low)]

        res = 1

        if low not in fx.ids and not fx.is_real(low):
            g = _grammar_fix(low)

            if g and g[1].replace("'", "") != new and g[0] + 0.05 < fx._cost(low, new):
                return [_Tok(w, start, g[1], 1)]

        return [_Tok(w, start, new, res)]

    real = low in fx.ids or fx.is_real(low) or (len(low) <= 2 and low in env.function)

    if r[0] == "flag" and r[1] == "suspect_id":
        return [_Tok(w, start, low)]

    if real:
        return [_Tok(w, start, low)]

    cands = tuple(r[2]) if r[0] == "flag" else ()
    g = _grammar_fix(low) if len(plain) >= 3 else None

    if g and all(fx._cost(low, c) > g[0] + 0.05 for c in cands if c != g[1]):
        return [_Tok(w, start, g[1], 1)]

    sp = _verb_split(low)

    if sp:
        k = len(sp[0])

        return [
            _Tok(w[:k], start, sp[0], 1, half=True),
            _Tok(w[k:], start + k, sp[1], 1, half=True),
        ]

    return [_Tok(w, start, low, 2, cands)]


def _weak(t: _Tok) -> bool:
    """A word as typed that could be a slip: not a common real word."""
    env = _env()

    return t.low != t.raw or t.res == 2 or env.fixer._zipf(t.raw) < env.lang.phrase_slip_zipf


def _near(a: str, b: str) -> bool:
    """Typed word `a` is a slip of grammar word `b` (apostrophes ignored)."""
    fx = _env().fixer
    a, b = a.replace("'", ""), b.replace("'", "")

    if min(len(a), len(b)) < 3 or abs(len(a) - len(b)) > 1:
        return False

    lim = 1 if max(len(a), len(b)) <= 5 else 2

    return osa(a, b) <= lim and fx._cost(a, b) <= (1.0 if lim == 1 else 1.6)


def _has_verb_reading(word: str) -> bool:
    """Tell whether English can use this word as a verb.

    This uses lemminflect; without it the answer is True, so nothing is repaired.
    """
    try:
        # NOTE: `lemminflect` is not a project dependency; only this code path needs it.
        from lemminflect import getAllLemmas
    except Exception:
        return True

    return "VERB" in getAllLemmas(word)


def _pronoun_slot_slip(win: list[_Tok], ph: tuple[str, ...], k: int) -> bool:
    """A real word that cannot fill its slot next to a pronoun.

    It is a slip of the phrase's word ("I men" -> "I mean", "cold you" -> "could you"): the
    neighbour in the phrase is a pronoun that needs a verb, and the typed word has no verb reading.
    """
    lang = _env().lang
    t, w = win[k], ph[k]
    nb = k - 1 if k else k + 1

    if len(ph) != 2 or ph[nb] not in lang.pronouns | lang.subjects or win[nb].low != ph[nb]:
        return False

    if t.res != 0 or _has_verb_reading(t.raw) or not _near(t.raw, w):
        return False

    return (
        _env().fixer._zipf(w) >= _env().fixer._zipf(t.raw) - 0.5
    )  # the intended word is not rarer than the typed one


def _slip_of_preposition(low: str) -> str | None:
    """The preposition a real word is a slip of ("form" -> "from").

    The slip is a swap or neighbour key, and must be the rarer word.
    """
    env = _env()
    fx = env.fixer

    if len(low) < 4:
        return None

    hits = [
        p
        for p in env.lang.prepositions
        if len(p) == len(low)
        and p != low
        and fx._simple_slip(low, p)
        and fx._zipf(p) > fx._zipf(low)
    ]

    return hits[0] if len(hits) == 1 else None


def _noun_slip(low: str) -> str | None:
    """The library noun a bare real word is a cheap slip of ("shoot" -> "shot").

    Such a word is the noun, not a command.
    """
    env = _env()
    fx, lex = env.fixer, env.lex

    if low in lex.verbs or len(low) < 4:
        return None

    hits = [
        c
        for c in fx._pool_a.near(low, 1)
        if c in lex.nouns
        and c not in lex.verbs
        and fx._cost(low, c) <= 0.6
        and fx._strength(c) > fx._strength(low)
    ]

    return hits[0] if len(hits) == 1 else None


def _phrases(toks: list[_Tok]) -> None:
    """Fix whole grammar phrases with a slip in one word.

    For example "no wat", "fro me", "real qick", "once thats dne", "id like".
    """
    env = _env()
    n = len(toks)

    for i in range(n):
        for ph in env.phrases:
            k = len(ph)

            if i + k > n:
                continue

            win = toks[i : i + k]

            if not all(t.low[:1].isalpha() for t in win):
                continue

            exact = fuzzy = 0
            ok = True

            for pos, (t, w) in enumerate(zip(win, ph, strict=False)):
                if t.low == w or t.raw.replace("'", "") == w.replace("'", ""):
                    exact += 1
                elif (_weak(t) and _near(t.raw, w)) or _pronoun_slot_slip(win, ph, pos):
                    fuzzy += 1
                else:
                    ok = False

                    break

            if ok and fuzzy <= 1 and exact >= 1:
                for t, w in zip(win, ph, strict=False):
                    if t.low != w:
                        t.low, t.res = w, 1


def _joined_fragments(
    toks: list[_Tok], text: str
) -> list[tuple[int, int, str, str]]:
    """Find the neighbouring fragments that join into a known word."""
    env = _env()
    fx = env.fixer
    found = fx._join_fragments(
        text, [(t.start, t.end, t.text) for t in toks if t.text.isalnum() or "'" in t.text]
    )

    return found


def _replace_fragments(
    found: list[tuple[int, int, str, str]], text: str, toks: list[_Tok]
) -> list[_Tok]:
    """Put one token in place of each pair of joined fragments."""
    spans = {s: (e, new) for s, e, _, new in found}
    # wanna-split: ignore[WS201] # the helper is already just this rebuild
    out = []
    skip_until = -1

    for t in toks:
        if t.start < skip_until:
            continue

        if t.start in spans:
            e, new = spans[t.start]
            out.append(_Tok(text[t.start : e], t.start, new.lower(), 1))
            skip_until = e
        else:
            out.append(t)

    return out


def _merge_spaced(toks: list[_Tok], text: str) -> list[_Tok]:
    """'Wou ld' / 'proj ect': two fragments that together make a known word become one token."""
    found = _joined_fragments(toks, text)

    if not found:
        return toks

    return _replace_fragments(found, text, toks)


def _is_alpha_tok(t: _Tok) -> bool:
    return t.low[0].isalpha()


def _verb_at(toks: list[_Tok], i: int, n: int | None = None) -> bool:
    """Tell whether a new action starts at toks[i].

    That is a verb, followed by a determiner, pronoun or identifier if it is noun-leaning.
    """
    n = len(toks) if n is None else n

    if i >= n:
        return False

    t = toks[i]

    if not _is_alpha_tok(t) or _idish(t.low) or t.low in _env().fixer.ids:
        return False

    nxt = toks[i + 1] if i + 1 < n else None
    nxt_low = nxt.low if nxt is not None and _is_word(nxt) else ""
    nxt_id = nxt is not None and _is_word(nxt) and (_kind_of(nxt) is not None)

    if (
        (nxt is None or not _is_word(nxt) or nxt.low in _env().edge_any)
        and t.res == 0
        and _noun_slip(t.low)
    ):
        return False  # a bare word that is a slip of a library noun ("next shoot") is that noun

    return _env().lex.is_verb(t.low, nxt_low, nxt_id)


def _pick_verb(t: _Tok, cands: Sequence[str]) -> bool:
    """Set `t` to the one verb among `cands` that is clearly the nearest.

    Nearness is cost, then frequency. Returns True if done.
    """
    env = _env()
    fx = env.fixer
    scored = sorted(
        (round(fx._cost(t.raw, c), 2), -fx._strength(c), c) for c in cands if env.lex.strong(c)
    )

    if not scored:
        return False

    if any(
        c in fx.library and not env.lex.strong(c) and fx._cost(t.raw, c) <= scored[0][0] + 0.05
        for c in cands
    ):
        return (
            False  # a library word ("frame") is as near as the verb: the word is probably that noun
        )

    if (
        len(scored) > 1
        and scored[1][0] <= scored[0][0] + 0.05
        and scored[1][1] - scored[0][1] < 1.0
    ):
        return False

    t.low, t.res = scored[0][2], 1

    return True


def _is_suspect_verb(env: _Env, toks: list[_Tok], i: int) -> bool:
    """Say whether token `i` opens a clause with a weak word that may be a misspelled verb."""
    fx = env.fixer
    t = toks[i]

    if (
        not _is_alpha_tok(t)
        or _idish(t.low)
        or len(t.raw) < 3
        or t.low in fx.ids
        or not _at_clause_start(toks, i)
    ):
        return False

    if (
        t.low in env.function
        or t.low in env.edge_any
        or env.lex.strong(t.low)
        or t.text.isupper()
        or t.low in fx.library
    ):
        return False

    return _weak(t) and not (t.res == 1 and t.low != t.raw and env.lex.strong(t.low))


def _expect_verb(toks: list[_Tok]) -> None:
    """A clause must start with a verb.

    A rare real word there ("rad the notes") is a slip of the nearest verb.
    """
    env = _env()
    fx = env.fixer
    len(toks)

    # wanna-split: ignore[WS208] # the loop is the whole function
    for i, t in enumerate(toks):
        if not _is_suspect_verb(env, toks, i):
            continue

        if t.cands and _pick_verb(t, t.cands):
            continue

        ranked = [(raw, c) for _, raw, c in fx._rank(t.raw) if raw <= 1.0]
        near = [c for _, c in ranked]
        _pick_verb(t, near)


def _joiner_slips(toks: list[_Tok]) -> None:
    """Repair a damaged joiner between an object and a new verb.

    For example "sh0040 ten read" or "list snd open".
    """
    env = _env()
    n = len(toks)

    for i in range(1, n - 1):
        t, prev = toks[i], toks[i - 1]

        if (
            not _is_alpha_tok(t)
            or _idish(t.low)
            or t.low in env.single_join
            or t.low in env.fixer.ids
            or len(t.raw) < 3
        ):
            continue

        if _is_word(prev) and (
            prev.low in env.lang.prepositions
            or _verb_at(toks, i - 1, n)
            or (prev.low in env.edge_any and prev.low not in env.single_join)
        ):
            continue

        if env.lex.strong(t.low) or not _verb_like(toks, i + 1, n):
            continue

        if (
            prev.res == 2
            and _is_word(prev)
            and (not prev.cands or any(c in env.lang.prepositions for c in prev.cands))
        ):
            # "fom the shoot": the word before may be a damaged preposition, not the end of a
            # command
            continue

        best = sorted(
            (fx_cost, j)
            for j in ("then", "and", "also", "next")
            for fx_cost in [env.fixer._cost(t.raw, j)]
            if fx_cost <= 1.0 and _near(t.raw, j)
        )

        if best and (len(best) == 1 or best[1][0] > best[0][0] + 0.05):
            t.low, t.res = best[0][1], 1


def _edge_before(toks: list[_Tok], i: int) -> bool:
    """Tell whether a filler or joiner phrase ends right before toks[i].

    The phrase is whole, such as "and then", "after that" or "please".
    """
    env = _env()

    for p in env.edge:
        k = len(p)

        if i - k >= 0 and all(toks[i - k + j].low == p[j] for j in range(k)):
            if (
                k == 1
                and p[0] in env.single_join
                and i - 2 >= 0
                and toks[i - 2].low in env.lang.prepositions
            ):
                continue  # "the next shot"

            return True

    return False


def _at_clause_start(toks: list[_Tok], i: int) -> bool:
    prev = toks[i - 1] if i else None

    return prev is None or not _is_alpha_tok(prev) or _edge_before(toks, i)


def _verb_like(toks: list[_Tok], i: int, n: int | None = None) -> bool:
    """Tell whether a verb starts here.

    An unresolved slip with a verb among its spellings also counts ("chek" -> check).
    """
    n = len(toks) if n is None else n

    if i >= n:
        return False

    t = toks[i]

    return _verb_at(toks, i, n) or (t.res == 2 and any(_env().lex.strong(c) for c in t.cands))


def _resolve_ambiguous(toks: list[_Tok]) -> None:
    """Decide a word with several equally good spellings by the role it must play.

    For example "tehn open" -> joiner, "opne it" -> verb.
    """
    env = _env()
    n = len(toks)

    for i, t in enumerate(toks):
        if t.res != 2 or not t.cands:
            continue

        at_start = _at_clause_start(toks, i)
        nxt_verb = _verb_like(toks, i + 1, n)
        joins = [c for c in t.cands if c in env.single_join]
        edge = [c for c in t.cands if c in env.grammar_phrase_words and len(c) >= 3]
        at_end = i + 1 >= n or not _is_alpha_tok(toks[i + 1])
        nxt = toks[i + 1] if i + 1 < n else None

        if len(edge) == 1 and ((at_start and nxt_verb) or at_end):
            t.low, t.res = (
                edge[0],
                1,
            )  # filler and take-backs sit at the edges ("llease open", "play it intead")

            continue

        if "not" in t.cands and nxt is not None and _kind_of(nxt):
            t.low, t.res = "not", 1  # "also not sh0040"

            continue

        if at_start and _pick_verb(t, t.cands):
            continue

        if joins and nxt_verb and len(joins) == 1:
            t.low, t.res = joins[0], 1


def _check_then(toks: list[_Tok]) -> None:
    """Check a "then" that came from a damaged word.

    A new clause must follow it, or else the word was "the".
    """
    n = len(toks)

    for i, t in enumerate(toks):
        if t.low in _env().single_join and t.res == 1 and not _starts_clause(toks, i + 1, n):
            t.low = t.raw


def _tokenize(text: str) -> list[_Tok]:
    letters = [t for t in re.findall(r"[A-Za-z]+", text) if len(t) >= 2]
    shouting = len(letters) >= 2 and sum(t.isupper() for t in letters) / len(letters) >= 0.5
    toks = []

    for m in _TOKEN.finditer(text):
        w = m.group()

        if w[0].isalnum() or w[0] == "_":
            toks.extend(_resolve(w, m.start(), text, shouting))
        else:
            toks.append(_Tok(w, m.start()))

    toks = _merge_spaced(toks, text)
    _phrases(toks)

    for _ in range(
        2
    ):  # a repaired joiner makes the next word a clause start, and the other way round
        _resolve_ambiguous(toks)
        _expect_verb(toks)
        _joiner_slips(toks)

    _check_then(toks)

    return toks


def _is_word(t: _Tok) -> bool:
    return t.low[0].isalnum() or t.low[0] == "_"


def _match_at(
    toks: list[_Tok], i: int, phrases: Iterable[tuple[str, ...]], limit: int | None = None
) -> int:
    """Longest phrase (tuple of lowercase words) matching at toks[i]; returns its length or 0."""
    n = len(toks) if limit is None else limit

    for ph in phrases:
        k = len(ph)

        if i + k <= n and all(toks[i + j].low == ph[j] and not toks[i + j].half for j in range(k)):
            return k

    return 0


def _skip_edge(toks: list[_Tok], i: int, n: int) -> int:
    """Skip filler, joiners and punctuation (not quotes) starting at i."""
    while i < n:
        t = toks[i]

        if not _is_word(t) and t.low not in ('"', "'", "\u201c"):
            i += 1

            continue

        k = _match_at(toks, i, _env().edge, n)

        if k:
            i += k

            continue

        break

    return i


def _starts_clause(toks: list[_Tok], i: int, n: int) -> bool:
    """Tell whether a new clause begins at toks[i] after filler.

    A clause is a verb phrase, "I ..." or a negation.
    """
    i = _skip_edge(toks, i, n)

    if i >= n:
        return False

    w = toks[i].low

    return _verb_at(toks, i, n) or w == "i" or w in _env().negation or w == "actually"


def _split_segments(text: str, toks: list[_Tok]) -> list[tuple[str, list[int]]]:
    """Return [(kind, [token indexes])] where kind is how the segment was begun."""
    env = _env()
    n = len(toks)
    segs: list[tuple[str, list[int]]] = []
    cur: list[int] = []
    kind = "hard"
    last_num = 0
    i = 0

    def flush(newkind: str) -> None:
        nonlocal cur, kind
        segs.append((kind, cur))
        cur = []
        kind = newkind

    while i < n:
        t = toks[i]
        prev_end = toks[i - 1].end if i else 0
        gap = text[prev_end : t.start]

        if "\n" in gap and cur:
            flush("hard")

        if _is_word(t):
            # list markers: "1." "2)"
            if (
                t.low.isdigit()
                and len(t.low) <= 2
                and i + 1 < n
                and toks[i + 1].low in (".", ")")
                and toks[i + 1].start == t.end
                and i + 2 < n
                and (
                    toks[i + 2].start > toks[i + 1].end
                    or (_is_word(toks[i + 2]) and toks[i + 2].low[0].isalpha())
                )
            ):
                num = int(t.low)
                line_start = (not cur) or "\n" in gap

                if line_start or num == last_num + 1 or num == 1:
                    last_num = num
                    flush("hard")
                    i += 2

                    continue

            low = t.low
            k = _match_at(
                toks, i, env.filler_join, n
            )  # "go ahead and": its "and" does not separate

            if k:
                cur.extend(range(i, i + k))
                i += k

                continue

            k = _match_at(
                toks, i, env.joiners_multi, n
            )  # "and then", "after that", "once that's done"

            if k:
                flush("soft")
                i += k

                continue

            if low == "then" and not t.half:
                flush("soft")
                i += 1

                continue

            if (
                low in env.single_join
                and not t.half
                and _starts_clause(toks, i + 1, n)
                and not (i and toks[i - 1].low in env.lang.prepositions and _is_word(toks[i - 1]))
            ):
                flush("soft")
                i += 1

                continue

            cur.append(i)
            i += 1

            continue

        # punctuation
        if t.low in (";", "!", "?"):
            flush("hard")
        elif t.low == ".":
            if i + 1 >= n or toks[i + 1].start > t.end or not _is_word(toks[i + 1]):
                flush("hard")  # end of text, ". ", or repeated marks ("..", ".,")
            elif _verb_at(toks, i + 1, n) or toks[i + 1].low in env.edge_single:
                flush("hard")  # missing space after the full stop ("sh0040.play")
            else:
                cur.append(i)
        elif t.low == ",":
            flush("comma")
        else:
            cur.append(i)

        i += 1

    segs.append((kind, cur))

    return segs


def _trim(toks: list[_Tok], idx: list[int]) -> list[int]:
    """Trim edge filler/joiners/punctuation; keep balanced edge quotes."""
    idx = list(idx)
    changed = True

    while changed and idx:
        changed = False
        # leading
        j = _skip_edge_list(toks, idx)

        if j:
            idx = idx[j:]
            changed = True

        # trailing
        while idx and not _is_word(toks[idx[-1]]) and toks[idx[-1]].low not in ('"', "'"):
            idx.pop()
            changed = True

        if idx and toks[idx[-1]].low in ('"', "'") and _unbalanced(toks, idx):
            idx.pop()
            changed = True

        if idx and toks[idx[0]].low in ('"', "'") and _unbalanced(toks, idx):
            idx.pop(0)
            changed = True

        k = _tail_edge(toks, idx)

        if k:
            idx = idx[:-k]
            changed = True

    return idx


def _unbalanced(toks: list[_Tok], idx: list[int]) -> bool:
    return sum(1 for i in idx if toks[i].low == '"') % 2 == 1 or (
        sum(1 for i in idx if toks[i].low == "'") % 2 == 1
        and not any(_is_word(toks[i]) and "'" in toks[i].low for i in idx)
    )


def _skip_edge_list(toks: list[_Tok], idx: list[int]) -> int:
    sub = [toks[i] for i in idx]

    return _skip_edge(sub, 0, len(sub))


def _tail_edge(toks: list[_Tok], idx: list[int]) -> int:
    sub = [toks[i] for i in idx]
    n = len(sub)

    for ph in _env().tail:
        k = len(ph)

        if n > k and all(sub[n - k + j].low == ph[j] and not sub[n - k + j].half for j in range(k)):
            return k

    return 0


def _kind_of(tok: _Tok) -> str | None:
    low = tok.low

    if "_" in low:
        return "task"

    if re.fullmatch(r"sh\d+", low):
        return "shot"

    if tok.text.isupper() and len(low) >= 3 and low.isalpha():
        return "proj"

    if any(c.isdigit() for c in low):
        return "num"

    return None


def _first_word(toks: list[_Tok], idx: list[int]) -> str | None:
    for i in idx:
        if _is_word(toks[i]):
            return toks[i].low

    return None


def _has_verb(toks: list[_Tok], idx: list[int]) -> bool:
    first = next((i for i in idx if _is_word(toks[i])), None)

    if first is not None and (_verb_at(toks, first) or toks[first].low == "i"):
        return True

    content = [i for i in idx if _is_word(toks[i])]

    return len(content) > 4


def _swap(toks: list[_Tok], prev: list[int], rep: list[int]) -> list[int]:
    """Apply a verbless correction `rep` to the earlier intent `prev` (lists of token indexes)."""
    rep = [i for i in rep]

    for i in reversed(rep):
        k = _kind_of(toks[i])

        if k:
            for j in range(len(prev) - 1, -1, -1):
                if _kind_of(toks[prev[j]]) == k:
                    new = prev[:j] + rep[rep.index(i) : rep.index(i) + 1] + prev[j + 1 :]

                    # a noun in rep directly before the id replaces the same noun in prev
                    return new

            break

    for j in range(len(prev) - 1, -1, -1):
        if toks[prev[j]].low in ("to", "as", "into") and j < len(prev) - 1:
            return prev[: j + 1] + rep

    if toks[rep[0]].low in _env().lang.prepositions:
        for j in range(len(prev) - 1, 0, -1):
            if toks[prev[j]].low == toks[rep[0]].low:
                return prev[:j] + rep

    count = len(rep)

    if len(prev) > count:
        return prev[:-count] + rep

    return rep


def _render(text: str, toks: list[_Tok], idx: list[int]) -> str:
    out = []

    for n, i in enumerate(idx):
        if n:
            p = idx[n - 1]
            out.append(text[toks[p].end : toks[i].start] if i == p + 1 else " ")

        out.append(toks[i].text)

    return "".join(out)


def _strip_not_but(toks: list[_Tok], idx: list[int]) -> list[int]:
    low = [toks[i].low for i in idx]

    if "not" in low and "but" in low:
        a, b = low.index("not"), low.index("but")

        if 0 < a < b <= a + 4:
            return idx[:a] + idx[b + 1 :]

    return idx


def _unsure(text: str, toks: list[_Tok], flips: int) -> bool:
    env = _env()

    if flips >= 3:
        return True

    if env.hedge_re.search(text):
        # "or rather" is a correction, not a hedge
        stripped = env.rather_re.sub("", text)

        if env.hedge_re.search(stripped):
            return True

    low = [t.low for t in toks]

    for i, w in enumerate(low):
        if (
            w == "not"
            and i + 1 < len(low)
            and _kind_of(toks[i + 1])
            and "but" not in low[i + 1 : i + 5]
        ) and any(low[j] == low[i + 1] for j in range(i)):
            return True

    return False


def _vague(toks: list[_Tok], idx: list[int]) -> bool:
    words = [toks[i].low for i in idx if _is_word(toks[i])]

    if not words:
        return True

    lang = _env().lang

    return bool(words[0] in lang.vague_verbs and all(w in lang.vague_rest for w in words[1:]))


def _ambiguous(toks: list[_Tok], idx: list[int]) -> bool:
    """One intent that hides a step boundary or a retraction scope: we cannot tell, so do not guess.

    "choose project ORBIT open shot sh0040" (two commands, no separator) and
    "open shot sh0040 play it never mind that" (a take-back in the middle of a run-on).
    """
    env = _env()
    low = [toks[i].low for i in idx]
    n = len(low)

    for k in range(1, n):
        w = low[k]
        prev = low[k - 1]

        if _verb_at(toks, idx[k]) and (_kind_of(toks[idx[k - 1]]) or prev in env.object_pronouns):
            if (
                _slip_of_preposition(w)
                and k + 1 < n
                and (low[k + 1] in env.lang.determiners or _kind_of(toks[idx[k + 1]]))
            ):
                # "details for sh0040 form the shot list": a slip of "from", not a new command
                continue

            # a finished command (…ORBIT, …it) with a new verb right after it and no separator
            return True

        for ph in env.strong_mid:
            if tuple(low[k : k + len(ph)]) == ph:
                return True

        if any(tuple(low[k : k + len(ph)]) == ph for ph in env.mid_negation):
            return True

        if w == "actually" and prev not in env.lang.subjects:
            j = k + 1

            while j < n and low[j] in env.edge_any:
                j += 1

            if j < n and _verb_at(toks, idx[j]):
                return True

        if w == "instead" and k + 1 < n:
            return True

    return False


def _gibberish(toks: list[_Tok]) -> bool:
    """Too many words that are neither known nor a near miss of a known word: do not guess."""
    words = [
        t
        for t in toks
        if _is_alpha_tok(t)
        and not (t.text.isupper() and len(t.text) >= 3)
        and not any(c.isdigit() or c == "_" for c in t.low)
    ]

    if len(words) < 3:
        return False

    bad = sum(1 for t in words if t.res == 2 and len(t.low) >= 4)

    return bad >= 3 and bad * 10 >= len(words) * 5


def _split(text: str) -> list[str] | None:
    env = _env()
    text = text.replace("\u2019", "'")
    toks = _tokenize(text)
    segs = _split_segments(text, toks)
    len(toks)
    out: list[list[int]] = []
    pending = False
    retracted = False
    ctext = " ".join(t.low for t in toks)
    flips = len(env.drop_re.findall(ctext))

    if _gibberish(toks):
        return None

    for kind, raw in segs:
        idx = _trim(toks, raw)

        # leading markers
        while idx:
            sub = [toks[i] for i in idx]
            k = _match_at(sub, 0, env.drop)

            if k:
                if out:
                    out.pop()

                retracted = True
                pending = False
                idx = _trim(toks, idx[k:])

                continue

            k = _match_at(sub, 0, env.replace)

            if k:
                # "actually" needs a following clause to count as a correction
                flips += 1
                pending = True
                retracted = True
                idx = _trim(toks, idx[k:])

                continue

            break

        idx = _strip_not_but(toks, idx)

        if not idx:
            continue

        if _ambiguous(toks, idx):
            return None

        if _match_at([toks[i] for i in idx[:3]], 0, env.negation_ph):
            if pending and out:
                out.pop()

            pending = False
            retracted = True

            continue

        if pending:
            pending = False

            if out and not _has_verb(toks, idx):
                out[-1] = _swap(toks, out[-1], idx)
            elif out:
                out[-1] = idx
            else:
                out.append(idx)

            continue

        if kind == "comma" and out:
            w = toks[idx[0]]

            if (
                w.low in env.lang.prepositions
                or (_kind_of(w) and not _verb_at(toks, idx[0]))
                or not _is_word(w)
            ):
                out[-1] = out[-1] + list(range(out[-1][-1] + 1, idx[0])) + idx

                continue

        out.append(idx)

    if not out and not retracted:
        return None

    if _unsure(ctext, toks, flips):
        return None

    if any(_vague(toks, o) for o in out):
        return None

    return [_render(text, toks, o) for o in out]


def split(text: str) -> list[str] | None:
    """Split the text into intents, or return None if splitting fails."""
    try:
        return _split(text)
    except Exception:
        return None
