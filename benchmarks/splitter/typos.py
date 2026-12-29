"""Deterministic typo and noise variants of the clean splitter cases.

Every clean case becomes several damaged variants whose gold answer is rebuilt automatically.
The contract is unchanged: intents are the user's own words as typed, so a typo stays in the
expected output ("paly it", not "play it").

How the gold answer stays correct
---------------------------------
1. Each expected intent must be a whole-word substring of the clean input (found in order).
   Cases where it is not (verbless correction swaps such as "open shot sh0040, actually sh0050")
   produce no variants rather than a guess.
2. The input is cut into pieces (word, or gap between words) and each piece remembers which
   expected intent it belongs to (or none, for joiners, filler, retracted text, separators).
3. Damage is applied to pieces. The damaged expected intents are the concatenation of the
   damaged pieces they own, so expected words always come from the damaged input.
4. Merging two words (missing space) only happens inside one intent, never across a joiner.
5. Identifiers (sh0040, ORBIT, ORBIT_sh0040_anim, v002, PDF) and the phrases "pending review"
   and "in progress" are never damaged in the main sets. ID_TYPOS damages only identifiers.

Rejection set
-------------
A damaged word is rejected when it turns into a different word from MEANINGFUL (verbs, joiners,
filler, take-back words, negations, hedges), because that changes the meaning ("so" -> "do",
"go" -> "to"). A change that only alters case or drops an apostrophe ("dont") is the same word
and is allowed. Damaged filler and joiners ("plz", "thne", "adn") are still expected to be
treated as filler and joiners: that is the robustness being tested.

Everything is seeded: `random.Random(str)` per case, level and attempt; no global random.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from benchmarks.splitter.simplify_gold_builders import (
        Simple,
    )


import itertools
import random
import re
from dataclasses import dataclass

from .cases import CASES, Case
from .simplify_gold import (
    GOLD,
)
from .simplify_gold_builders import (
    Simple,
)

# --------------------------------------------------------------------------- rejection set

VERBS = frozenset(
    [
        "open",
        "play",
        "read",
        "add",
        "submit",
        "check",
        "select",
        "choose",
        "look",
        "show",
        "pick",
        "tell",
        "make",
        "print",
        "flag",
        "start",
        "restore",
        "set",
        "change",
        "bring",
        "compare",
        "export",
        "delete",
        "archive",
        "sort",
        "approve",
        "mark",
        "display",
        "pause",
        "find",
        "list",
        "save",
        "run",
        "stop",
        "close",
        "hide",
        "move",
        "pin",
        "expand",
        "collapse",
        "create",
        "remove",
        "rename",
        "send",
        "view",
        "see",
        "load",
        "get",
        "go",
        "do",
    ]
)
JOINERS = frozenset(
    ["and", "then", "next", "also", "after", "that", "once", "done", "when", "that's", "thats"]
)
FILLER = frozenset(
    [
        "please",
        "can",
        "could",
        "would",
        "you",
        "um",
        "uh",
        "ok",
        "so",
        "i",
        "d",
        "want",
        "like",
        "go",
        "ahead",
        "let's",
        "lets",
        "real",
        "quick",
        "for",
        "me",
        "to",
    ]
)
TAKEBACKS = frozenset(
    ["actually", "scratch", "forget", "never", "mind", "no", "wait", "sorry", "mean", "instead"]
)
NEGATIONS = frozenset(["not", "don't", "dont", "doesn't", "never"])
HEDGES = frozenset(["or", "maybe", "either", "whichever"])

# --------------------------------------------------------------------------- QWERTY

_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")

# --------------------------------------------------------------------------- word damage
# Each function: (word, rng) -> damaged word, or None when it does not apply.

MISSPELLINGS: dict[str, tuple[str, ...]] = {
    "also": ("aslo",),
    "and": ("adn",),
    "the": ("teh", "hte"),
    "then": ("thne",),
    "just": ("jsut",),
    "please": ("plz", "pls"),
    "you": ("u",),
    "your": ("ur",),
    "with": ("w/",),
    "before": ("b4",),
    "actually": ("acutally", "actualy"),
    "version": ("verson", "verison"),
    "latest": ("lastest",),
    "monitor": ("moniter",),
    "description": ("discription",),
    "review": ("reveiw",),
    "selected": ("seleted",),
    "could": ("cud",),
    "would": ("wud",),
    "that": ("taht",),
    "about": ("abuot",),
    "check": ("chek",),
}

MERGE_WEIGHT = 1.5

# --------------------------------------------------------------------------- punctuation damage
# Each function: (gap text, rng) -> new gap text, or None when it does not apply.

PUNCT = ",;.!?"

# --------------------------------------------------------------------------- parsing

_TOKEN = re.compile(r"[A-Za-z0-9_]+(?:'[A-Za-z]+)*")
_ALPHA = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)*")
_TAKEBACK = re.compile(
    r"actually|scratch|forget|never mind|no wait|sorry|i mean|don't|dont|instead", re.I
)
_PHRASES = (("pending", "review"), ("in", "progress"))
_ID_LIKE = re.compile(r"[A-Za-z]+_[A-Za-z0-9_]+|[A-Za-z]+\d+")

LEVELS = ("light", "medium", "heavy", "punct")
LEVEL_WEIGHTS = {"light": 3, "medium": 3, "heavy": 2, "punct": 2}

# --------------------------------------------------------------------------- whole-sentence stress

SCRAMBLE_LEVELS = ("scramble_keep_joiners", "scramble_all", "flat")

_SIMPLE_CACHE: dict[str, list[tuple[str, Simple]]] = {}


@dataclass
class Piece:
    text: str
    word: bool
    owner: int  # index of the expected intent that owns it, -1 outside every intent
    protected: bool = False  # never damaged in the main sets
    ident: bool = False  # an identifier (damaged only by ID_TYPOS)
    alpha: bool = False  # plain damageable word


@dataclass
class Doc:
    case: Case
    pieces: list[Piece]
    n_intents: int


def _norm(word: str) -> str:
    return word.lower().replace("'", "")


# Stays here because it needs _norm at import.
MEANINGFUL = frozenset(  # colint: ignore[STY-004]
    _norm(w) for w in VERBS | JOINERS | FILLER | TAKEBACKS | NEGATIONS | HEDGES
)
# Joiners that the keep-joiners scramble leaves intact.
# Stays here because it needs _norm at import.
JOINER_KEEP = frozenset(_norm(w) for w in JOINERS)  # colint: ignore[STY-004]


def rejected(original: str, damaged: str) -> bool:
    """True when `damaged` became a different meaningful word (so the variant would be unfair)."""
    if _norm(damaged) == _norm(original):
        return False

    parts = [_norm(p) for p in damaged.split()]

    return any(p in MEANINGFUL for p in parts)


def _adjacent_keys() -> dict[str, set[str]]:
    """Collect the keys touching each key on the staggered QWERTY rows."""
    near: dict[str, set[str]] = {c: set() for row in _ROWS for c in row}

    for r, row in enumerate(_ROWS):
        for i, c in enumerate(row):
            if i + 1 < len(row):
                near[c].add(row[i + 1])
                near[row[i + 1]].add(c)

            if r + 1 < len(_ROWS):
                below = _ROWS[r + 1]

                # Staggered keys: a key touches the two keys below it, columns i-1 and i.
                for j in (i - 1, i):
                    if 0 <= j < len(below):
                        near[c].add(below[j])
                        near[below[j]].add(c)

    return near


def _build_qwerty() -> dict[str, frozenset[str]]:
    near = _adjacent_keys()

    return {k: frozenset(v) for k, v in near.items()}


# Stays here because it needs _build_qwerty at import.
QWERTY = _build_qwerty()  # colint: ignore[STY-004]


def _plain(word: str) -> bool:
    return word.isalpha() and word.isascii()


def _match_case(src: str, new: str) -> str:
    if len(src) > 1 and src.isupper():
        return new.upper()

    if src[:1].isupper():
        return new[:1].upper() + new[1:]

    return new


def d_neighbor(word: str, rng: random.Random) -> str | None:
    if len(word) < 3 or not _plain(word):
        return None

    i = rng.randrange(len(word))
    ch = word[i]
    nb = rng.choice(sorted(QWERTY[ch.lower()]))

    return word[:i] + (nb.upper() if ch.isupper() else nb) + word[i + 1 :]


# API-002: every damage takes the same arguments.
def d_swap(word: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    if len(word) < 3 or not _plain(word):
        return None

    spots = [i for i in range(1, len(word) - 1) if word[i].lower() != word[i + 1].lower()]

    if not spots:
        return None

    i = rng.choice(spots)

    return word[:i] + word[i + 1] + word[i] + word[i + 2 :]


# API-002: every damage takes the same arguments.
def d_drop(word: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    if len(word) < 4 or not _plain(word):
        return None

    i = rng.randrange(1, len(word))

    return word[:i] + word[i + 1 :]


# API-002: every damage takes the same arguments.
def d_double(word: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    if len(word) < 3 or not _plain(word):
        return None

    spots = [
        i
        for i in range(1, len(word))
        if i + 1 >= len(word) or word[i].lower() != word[i + 1].lower()
    ]
    spots = [i for i in spots if word[i].lower() != word[i - 1].lower()]

    if not spots:
        return None

    i = rng.choice(spots)

    return word[: i + 1] + word[i] + word[i + 1 :]


def d_extra_key(word: str, rng: random.Random) -> str | None:
    if len(word) < 3 or not _plain(word):
        return None

    i = rng.randrange(len(word))
    ch = word[i]
    nb = rng.choice(sorted(QWERTY[ch.lower()]))

    return word[: i + 1] + (nb.upper() if ch.isupper() else nb) + word[i + 1 :]


def _case_options(word: str, rng: random.Random) -> list[str]:
    """List the ways to damage the capitalization of `word`."""
    options = []

    if not word.isupper():
        options.append(word.upper())
        i = rng.randrange(len(word))
        options.append(word[:i] + word[i].swapcase() + word[i + 1 :])

    if word.isupper():
        options.append(word.lower())

    if word[0].isupper() and not word.isupper():
        options.append(word[0].lower() + word[1:])

    return options


def d_case(word: str, rng: random.Random) -> str | None:
    if len(word) < 2 or not _plain(word):
        return None

    options = _case_options(word, rng)

    return rng.choice(options) if options else None


def d_apostrophe(word: str, rng: random.Random) -> str | None:
    return word.replace("'", "", 1) if "'" in word else None


# API-002: every damage takes the same arguments.
def d_misspell(word: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    table = MISSPELLINGS.get(word.lower())

    if not table:
        return None

    return _match_case(word, rng.choice(table))


# API-002: every damage takes the same arguments.
def d_extra_space(word: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    if len(word) < 5 or not _plain(word):
        return None

    i = rng.randrange(2, len(word) - 1)

    return word[:i] + " " + word[i:]


# name -> (function, weight). Missing-space merge is handled separately (it needs two words).
# Stays here because it needs d_apostrophe and d_case at import.
WORD_DAMAGES = {  # colint: ignore[STY-004]
    "neighbor": (d_neighbor, 3.0),
    "swap": (d_swap, 3.0),
    "drop": (d_drop, 2.0),
    "double": (d_double, 2.0),
    "extra_key": (d_extra_key, 1.5),
    "case": (d_case, 2.0),
    "apostrophe": (d_apostrophe, 4.0),
    "misspell": (d_misspell, 5.0),
    "extra_space": (d_extra_space, 0.3),  # low rate on purpose
}


def p_repeat(gap: str, rng: random.Random) -> str | None:
    spots = [i for i, c in enumerate(gap) if c in PUNCT]

    if not spots:
        return None

    i = rng.choice(spots)
    rep = {",": [",,"], ";": [";;"], ".": ["..", "..."], "!": ["!!"], "?": ["?!", "??"]}[gap[i]]

    return gap[:i] + rng.choice(rep) + gap[i + 1 :]


# API-002: every damage takes the same arguments.
def p_no_space(gap: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    spots = [m for m in re.finditer(r"([,;.!?])[ \t]+", gap)]

    if not spots:
        return None

    m = rng.choice(spots)

    return gap[: m.start()] + m.group(1) + gap[m.end() :]


# API-002: every damage takes the same arguments.
def p_space_before(gap: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    spots = [i for i, c in enumerate(gap) if c in PUNCT and (i == 0 or gap[i - 1] != " ")]

    if not spots:
        return None

    i = rng.choice(spots)

    return gap[:i] + " " + gap[i:]


def p_swap(gap: str, rng: random.Random) -> str | None:
    spots = [i for i, c in enumerate(gap) if c in ",;."]

    if not spots:
        return None

    i = rng.choice(spots)
    new = {",": [".", ";"], ";": [","], ".": [","]}[gap[i]]

    return gap[:i] + rng.choice(new) + gap[i + 1 :]


# Stays here because it needs p_no_space and p_repeat at import.
PUNCT_DAMAGES = {  # colint: ignore[STY-004]
    "repeat": (p_repeat, 2.0),
    "no_space": (p_no_space, 2.0),
    "space_before": (p_space_before, 1.5),
    "swap": (p_swap, 1.5),
}


# API-002: every damage takes the same arguments.
def p_stray_lead(gap: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    return rng.choice([",", ";", ".", ".."]) + gap


# API-002: every damage takes the same arguments.
def p_stray_trail(gap: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    return gap + rng.choice(["..", "...", "!!", "?!", ",", ";", "!"])


# Stays here because it needs p_stray_lead and p_stray_trail at import.
STRAY_DAMAGES = {  # colint: ignore[STY-004]
    "stray_lead": p_stray_lead,
    "stray_trail": p_stray_trail,
}


# --------------------------------------------------------------------------- identifier damage


def _digit_runs(word: str) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(r"\d+", word)]


def i_digit_drop(word: str, rng: random.Random) -> str | None:
    runs = [(a, b) for a, b in _digit_runs(word) if b - a >= 2]

    if not runs:
        return None

    a, b = rng.choice(runs)
    i = rng.randrange(a, b)

    return word[:i] + word[i + 1 :]


# API-002: every damage takes the same arguments.
def i_digit_swap(word: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    spots = [i for a, b in _digit_runs(word) for i in range(a, b - 1) if word[i] != word[i + 1]]

    if not spots:
        return None

    i = rng.choice(spots)

    return word[:i] + word[i + 1] + word[i] + word[i + 2 :]


# API-002: every damage takes the same arguments.
def i_digit_double(word: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    spots = [i for a, b in _digit_runs(word) for i in range(a, b)]

    if not spots:
        return None

    i = rng.choice(spots)

    return word[: i + 1] + word[i] + word[i + 1 :]


def i_digit_sub(word: str, rng: random.Random) -> str | None:
    spots = [i for a, b in _digit_runs(word) for i in range(a, b)]

    if not spots:
        return None

    i = rng.choice(spots)
    d = int(word[i])

    return word[:i] + str(rng.choice([x for x in (d - 1, d + 1) if 0 <= x <= 9])) + word[i + 1 :]


def _letter_segments(word: str) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(r"[A-Za-z]{3,}", word)]


# API-002: every damage takes the same arguments.
def i_letter_swap(word: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    spots = [
        i for a, b in _letter_segments(word) for i in range(a, b - 1) if word[i] != word[i + 1]
    ]

    if not spots:
        return None

    i = rng.choice(spots)

    return word[:i] + word[i + 1] + word[i] + word[i + 2 :]


# API-002: every damage takes the same arguments.
def i_letter_drop(word: str, rng: random.Random) -> str | None:  # colint: ignore[API-002]
    spots = [i for a, b in _letter_segments(word) if b - a >= 4 for i in range(a + 1, b)]

    if not spots:
        return None

    i = rng.choice(spots)

    return word[:i] + word[i + 1 :]


# Stays here because it needs i_digit_double and i_digit_drop at import.
ID_DAMAGES = {  # colint: ignore[STY-004]
    "digit_drop": i_digit_drop,
    "digit_swap": i_digit_swap,
    "digit_double": i_digit_double,
    "digit_sub": i_digit_sub,
    "letter_swap": i_letter_swap,
    "letter_drop": i_letter_drop,
}


# --------------------------------------------------------------------------- scramble (pig latin)


def pig_latin(word: str) -> str:
    """play -> ayplay, open -> openway, don't -> on'tday. Case pattern is kept."""
    low = word.lower()
    match = re.match(r"[^aeiou]*", low)

    if match is None:
        raise ValueError("The typo text does not match the expected pattern.")

    cluster = match.group(0)

    if cluster == "":
        out = low + "way"
    elif cluster == low:
        out = low + "ay"
    else:
        out = low[len(cluster) :] + cluster + "ay"

    return _match_case(word, out)


def _bounded(text: str, a: int, b: int) -> bool:
    def isw(ch: str) -> bool:
        return ch.isalnum() or ch in "_'"

    if a > 0 and isw(text[a - 1]) and isw(text[a]):
        return False

    return not (b < len(text) and isw(text[b]) and isw(text[b - 1]))


def _bounded_spans(text: str, e: str) -> list[tuple[int, int]]:
    """Find every place `e` appears in `text` on its own boundaries."""
    found, start = [], 0

    while True:
        i = text.find(e, start)

        if i < 0:
            break

        if _bounded(text, i, i + len(e)):
            found.append((i, i + len(e)))

        start = i + 1

    return found


def align(text: str, expected: list[str] | None) -> list[tuple[int, int]] | None:
    """Char span of each expected intent inside text, or None if it cannot be placed reliably."""
    if expected is None:  # colint: ignore[API-006] - empty is not None
        return []

    occurrences = []

    for e in expected:
        if not e:
            return None

        found = _bounded_spans(text, e)

        if not found:
            return None

        occurrences.append(found)

    solutions: list[list[tuple[int, int]]] = []

    def walk(k: int, cursor: int, acc: list[tuple[int, int]]) -> None:
        if len(solutions) > 1:
            return

        if k == len(occurrences):
            solutions.append(list(acc))

            return

        for a, b in occurrences[k]:
            if a >= cursor:
                acc.append((a, b))
                walk(k + 1, b, acc)
                acc.pop()

    walk(0, 0, [])

    if not solutions:
        return None

    if len(solutions) > 1 and _TAKEBACK.search(text):
        return None  # a retracted clause repeats a kept one: which is which is a guess

    return solutions[0]


def parse(case: Case) -> Doc | None:
    text = case.text

    if not text.strip():
        return None

    spans = align(text, case.expected)

    if spans is None:
        return None

    owner = [-1] * len(text)

    for k, (a, b) in enumerate(spans):
        for c in range(a, b):
            owner[c] = k

    pieces: list[Piece] = []

    def add_gap(a: int, b: int) -> None:
        c = a

        while c < b:
            d = c

            while d < b and owner[d] == owner[c]:
                d += 1

            pieces.append(Piece(text[c:d], False, owner[c]))
            c = d

    pos = 0

    for m in _TOKEN.finditer(text):
        add_gap(pos, m.start())
        o = owner[m.start()]

        if any(owner[c] != o for c in range(m.start(), m.end())):
            return None

        pieces.append(Piece(m.group(), True, o))
        pos = m.end()

    add_gap(pos, len(text))

    if not any(p.word for p in pieces):
        return None

    if pieces[0].word or pieces[0].owner != -1:
        pieces.insert(0, Piece("", False, -1))

    if pieces[-1].word or pieces[-1].owner != -1:
        pieces.append(Piece("", False, -1))

    _mark_protected(pieces)

    return Doc(case, pieces, len(spans))


def _mark_protected(pieces: list[Piece]) -> None:
    words = [(k, p) for k, p in enumerate(pieces) if p.word]
    letters = [p for _, p in words if _ALPHA.fullmatch(p.text) and len(p.text) >= 2]
    shouting = bool(letters) and sum(p.text.isupper() for p in letters) / len(letters) >= 0.5

    for _, p in words:
        t = p.text

        if t.isdigit():
            p.protected = True  # list marker or bare number
        elif (
            _ID_LIKE.fullmatch(t)
            or "_" in t
            or any(ch.isdigit() for ch in t)
            or (t.isupper() and len(t) >= 3 and not shouting)
        ):
            p.protected = p.ident = True

    for (k1, p1), (k2, p2) in itertools.pairwise(words):
        if (
            k2 == k1 + 2
            and pieces[k1 + 1].text.strip() == ""
            and "\n" not in pieces[k1 + 1].text
            and (p1.text.lower(), p2.text.lower()) in _PHRASES
        ):
            p1.protected = p2.protected = True

    for _, p in words:
        p.alpha = not p.protected and bool(_ALPHA.fullmatch(p.text))


# API-002: parse the identifier format in one place for every caller.
def level_of(case_id: str) -> str:  # colint: ignore[API-002]
    """Level of a generated variant ('' for a clean case). Ids look like '<orig>~<level>~<n>'."""
    parts = case_id.split("~")

    return parts[1] if len(parts) >= 3 else ""


# --------------------------------------------------------------------------- applying damage


def _weighted_order(items: list[tuple[str, float]], rng: random.Random) -> list[str]:
    keyed = sorted(((rng.random() ** (1.0 / w), name) for name, w in items), reverse=True)

    return [name for _, name in keyed]


def _damage_words(
    doc: Doc,
    out: list[str],
    rng: random.Random,
    n: int,
    used: set[int],
    notes: list[str],
    allow_merge: bool = True,
) -> int:
    pieces = doc.pieces
    cands = [k for k, p in enumerate(pieces) if p.alpha and k not in used]
    rng.shuffle(cands)
    done = 0

    for k in cands:
        if done >= n:
            break

        if k in used:
            continue

        p = pieces[k]
        options = [(name, w) for name, (_, w) in WORD_DAMAGES.items()]
        can_merge = (
            allow_merge
            and doc.n_intents
            and p.owner >= 0
            and k + 2 < len(pieces)
            and pieces[k + 1].text == " "
            and pieces[k + 1].owner == p.owner
            and pieces[k + 2].alpha
            and pieces[k + 2].owner == p.owner
            and k + 2 not in used
        )

        if can_merge:
            options.append(("merge", MERGE_WEIGHT))

        for name in _weighted_order(options, rng):
            if name == "merge":
                a, b = p.text, pieces[k + 2].text

                if rejected(a + " " + b, a + b):
                    continue

                out[k], out[k + 1], out[k + 2] = a + b, "", ""
                used.update((k, k + 2))
                notes.append(f"merge {a}+{b}")
            else:
                new = WORD_DAMAGES[name][0](p.text, rng)

                if new is None or new == p.text or rejected(p.text, new):
                    continue

                out[k] = new
                used.add(k)
                notes.append(f"{name} {p.text}>{new}")

            done += 1

            break

    return done


def _punct_gap_ok(pieces: list[Piece], k: int) -> bool:
    p = pieces[k]

    if p.word or p.owner != -1 or not any(c in PUNCT for c in p.text):
        return False

    if any(c in p.text for c in "\n-*()\"'"):
        return False

    # Keep list markers such as "1." intact.
    return not (k > 0 and pieces[k - 1].word and pieces[k - 1].text.isdigit())


def _starts_with_marker(text: str) -> bool:
    s = text.lstrip()

    return bool(s) and (s[0].isdigit() or s[0] in "-*")


def _damage_punct(doc: Doc, out: list[str], rng: random.Random, n: int, notes: list[str]) -> int:
    pieces = doc.pieces
    last = len(pieces) - 1
    items = []

    for k in range(len(pieces)):
        if _punct_gap_ok(pieces, k):
            items.append((str(k), 3.0))
        elif k == last or (k == 0 and not _starts_with_marker(doc.case.text)):
            items.append((str(k), 0.25 if k == 0 else 1.0))  # a leading stray mark is rare

    done = 0

    for key in _weighted_order(items, rng):
        if done >= n:
            break

        k = int(key)
        ops = []

        if _punct_gap_ok(pieces, k):
            ops += [(name, w) for name, (_, w) in PUNCT_DAMAGES.items()]

        if k == 0 and not _starts_with_marker(doc.case.text):
            ops.append(("stray_lead", 0.25))

        if k == last:
            ops.append(("stray_trail", 1.0))

        for name in _weighted_order(ops, rng):
            fn = PUNCT_DAMAGES[name][0] if name in PUNCT_DAMAGES else STRAY_DAMAGES[name]
            new = fn(out[k], rng)

            if new is None or new == out[k]:
                continue

            notes.append(f"punct:{name}")
            out[k] = new
            done += 1

            break

    return done


def _assemble(doc: Doc, out: list[str]) -> tuple[str, list[str] | None]:
    text = "".join(out)

    if doc.case.expected is None:
        return text, None

    expected = [
        "".join(o for o, p in zip(out, doc.pieces, strict=False) if p.owner == i)
        for i in range(doc.n_intents)
    ]

    return text, expected


def _in_order(text: str, expected: list[str] | None) -> bool:
    if expected is None:  # colint: ignore[API-006] - empty is not None
        return True

    pos = 0

    for e in expected:
        j = text.find(e, pos)

        if j < 0 or not e.strip():
            return False

        pos = j + len(e)

    return True


def _damage(doc: Doc, level: str, rng: random.Random) -> tuple[str, list[str] | None, str] | None:
    pieces = doc.pieces
    out = [p.text for p in pieces]
    notes: list[str] = []
    n_words = sum(1 for p in pieces if p.word and re.search("[A-Za-z]", p.text))

    if level == "light":
        want_w, want_p = 1, 0
    elif level == "medium":
        want_w, want_p = max(1, round(n_words / 4)), 1
    elif level == "heavy":
        want_w, want_p = max(1, round(n_words / 2)), 2
    elif level == "punct":
        want_w, want_p = 0, rng.choice((1, 2, 3))
    else:
        raise ValueError(level)

    got_w = _damage_words(doc, out, rng, want_w, set(), notes) if want_w else 0
    got_p = _damage_punct(doc, out, rng, want_p, notes) if want_p else 0

    if level == "light" and got_w != 1:
        return None

    if level == "punct" and got_p == 0:
        return None

    if got_w + got_p == 0:
        return None

    text, expected = _assemble(doc, out)

    if not _in_order(text, expected):
        return None

    return text, expected, f"{level}: " + "; ".join(notes)


def _allocate(per_case: int, levels: tuple[str, ...]) -> list[tuple[str, int]]:
    total = sum(LEVEL_WEIGHTS[lv] for lv in levels)
    raw = {lv: per_case * LEVEL_WEIGHTS[lv] / total for lv in levels}
    base = {lv: int(x) for lv, x in raw.items()}
    rest = per_case - sum(base.values())

    for lv in sorted(levels, key=lambda lv: (-(raw[lv] - int(raw[lv])), lv))[:rest]:
        base[lv] += 1

    return [(lv, base[lv]) for lv in levels]


def make_variants(
    cases: list[Case], seed: int, per_case: int = 10, levels: tuple[str, ...] = LEVELS
) -> list[Case]:
    """Typo variants of every case that can be damaged reliably.

    Ids are `<orig id>~<level>~<n>`; `note` names the damages applied. Identical texts are
    dropped, so short cases may yield fewer than `per_case` variants.
    """
    result: list[Case] = []

    for case in cases:
        doc = parse(case)

        if doc is None:
            continue

        seen = {case.text}

        for level, count in _allocate(per_case, levels):
            made = 0

            for attempt in range(count * 8):
                if made >= count:
                    break

                rng = random.Random(f"{seed}|{case.id}|{level}|{attempt}")
                got = _damage(doc, level, rng)

                if got is None or got[0] in seen:
                    continue

                seen.add(got[0])
                text, expected, note = got
                result.append(Case(f"{case.id}~{level}~{made}", case.tier, text, expected, note))
                made += 1

    return result


# --------------------------------------------------------------------------- identifier typos


def make_id_typos(cases: list[Case], seed: int, per_case: int = 1) -> list[Case]:
    """Damage exactly one identifier per variant; every other word stays clean.

    The expected output keeps the typo verbatim (the user typed it).
    """
    result: list[Case] = []

    for case in cases:
        doc = parse(case)

        if doc is None:
            continue

        pieces = doc.pieces
        targets = [k for k, p in enumerate(pieces) if p.ident]

        if not targets:
            continue

        existing = {p.text for p in pieces if p.word}
        seen = {case.text}
        made = 0

        for attempt in range(per_case * 12):
            if made >= per_case:
                break

            rng = random.Random(f"{seed}|{case.id}|id|{attempt}")
            k = rng.choice(targets)
            word = pieces[k].text
            segments = [(m.start(), m.end()) for m in re.finditer(r"[^_]+", word)]
            a, b = rng.choice(segments)
            names = sorted(ID_DAMAGES)
            rng.shuffle(names)
            new = None

            for name in names:
                part = ID_DAMAGES[name](word[a:b], rng)

                if part is not None and part != word[a:b]:
                    cand = word[:a] + part + word[b:]

                    if cand not in existing and cand.lower() not in {e.lower() for e in existing}:
                        new = cand

                        break

            if new is None:
                continue

            out = [p.text for p in pieces]
            out[k] = new
            text, expected = _assemble(doc, out)

            if text in seen or not _in_order(text, expected):
                continue

            seen.add(text)
            result.append(
                Case(f"{case.id}~id~{made}", case.tier, text, expected, f"id: {name} {word}>{new}")
            )
            made += 1

    return result


def _strip_punct(gap: str) -> str:
    return re.sub(r" {2,}", " ", re.sub(r"[,;.!?]+", " ", gap))


def _scramble(doc: Doc, level: str) -> tuple[str, list[str] | None]:
    """Damage one parsed case at `level` and reassemble its text and intents."""
    # wanna-split: ignore[WS201] # the helper is already just this rewrite
    out = []

    for k, p in enumerate(doc.pieces):
        t = p.text

        if p.word and p.alpha:
            if level == "flat":
                t = t.lower()
            elif not (level == "scramble_keep_joiners" and _norm(t) in JOINER_KEEP):
                t = pig_latin(t)
        elif (
            not p.word and level != "scramble_keep_joiners" and _punct_gap_ok(doc.pieces, k)
        ):
            t = _strip_punct(t)

        out.append(t)

    if level != "scramble_keep_joiners":
        # a trailing/leading stripped separator must not leave dangling spaces on the
        # text edges
        out[0], out[-1] = out[0].lstrip(), out[-1].rstrip()

    text, expected = _assemble(doc, out)

    return text, expected


def make_scrambles(cases: list[Case], levels: tuple[str, ...] = SCRAMBLE_LEVELS) -> list[Case]:
    """Stress variants, one per case and level (no randomness).

    scramble_keep_joiners: pig latin on every damageable word except joiner words; punctuation kept.
    scramble_all: pig latin on every damageable word including joiners; punctuation removed.
    flat: lowercase and no punctuation, words otherwise intact.
    """
    result: list[Case] = []

    for case in cases:
        doc = parse(case)

        if doc is None:
            continue

        for level in levels:
            text, expected = _scramble(doc, level)

            if text == case.text or not _in_order(text, expected):
                continue

            result.append(Case(f"{case.id}~{level}~0", case.tier, text, expected, level))

    return result


# --------------------------------------------------------------------------- simplification
# gold carry-over
#
# A typo variant of an intent keeps the clean gold verb (the intended word, "paly it" -> play),
# and takes object and value words from the same damaged pieces the variant used. Identifiers
# are never damaged in the main sets, so ids carry over unchanged. Cases the damage makes
# ambiguous are skipped rather than guessed: a missing space that merges the verb with the object
# ("openshot sh0010"), or merges a kept word with a dropped one ("theshot").


def _replay_damage(
    doc: Doc, level: str, rng: random.Random
) -> tuple[tuple[str, list[str] | None, str] | None, list[str] | None]:
    """Run _damage again and also return the damaged piece list it assembled (None if it gave
    up)."""
    global _assemble
    real = _assemble
    seen: list[list[str]] = []

    def spy(doc: Doc, out: list[str]) -> tuple[str, list[str] | None]:
        seen.append(list(out))

        return real(doc, out)

    _assemble = spy

    try:
        got = _damage(doc, level, rng)
    finally:
        _assemble = real

    return got, (seen[0] if seen else None)


def _carry_intent(doc: Doc, out: list[str], k: int, simple: Simple) -> Simple | None:
    """The Simple record for the damaged form of expected intent k, or None when not reliable."""
    idx = [i for i, p in enumerate(doc.pieces) if p.word and p.owner == k]
    low = [doc.pieces[i].text.lower() for i in idx]
    roles: dict[int, str] = {}
    pos = 0

    for role, text in (("verb", simple.verb), ("obj", simple.object), ("val", simple.value)):
        for w in _TOKEN.findall(text):
            while pos < len(idx) and low[pos] != w.lower():
                pos += 1

            if pos == len(idx):
                return None

            roles[idx[pos]] = role
            pos += 1

    id_cores = {t for i in simple.ids for t in _TOKEN.findall(i)}

    for i in idx:
        damaged = out[i] != doc.pieces[i].text

        if not damaged:
            continue

        if doc.pieces[i].text in id_cores:
            return None

        if (
            out[i]
            and i + 2 < len(doc.pieces)
            and out[i + 1] == ""
            and out[i + 2] == ""
            and roles.get(i) != roles.get(i + 2)
        ):
            return None  # a merge across roles (openshot, theshot)

    words: dict[str, list[str]] = {"obj": [], "val": []}

    for role, text in (("obj", simple.object), ("val", simple.value)):
        pieces = [i for i in idx if roles.get(i) == role]
        given = text.split(" ") if text else []

        if len(pieces) != len(given):
            return None

        for i, word in zip(pieces, given, strict=False):
            if doc.pieces[i].text in id_cores:
                words[role].append(word)
            elif out[i]:
                words[role].append(out[i].lower())

    return Simple(simple.verb, " ".join(words["obj"]), " ".join(words["val"]), simple.ids)


def carry_simple_gold(  # colint: ignore[API-002] - each case is looked up separately
    originals: list[Case], variants: list[Case], seed: int, gold: dict[str, Simple]
) -> list[tuple[str, Simple]]:
    """(damaged intent text, Simple) for every intent of every variant whose gold can be carried
    over.

    `variants` must be make_variants(originals, seed). Each variant is replayed (same seeds) to
    recover which pieces were damaged and how. Duplicate pairs are dropped; order is stable.
    """
    by_id = {c.id: c for c in originals}
    docs: dict[str, Doc | None] = {}
    pairs: list[tuple[str, Simple]] = []
    seen: set[tuple[str, Simple]] = set()

    for v in variants:
        if v.expected is None:
            continue

        orig = by_id[v.id.split("~")[0]]

        if orig.id not in docs:
            docs[orig.id] = parse(orig)

        doc = docs[orig.id]

        if doc is None or orig.expected is None:
            continue

        level, out = level_of(v.id), None

        for attempt in range(200):
            got, pieces = _replay_damage(
                doc, level, random.Random(f"{seed}|{orig.id}|{level}|{attempt}")
            )

            if got is not None and got[0] == v.text and got[1] == v.expected:
                out = pieces

                break

        if out is None:
            continue

        for k, clean in enumerate(orig.expected):
            simple = gold.get(clean)

            if simple is None:
                continue

            carried = _carry_intent(doc, out, k, simple)

            if carried is None:
                continue

            pair = (v.expected[k], carried)

            if pair not in seen:
                seen.add(pair)
                pairs.append(pair)

    return pairs


def __getattr__(name: str) -> list[tuple[str, Simple]]:
    """Lazy SIMPLE_TYPO_DEV / SIMPLE_TYPO_HOLDOUT (they need cases_typos, which imports this
    module)."""
    if name in ("SIMPLE_TYPO_DEV", "SIMPLE_TYPO_HOLDOUT"):
        if name not in _SIMPLE_CACHE:
            # NOTE: `cases_typos` imports `typos` and the held-out cases, so it is loaded on demand.
            from . import cases_typos
            from .cases_holdout import HOLDOUT
            from .simplify_gold_holdout import HOLDOUT_GOLD

            if name == "SIMPLE_TYPO_DEV":
                _SIMPLE_CACHE[name] = carry_simple_gold(CASES, cases_typos.TYPO_DEV, 1, GOLD)
            else:
                _SIMPLE_CACHE[name] = carry_simple_gold(
                    HOLDOUT, cases_typos.TYPO_HOLDOUT, 2, {**GOLD, **HOLDOUT_GOLD}
                )

        return _SIMPLE_CACHE[name]

    raise AttributeError(name)
