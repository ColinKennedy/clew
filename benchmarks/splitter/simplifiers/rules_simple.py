"""Rule-based simplifier: verb, object, value, ids with no models (stdlib only).

Pipeline: tokenize -> skip filler before the verb -> fuzzy-correct the first word against a verb
list (Damerau-Levenshtein, cheaper QWERTY-neighbor substitutions) -> base form -> attach particle
("look at") -> object cleanup (articles, "me", "again", "for me") -> optional "to"/"as" value split
-> identifiers. An unknown first word is kept as typed (never replaced by another word).
See "Simplification contract" in README.md.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from functools import lru_cache

from ..simplify_gold_builders import (
    Simplified,
)

# --- keyboard-aware edit distance -------------------------------------------------------------

_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
_NEIGHBORS: dict[str, set[str]] = {}

for _r, _row in enumerate(_ROWS):
    for _c, _ch in enumerate(_row):
        near = _NEIGHBORS.setdefault(_ch, set())

        for dr in (-1, 0, 1):
            rr = _r + dr

            if 0 <= rr < len(_ROWS):
                for dc in (-1, 0, 1):
                    if dr == 0 and dc == 0:
                        continue

                    cc = _c + dc

                    # rows are staggered: row below is shifted right by about half a key
                    if 0 <= cc < len(_ROWS[rr]):
                        near.add(_ROWS[rr][cc])
        # the staggered offset: keys above-left/above-right and below-left/below-right

NEAR_SUB = 0.6

# --- vocabulary --------------------------------------------------------------------------------

_VERB_LIST = [
    "open",
    "play",
    "select",
    "choose",
    "pick",
    "read",
    "check",
    "show",
    "display",
    "print",
    "set",
    "change",
    "look",
    "add",
    "submit",
    "start",
    "stop",
    "pause",
    "close",
    "go",
    "find",
    "search",
    "mark",
    "move",
    "rename",
    "delete",
    "remove",
    "create",
    "make",
    "save",
    "export",
    "import",
    "archive",
    "restore",
    "sort",
    "filter",
    "flag",
    "approve",
    "reject",
    "compare",
    "copy",
    "paste",
    "duplicate",
    "hide",
    "expand",
    "collapse",
    "pin",
    "unpin",
    "dock",
    "undock",
    "undo",
    "redo",
    "refresh",
    "reload",
    "review",
    "view",
    "see",
    "get",
    "list",
    "update",
    "assign",
    "unassign",
    "rerun",
    "retry",
    "cancel",
    "finish",
    "resume",
    "skip",
    "jump",
    "scroll",
    "zoom",
    "drag",
    "drop",
    "clear",
    "reset",
    "load",
    "toggle",
    "enable",
    "disable",
    "switch",
    "focus",
    "highlight",
    "attach",
    "upload",
    "download",
    "send",
    "share",
    "tag",
    "label",
    "describe",
    "explain",
    "summarize",
    "count",
    "fetch",
    "pull",
    "push",
    "put",
    "take",
    "hold",
    "continue",
    "tell",
    "give",
    "bring",
    "run",
    "launch",
    "begin",
    "end",
    "monitor",
    "watch",
    "navigate",
    "return",
    "render",
    "preview",
    "insert",
    "append",
    "write",
    "edit",
    "modify",
    "replace",
    "merge",
    "split",
    "rate",
    "comment",
    "note",
    "notify",
    "ask",
    "say",
    "name",
    "build",
    "generate",
    "publish",
    "deliver",
    "lock",
    "unlock",
    "mute",
    "unmute",
    "rewind",
    "forward",
    "stack",
    "reorder",
    "arrange",
    "resize",
    "minimize",
    "maximize",
    "open",
]
VERBS = tuple(dict.fromkeys(_VERB_LIST))
VERB_SET = frozenset(VERBS)

# words that must never be "corrected" into a verb when they start an intent
PROTECT = frozenset(
    [
        "shot",
        "shots",
        "task",
        "tasks",
        "note",
        "notes",
        "version",
        "versions",
        "job",
        "jobs",
        "list",
        "lists",
        "status",
        "project",
        "projects",
        "sequence",
        "sequences",
        "take",
        "takes",
        "trailer",
        "frame",
        "details",
        "detail",
        "description",
        "sheet",
        "monitor",
        "what's",
        "whats",
        "what",
        "which",
        "who",
        "when",
        "where",
        "how",
        "why",
        "is",
        "are",
        "does",
        "do",
        "did",
        "can",
        "could",
        "would",
        "will",
        "the",
        "a",
        "an",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "my",
        "there",
        "here",
        "shotlist",
        "tasklist",
    ]
)

IRREGULAR = {
    "went": "go",
    "gone": "go",
    "ran": "run",
    "made": "make",
    "chose": "choose",
    "chosen": "choose",
    "shown": "show",
    "saw": "see",
    "seen": "see",
    "got": "get",
    "gave": "give",
    "given": "give",
    "took": "take",
    "taken": "take",
    "sent": "send",
    "wrote": "write",
    "written": "write",
    "began": "begin",
    "begun": "begin",
    "held": "hold",
    "told": "tell",
    "brought": "bring",
    "put": "put",
    "set": "set",
    "read": "read",
    "cut": "cut",
}

# tiny-word typos, explicit (words of 3 letters or fewer are never fuzzy-matched otherwise)
TINY_VERB_TYPOS = {
    "oen": "open",
    "pne": "open",
    "pic": "pick",
    "pik": "pick",
    "pay": "play",
    "plya": "play",
    "rad": "read",
    "red": "read",
    "rea": "read",
    "ead": "read",
    "reaf": "read",
    "pla": "play",
    "ply": "play",
    "lay": "play",
    "ope": "open",
    "opn": "open",
    "pen": "open",
    "sho": "show",
    "shw": "show",
    "ad": "add",
    "ads": "add",
    "ste": "set",
    "est": "set",
    "sey": "set",
    "swt": "set",
    "dat": "set",
    "aet": "set",
    "gi": "go",
    "og": "go",
    "fo": "go",
    "ho": "go",
}

PARTICLES = {
    "look": ("at",),
    "bring": ("up",),
    "pull": ("up",),
    "go": ("to",),
    "jump": ("to",),
    "switch": ("to",),
    "navigate": ("to",),
    "zoom": ("in", "out"),
    "turn": ("on", "off"),
    "scroll": ("to", "down", "up"),
}

SPLIT_VERBS = frozenset(
    ["set", "change", "mark", "move", "rename", "assign", "update", "switch", "label", "tag"]
)
SPLIT_WORDS = ("to", "as")
INDIRECT_ME = frozenset({"me", "us"})

ARTICLES = ("the", "a", "an", "this", "that", "my", "its", "your", "our", "their", "these", "those")
FUZZY_ARTICLES = ("the", "this", "that", "its")

REAL_SHORT = frozenset(
    [
        "is",
        "at",
        "it",
        "us",
        "an",
        "if",
        "in",
        "on",
        "or",
        "so",
        "no",
        "do",
        "go",
        "up",
        "be",
        "by",
        "me",
        "my",
        "we",
        "he",
        "of",
        "ox",
        "ad",
        "am",
        "a",
        "i",
        "the",
        "and",
        "for",
        "are",
        "was",
        "has",
        "had",
        "can",
        "not",
        "but",
        "you",
        "yes",
        "out",
        "off",
        "all",
        "any",
        "few",
        "new",
        "old",
        "now",
        "one",
        "two",
    ]
)

DOMAIN_WORDS = (
    frozenset(
        [
            "shot",
            "shots",
            "task",
            "tasks",
            "note",
            "notes",
            "version",
            "versions",
            "job",
            "jobs",
            "list",
            "status",
            "project",
            "projects",
            "sequence",
            "sequences",
            "take",
            "takes",
            "trailer",
            "frame",
            "range",
            "description",
            "details",
            "detail",
            "contact",
            "sheet",
            "monitor",
            "latest",
            "newest",
            "previous",
            "next",
            "first",
            "last",
            "selected",
            "simulated",
            "failed",
            "failing",
            "review",
            "preview",
            "lighting",
            "animation",
            "framing",
            "pending",
            "progress",
            "approved",
            "done",
            "failure",
            "pass",
            "passed",
            "fail",
            "the",
            "and",
            "for",
            "with",
            "from",
            "this",
            "that",
            "its",
            "again",
            "please",
            "about",
            "into",
            "onto",
            "all",
            "every",
            "each",
            "user",
            "users",
            "assignment",
            "assignments",
            "data",
            "panel",
            "panels",
            "widget",
            "widgets",
            "dock",
            "chat",
            "selection",
            "current",
            "open",
            "play",
            "version's",
            "shot's",
            "name",
            "names",
            "title",
            "tab",
            "tabs",
        ]
    )
    | VERB_SET
)

_PARTICLE_FORMS: dict[str, str] = {}

_SPLIT_FORMS: dict[str, str] = {}

# --- tokens ------------------------------------------------------------------------------------

_TOKEN = re.compile(r"\"[^\"]*\"|\u201c[^\u201d]*\u201d|(?<!\w)'[^']+'(?!\w)|\S+")
_EDGE = ".,;:!?()[]"
_CODE = re.compile(r"^[A-Za-z]{1,4}\d{2,}$")
_NAME = re.compile(r"^[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+$")
_UPPER = re.compile(r"^[A-Z]{3,}[0-9]*$")

_FILLER_SINGLE = (
    "please",
    "kindly",
    "actually",
    "just",
    "now",
    "okay",
    "hey",
    "then",
    "also",
    "so",
    "well",
    "um",
    "uh",
    "ok",
    "pls",
    "plz",
)
_FILLER_MODAL = ("can", "could", "would", "will")
_YOU = {"you", "u", "yuo", "oyu", "yo"}


def _sub_cost(a: str, b: str) -> float:
    if a == b:
        return 0.0

    return NEAR_SUB if b in _NEIGHBORS.get(a, ()) else 1.0


@lru_cache(maxsize=65536)
def distance(a: str, b: str) -> float:
    """Damerau-Levenshtein with cheaper QWERTY-neighbor substitutions.

    An adjacent transposition costs 1.
    """
    la, lb = len(a), len(b)
    d = [[0.0] * (lb + 1) for _ in range(la + 1)]

    for i in range(la + 1):
        d[i][0] = float(i)

    for j in range(lb + 1):
        d[0][j] = float(j)

    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            v = min(
                d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + _sub_cost(a[i - 1], b[j - 1])
            )

            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, d[i - 2][j - 2] + 1)

            d[i][j] = v

    return d[la][lb]


def _limit(n: int) -> float:
    """Allowed edit distance by word length.

    Tiny words get 0 (explicit tables), 3 letters 1, 4-5 letters 1, 6+ letters 2.
    """
    if n <= 2:
        return 0.0

    if n == 3:
        return 0.7  # neighbor substitution only; other 3-letter typos go through the explicit table

    if n <= 5:
        return 1.0

    return 2.0


def _closest(word: str, candidates: Collection[str], lim: float) -> str | None:
    """Find the cheapest candidate of similar length within `lim`."""
    best, best_cost = None, lim + 0.001

    for c in candidates:
        if abs(len(c) - len(word)) > 1 or (len(word) == 3 and len(c) != 3):
            continue

        cost = distance(word, c)

        if cost < best_cost - 1e-9:
            best, best_cost = c, cost

    return best


def best_match(
    word: str, candidates: Collection[str], protect: Collection[str] = frozenset()
) -> str | None:
    """Closest candidate within the length-based limit; ties go to the earlier candidate."""
    if word in candidates:
        return word

    if word in protect:
        return None

    lim = _limit(len(word))

    if lim == 0:
        return None

    return _closest(word, candidates, lim)


def _keyboard_variants(word: str) -> set[str]:
    """Generate neighbor substitutions, doubled letters and the two-letter swap."""
    out: set[str] = set()

    for i, ch in enumerate(word):
        for n in _NEIGHBORS.get(ch, ()):
            out.add(word[:i] + n + word[i + 1 :])

        out.add(word[: i + 1] + ch + word[i + 1 :])

    return out


def _variants(word: str) -> set[str]:
    """Typo variants of a tiny word: neighbor substitutions, transposition, doubled letter."""
    out = _keyboard_variants(word)

    if len(word) == 2:
        out.add(word[::-1])

    return {v for v in out if v not in REAL_SHORT and v != word}


# Stays here because it needs _variants at import.
for _ps in PARTICLES.values():  # colint: ignore[STY-004]
    for _p in _ps:
        _PARTICLE_FORMS[_p] = _p

        for _v in _variants(_p):
            _PARTICLE_FORMS.setdefault(_v, _p)

# Stays here because it needs _variants at import.
for _p in SPLIT_WORDS:  # colint: ignore[STY-004]
    _SPLIT_FORMS[_p] = _p

    for _v in _variants(_p):
        _SPLIT_FORMS.setdefault(_v, _p)

# Stays here because it needs _SPLIT_FORMS at import.
_TO_FORMS = {k for k, v in _SPLIT_FORMS.items() if v == "to"}  # colint: ignore[STY-004]

# --- verb --------------------------------------------------------------------------------------

# Stays here because it needs PARTICLES at import.
_MERGED = {v + p: f"{v} {p}" for v, ps in PARTICLES.items() for p in ps}  # colint: ignore[STY-004]


def _is_quoted(tok: str) -> bool:
    return len(tok) >= 2 and (
        (tok[0] == '"' and tok[-1] == '"')
        or (tok[0] == "\u201c" and tok[-1] == "\u201d")
        or (tok[0] == "'" and tok[-1] == "'")
    )


def _core(tok: str) -> str:
    return tok if _is_quoted(tok) else tok.strip(_EDGE)


def _near_vocab(low: str) -> bool:
    if low in DOMAIN_WORDS or low in REAL_SHORT:
        return True

    if len(low) >= 4:
        for w in DOMAIN_WORDS:
            if abs(len(w) - len(low)) <= 1 and distance(low, w) <= _limit(len(low)):
                return True

    return False


def _flag_ids(caps_sentence: bool, cores: list[str], low: list[str]) -> list[bool]:
    """Decide for each token whether it is an identifier."""
    flags: list[bool] = []

    for i, c in enumerate(cores):
        if _is_quoted(c) or _CODE.match(c) or _NAME.match(c):
            flags.append(True)

            continue

        is_id = False

        if _UPPER.match(c) and not caps_sentence:
            after_project = i > 0 and best_match(low[i - 1], ("project", "projects")) is not None
            is_id = after_project or not _near_vocab(c.lower())
        elif (
            not caps_sentence
            and i > 0
            and c.isupper()
            and len(c) >= 2
            and c.isalpha()
            and best_match(low[i - 1], ("project",)) is not None
        ):
            is_id = True

        flags.append(is_id)

    return flags


def _find_ids(cores: list[str], low: list[str]) -> list[bool]:
    letters = [c for c in cores if c.isalpha() and len(c) >= 2]
    caps_sentence = bool(letters) and all(c.isupper() for c in letters)

    return _flag_ids(caps_sentence, cores, low)


def _stems(w: str) -> list[str]:
    out = []

    if w.endswith("ing") and len(w) > 4:
        s = w[:-3]
        out += [s, s + "e"]

        if len(s) > 2 and s[-1] == s[-2]:
            out.append(s[:-1])

    if w.endswith("ied") and len(w) > 4:
        out.append(w[:-3] + "y")

    if w.endswith("ed") and len(w) > 3:
        s = w[:-2]
        out += [s, s + "e"]

        if len(s) > 2 and s[-1] == s[-2]:
            out.append(s[:-1])

    if w.endswith("ies") and len(w) > 4:
        out.append(w[:-3] + "y")

    if w.endswith("es") and len(w) > 3:
        out.append(w[:-2])

    if w.endswith("s") and len(w) > 2:
        out.append(w[:-1])

    return out


def base_verb(word: str) -> str | None:
    """Verb list entry for a (possibly inflected, possibly misspelled) word, or None."""
    if word in VERB_SET:
        return word

    if word in IRREGULAR:
        return IRREGULAR[word]

    for s in _stems(word):
        if s in VERB_SET:
            return s

    if word in TINY_VERB_TYPOS:
        return TINY_VERB_TYPOS[word]

    if word in PROTECT:
        return None

    m = best_match(word, VERBS)
    merged = best_match(word, tuple(_MERGED)) if len(word) >= 6 else None

    if merged and (m is None or distance(word, merged) < distance(word, m)):
        return _MERGED[merged]

    if m is None and len(word) == 3 and word not in REAL_SHORT:
        # a vowel dropped from a 4-letter verb ("pck", "flg", "lok", "sow"): single deletion only
        for v in VERBS:
            if len(v) == 4 and any(v[:k] + v[k + 1 :] == word for k in range(4)):
                return v

    if m:
        return m

    for s in _stems(word):
        if len(s) >= 4:
            m = best_match(s, VERBS)

            if m:
                return m

    return None


def _word_is(word: str, target: str) -> bool:
    return word == target or best_match(word, (target,)) is not None


def _skip_filler(low: list[str]) -> int:
    i = 0

    while i < len(low):
        w = low[i]

        if w in ("i", "we", "i'd", "i'll", "id", "we'd", "i'm", "im") or (
            len(w) > 5
            and w[0] == "i"
            and any(_word_is(w[1:], f) for f in ("actually", "really", "just"))
        ):
            for j in range(i + 1, min(len(low), i + 7)):
                if (low[j] in _TO_FORMS or low[j] == "to") and j + 1 < len(low):
                    i = j + 1

                    break
            else:
                return i

            continue

        if w in _FILLER_SINGLE or (
            len(w) >= 5 and any(_word_is(w, f) for f in ("please", "kindly", "actually"))
        ):
            i += 1

            continue

        if w in ("let's", "lets", "lets'", "let") and i + 1 < len(low):
            i += 1

            if low[i] in ("us", "me"):
                i += 1

            continue

        modal = w in _FILLER_MODAL or (
            len(w) >= 5 and any(_word_is(w, m) for m in ("could", "would"))
        )

        if modal and i + 1 < len(low) and low[i + 1] in _YOU:
            i += 2

            if i < len(low) and _word_is(low[i], "please"):
                i += 1

            continue

        break

    return i


# --- main --------------------------------------------------------------------------------------


def _is_article(w: str) -> bool:
    if w in ARTICLES:
        return True

    if len(w) < 3 or w in VERB_SET or w in PROTECT:
        return False

    for art in FUZZY_ARTICLES:
        cost = distance(w, art)

        if cost <= 1.0 and (len(w) == len(art) or (abs(len(w) - len(art)) == 1 and w[0] == art[0])):
            return True

    return False


def _strip_trailing(words: list[str]) -> list[str]:
    while words and words[-1] in ("please", "thanks", "now", "again", "thx"):
        words = words[:-1]

    return words


def _clean_object(words: list[str]) -> list[str]:
    """words: lowercased cores (ids already restored by caller through index)."""
    return words


def _read_verb(idflag: list[bool], low: list[str], i: int) -> tuple[str, int]:
    """Read the verb at `i`, joining split words and particles.

    Returns the verb and the index of the first token after it.
    """
    # verb (with optional split-word join: "op en")
    # wanna-split: ignore[WS213]  # the helper is already this verb reading
    first = low[i]
    verb = None if idflag[i] else base_verb(first.strip("'"))
    used = 1

    if verb is None and i + 1 < len(low) and not idflag[i] and not idflag[i + 1]:
        joined = base_verb(first + low[i + 1])

        if joined and first not in PROTECT and (first not in VERB_SET):
            verb, used = joined, 2

    if verb is None:
        verb = first
    elif verb in PARTICLES and i + used < len(low):
        part = _PARTICLE_FORMS.get(low[i + used])

        if part in PARTICLES[verb]:
            verb = f"{verb} {part}"
            used += 1

    j = i + used

    return verb, j


def _object_tokens(idflag: list[bool], low: list[str], start: int) -> list[int]:
    """Index the tokens from `start` without "again", "for me" and an indirect "me"."""
    # wanna-split: ignore[WS201]  # the helper is already this filter
    rest = list(range(start, len(low)))
    # drop "again" and "for me" anywhere
    keep: list[int] = []
    k = 0

    while k < len(rest):
        w = low[rest[k]]

        if not idflag[rest[k]] and (
            w == "again"
            or (
                k == len(rest) - 1
                and k > 0
                and len(w) >= 4
                and best_match(w, ("again",)) == "again"
            )
        ):
            k += 1

            continue

        if w == "for" and k + 1 < len(rest) and low[rest[k + 1]] == "me":
            k += 2

            continue

        keep.append(rest[k])
        k += 1

    rest = keep

    # indirect me
    if rest and low[rest[0]] in INDIRECT_ME:
        rest = rest[1:]
    elif (
        rest
        and low[rest[0]].startswith("me")
        and not idflag[rest[0]]
        and _is_article(low[rest[0]][2:])
    ):
        rest = rest[1:]  # "methe" / "meits": "me" merged with the next article

    return rest


def simplify(intent: str) -> Simplified:
    """Reduce an intent to its verb, object, value and IDs."""
    toks = _TOKEN.findall(intent)

    if not toks:
        return {"verb": "", "object": "", "value": "", "ids": []}

    cores = [_core(t) for t in toks]
    low = [c.lower() for c in cores]
    idflag = _find_ids(cores, low)
    ids = [c for c, f in zip(cores, idflag, strict=False) if f]

    i = _skip_filler(low)

    if i >= len(low):
        i = 0

    verb, j = _read_verb(idflag, low, i)

    # object / value
    rest = _object_tokens(idflag, low, j)

    value_idx: list[int] = []

    if verb.split(" ")[0] in SPLIT_VERBS:
        for pos in range(len(rest) - 1, 0, -1):
            if not idflag[rest[pos]] and _SPLIT_FORMS.get(low[rest[pos]]) and pos < len(rest) - 1:
                value_idx = rest[pos + 1 :]
                rest = rest[:pos]

                break

    def clean(idx: list[int], lead: bool) -> str:
        words = [(cores[x] if idflag[x] else low[x]) for x in idx]
        flags = [idflag[x] for x in idx]
        s = 0

        if lead:
            while s < len(words) and not flags[s] and _is_article(words[s]):
                s += 1

        e = len(words)

        while e > s and not flags[e - 1] and words[e - 1] in ("please", "thanks", "thx"):
            e -= 1

        return " ".join(words[s:e])

    obj = clean(rest, True)
    val = clean(value_idx, False)

    return {"verb": verb, "object": obj, "value": val, "ids": ids}
