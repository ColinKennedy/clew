"""Deterministic rule-based intent splitter (standard library only).

Works on word/punctuation tokens that keep their original offsets, so every intent is
built from the user's own text. See rules_notes.md for the rule families.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_TOKEN = re.compile(r"[A-Za-z0-9_]+(?:['\u2019][A-Za-z]+)*|[^\sA-Za-z0-9_]")

VERBS = frozenset(
    [
        "open",
        "close",
        "choose",
        "pick",
        "select",
        "click",
        "tap",
        "press",
        "play",
        "pause",
        "stop",
        "start",
        "run",
        "launch",
        "watch",
        "view",
        "see",
        "look",
        "show",
        "tell",
        "bring",
        "read",
        "check",
        "inspect",
        "compare",
        "find",
        "search",
        "go",
        "navigate",
        "jump",
        "switch",
        "move",
        "dock",
        "undock",
        "pin",
        "unpin",
        "collapse",
        "expand",
        "hide",
        "reveal",
        "display",
        "list",
        "set",
        "change",
        "update",
        "edit",
        "rename",
        "add",
        "create",
        "make",
        "submit",
        "send",
        "post",
        "save",
        "load",
        "reload",
        "refresh",
        "retry",
        "rerun",
        "cancel",
        "print",
        "approve",
        "reject",
        "flag",
        "unflag",
        "delete",
        "remove",
        "clear",
        "export",
        "import",
        "archive",
        "restore",
        "sort",
        "filter",
        "group",
        "copy",
        "paste",
        "duplicate",
        "assign",
        "reassign",
        "mark",
        "tag",
        "review",
        "notify",
        "email",
        "share",
        "download",
        "upload",
        "fetch",
        "get",
        "give",
        "take",
        "put",
        "bring",
        "let",
        "try",
        "use",
        "keep",
        "forget",
        "drag",
        "drop",
        "scroll",
        "zoom",
        "focus",
        "render",
        "preview",
        "fix",
        "improve",
        "do",
        "repeat",
        "resume",
        "skip",
        "continue",
        "finish",
        "complete",
        "begin",
        "sign",
        "log",
        "fire",
        "push",
        "pull",
        "merge",
        "lock",
        "unlock",
        "enable",
        "disable",
        "toggle",
        "turn",
        "leave",
        "tell",
        "ask",
        "explain",
        "describe",
        "summarize",
        "count",
        "compute",
        "calculate",
        "list",
        "diff",
        "publish",
        "deliver",
        "schedule",
        "queue",
        "rate",
        "comment",
        "note",
        "write",
        "type",
        "enter",
        "fill",
        "apply",
        "accept",
        "deny",
        "escalate",
        "reopen",
        "resolve",
        "confirm",
        "verify",
        "validate",
        "test",
        "open",
    ]
)

_FUNCTION = frozenset(
    [
        "the",
        "a",
        "an",
        "its",
        "his",
        "her",
        "their",
        "my",
        "our",
        "your",
        "this",
        "that",
        "these",
        "those",
        "with",
        "for",
        "to",
        "of",
        "in",
        "on",
        "at",
        "from",
        "by",
        "as",
        "which",
        "who",
        "whose",
        "where",
        "when",
        "while",
        "because",
        "since",
        "if",
        "unless",
        "until",
        "after",
        "before",
        "about",
        "into",
        "onto",
        "over",
        "under",
        "per",
        "via",
    ]
)

_NEGATION = frozenset(["don't", "dont", "do not", "never", "stop"])

_FILLER = [
    "i want you to",
    "i'd like you to",
    "i'd like to",
    "i would like you to",
    "i would like to",
    "go ahead and",
    "could you please",
    "can you please",
    "would you please",
    "can you",
    "could you",
    "would you",
    "will you",
    "please",
    "um",
    "uh",
    "umm",
    "uhh",
    "er",
    "ok",
    "okay",
    "so",
    "let's",
    "lets",
    "real quick",
    "quickly",
    "for me",
    "hey",
    "well",
    "thanks",
    "thank you",
]
_JOINERS = [
    "and then",
    "and also",
    "then",
    "after that",
    "afterwards",
    "afterward",
    "next",
    "also",
    "and",
    "once that's done",
    "when that's done",
    "once that is done",
    "when that is done",
    "once done",
    "then",
    "but",
]
_EDGE_WORDS = sorted({tuple(p.split()) for p in _FILLER + _JOINERS}, key=lambda t: -len(t))

_REPLACE_MARKERS = [
    ("no", "wait"),
    ("sorry",),
    ("i", "mean"),
    ("or", "rather"),
    ("actually",),
    ("wait",),
    ("oops",),
    ("rather",),
]
_DROP_MARKERS = [
    ("scratch", "that"),
    ("forget", "that"),
    ("never", "mind", "that"),
    ("never", "mind"),
    ("disregard", "that"),
    ("ignore", "that"),
    ("forget", "it"),
]
_DROP_RE = re.compile(
    r"\b(scratch that|forget that|never\s*mind|disregard that|ignore that)\b", re.I
)

_HEDGE_RE = re.compile(
    r"\b(or|either|maybe|perhaps|whichever|whatever|whenever|something|anything|somehow|somewhere|"
    r"unsure|random|randomly|usual|decide|different|better|best|you know|not sure|no idea|"
    r"i guess|i think|probably)\b|\bthe thing\b|\bthat "
    r"one\b|\blast time\b|\bfrom before\b|\bas before\b"
    r"|\bsame as\b|\bkind of\b|\bsort of\b",
    re.I,
)
_VAGUE_VERBS = frozenset(
    ["make", "fix", "do", "improve", "change", "update", "handle", "adjust", "tweak"]
)
_VAGUE_REST = frozenset(
    ["it", "that", "this", "them", "again", "better", "more", "up", "out", "stuff", "things"]
)
_ID_RE = re.compile(r"^(?:sh\d+|[A-Za-z]+_[A-Za-z0-9_]+|[A-Z]{3,}|\w*\d\w*)$")

_TAIL = [
    ("please",),
    ("for", "me"),
    ("real", "quick"),
    ("um",),
    ("uh",),
    ("instead",),
    ("then",),
    ("and",),
    ("also",),
    ("next",),
    ("quickly",),
    ("ok",),
    ("okay",),
    ("thanks",),
    ("thank", "you"),
]


class _Tok:
    __slots__ = ("end", "low", "start", "text")

    def __init__(self, text: str, start: int) -> None:
        self.text = text
        self.low = text.lower().replace("\u2019", "'")
        self.start = start
        self.end = start + len(text)


def _tokenize(text: str) -> list[_Tok]:
    toks = []

    for m in _TOKEN.finditer(text):
        toks.append(_Tok(m.group(), m.start()))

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

        if i + k <= n and all(toks[i + j].low == ph[j] for j in range(k)):
            return k

    return 0


def _skip_edge(toks: list[_Tok], i: int, n: int) -> int:
    """Skip filler, joiners and punctuation (not quotes) starting at i."""
    while i < n:
        t = toks[i]

        if not _is_word(t) and t.low not in ('"', "'", "\u201c"):
            i += 1

            continue

        k = _match_at(toks, i, _EDGE_WORDS, n)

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

    return bool(w in VERBS or w == "i" or w in _NEGATION or w == "actually")


def _split_segments(text: str, toks: list[_Tok]) -> list[tuple[str, list[int]]]:
    """Return [(kind, [token indexes])] where kind is how the segment was begun."""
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
                and toks[i + 2].start > toks[i + 1].end
            ):
                num = int(t.low)
                line_start = (not cur) or "\n" in gap

                if line_start or num == last_num + 1 or num == 1:
                    last_num = num
                    flush("hard")
                    i += 2

                    continue

            low = t.low
            nxt = toks[i + 1].low if i + 1 < n else ""

            if low == "go" and nxt == "ahead" and i + 2 < n and toks[i + 2].low == "and":
                cur.extend((i, i + 1, i + 2))
                i += 3

                continue

            if low == "and" and nxt == "then":
                flush("soft")
                i += 2

                continue

            if low == "then":
                flush("soft")
                i += 1

                continue

            if low == "after" and nxt == "that":
                flush("soft")
                i += 2

                continue

            if (
                low in ("once", "when")
                and nxt in ("that's", "that")
                and i + 2 < n
                and toks[i + 2].low in ("done", "is")
            ):
                k = 3 if toks[i + 2].low == "done" else 4
                flush("soft")
                i += k

                continue

            if low in ("also", "next", "and", "afterwards") and _starts_clause(toks, i + 1, n):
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
            if i + 1 >= n or toks[i + 1].start > t.end:
                flush("hard")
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

    for ph in sorted(_TAIL, key=lambda p: -len(p)):
        k = len(ph)

        if n > k and all(sub[n - k + j].low == ph[j] for j in range(k)):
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
    w = _first_word(toks, idx)

    if w in VERBS or w == "i":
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

    if toks[rep[0]].low in _FUNCTION:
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
    if flips >= 3:
        return True

    if _HEDGE_RE.search(text):
        # "or rather" is a correction, not a hedge
        stripped = re.sub(r"\bor rather\b", "", text, flags=re.I)

        if _HEDGE_RE.search(stripped):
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

    return bool(words[0] in _VAGUE_VERBS and all(w in _VAGUE_REST for w in words[1:]))


def _split(text: str) -> list[str] | None:
    text = text.replace("\u2019", "'")
    toks = _tokenize(text)
    segs = _split_segments(text, toks)
    len(toks)
    out: list[list[int]] = []
    pending = False
    retracted = False
    flips = len(_DROP_RE.findall(text))

    for kind, raw in segs:
        idx = _trim(toks, raw)

        # leading markers
        while idx:
            sub = [toks[i] for i in idx]
            k = _match_at(sub, 0, _DROP_MARKERS)

            if k:
                if out:
                    out.pop()

                retracted = True
                pending = False
                idx = _trim(toks, idx[k:])

                continue

            k = _match_at(sub, 0, _REPLACE_MARKERS)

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

        first = toks[idx[0]].low
        nxt = toks[idx[1]].low if len(idx) > 1 else ""

        if first in _NEGATION or (first == "do" and nxt == "not"):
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

            if w.low in _FUNCTION or (_kind_of(w) and w.low not in VERBS) or not _is_word(w):
                out[-1] = out[-1] + list(range(out[-1][-1] + 1, idx[0])) + idx

                continue

        out.append(idx)

    if not out and not retracted:
        return None

    if _unsure(text, toks, flips):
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
