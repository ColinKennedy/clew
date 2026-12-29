"""Intent splitter: cheap rules propose cut points, a small embedding model vets them.

Rules find the candidates (punctuation, list markers, joiners, retraction words).
Embeddings (fastembed, BAAI/bge-small-en-v1.5, the model clewkit's index uses) decide:
  * whether a bare "and" is a cut (right-hand side reads like an action) or joins objects,
  * whether a correction replaces the previous intent or just swaps an identifier/status,
  * whether a piece is too vague to act on (-> None).
Output is always slices of the user's text (or the previous slice with one identifier swapped).
See embed_notes.md for results and the ablation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from numpy import float64
    from numpy.typing import NDArray


import os
import re
from functools import lru_cache

SKIP_REASON: str | None = None
MODEL_NAME = "BAAI/bge-small-en-v1.5"

# ---------------------------------------------------------------- anchors
# Built from the host scenario vocabulary (When/Then lines, de-"the user"-ed) plus generic
# imperatives.
ACTION_ANCHORS = [
    "open shot sh0010",
    "choose project APOLLO",
    "pick a project in the project picker",
    "click a shot in the shot list",
    "click the latest version in the version list",
    "play the selected version",
    "select the latest version",
    "open the latest version",
    "select the animation task",
    "set the task status to pending review",
    "change the task status to in progress",
    "select task APOLLO_sh0010_anim",
    "add a review note about color",
    "submit a review job",
    "submit a simulated failing review job",
    "look at the list of shots",
    "look at the job monitor",
    "look at the failed review job",
    "look at the shot description and frame range",
    "look at the notes for the selected version",
    "show me the version preview",
    "tell me the status",
    "tell me its duration",
    "show me the history",
    "read the notes",
    "print the report",
    "approve the item",
    "delete the last entry",
    "export the data as a file",
    "archive the project",
    "sort the list by name",
    "flag it for review",
    "restore the previous one",
    "start the task",
    "check the monitor",
    "bring up the details",
    "compare two items",
    "make a contact sheet",
    "go to the next page",
    "play it",
    "open it",
]
OBJECT_ANCHORS = [
    "shot sh0010",
    "sh0020",
    "APOLLO_sh0010_anim",
    "the frame range",
    "the shot description",
    "the version status badge",
    "color and contrast",
    "animation",
    "pending review",
    "in progress",
    "the status of the version",
    "the notes and the status",
    "the job monitor",
    "a version",
    "the shot list",
    "frame range",
    "the project",
    "the details",
    "its status",
    "approved",
]
VAGUE_ANCHORS = [
    "fix it",
    "make it better",
    "do the thing",
    "do something",
    "do it again",
    "same as before",
    "do the usual",
    "whatever",
    "do what I said earlier",
    "improve it",
]

_ACT_MARGIN = 0.0  # right side of "and" is an action if act_sim - obj_sim > this
_VAGUE_MARGIN = 0.05  # a piece is vague if vague_sim - act_sim > this

# ---------------------------------------------------------------- model
_MODEL = None
_ANCH: dict[str, NDArray[float64]] = {}

try:  # offline first: the model is normally cached
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from fastembed import TextEmbedding

    try:
        _MODEL = TextEmbedding(MODEL_NAME, threads=1)
    except Exception:
        os.environ.pop("HF_HUB_OFFLINE", None)
        _MODEL = TextEmbedding(MODEL_NAME, threads=1)
except Exception as exc:
    SKIP_REASON = f"embedding model unavailable: {type(exc).__name__}: {exc}"

# ---------------------------------------------------------------- rules
_TOKEN = re.compile(r"[A-Za-z0-9_]+(?:'[A-Za-z]+)?|\S")
_HARD = set(",;.!?")
_FRONT = [
    "i want you to",
    "i'd like you to",
    "i'd like to",
    "go ahead and",
    "once that's done",
    "when that's done",
    "and then",
    "after that",
    "can you",
    "could you",
    "would you",
    "real quick",
    "for me",
    "let's",
    "please",
    "um",
    "uh",
    "ok",
    "okay",
    "so",
    "and",
    "then",
    "next",
    "also",
]
_BACK = ["real quick", "for me", "please", "instead", "and", "then", "also", "um", "uh"]
_RETRACT_FRONT = ["no wait", "i mean", "sorry", "actually", "wait", "no", "oh"]
_DROP_PHRASES = [
    "scratch that",
    "forget that",
    "never mind that",
    "never mind",
    "forget it",
    "scratch it",
]
_SOFT_PHRASES = [
    "and then",
    "after that",
    "once that's done",
    "when that's done",
    "no wait",
    "scratch that",
    "forget that",
    "never mind that",
    "never mind",
]
_DET = {"the", "a", "an", "its", "this", "that", "my", "your", "our", "their", "his", "her"}
_STATUS = [
    "in progress",
    "pending review",
    "approved",
    "final",
    "done",
    "on hold",
    "blocked",
    "not started",
]
_HEDGE = re.compile(
    r"\b(or maybe|maybe|not sure|whichever|which ever|"
    r"you know|can't decide|cannot decide|at random|"
    r"whatever|something|the usual|same as|from before|that one|the thing|better|different|"
    r"either|or|but|perhaps|i guess|kind of|sort of)\b",
    re.I,
)
_ID_ONLY = re.compile(r"^(?:sh\d+|[A-Za-z]+_[A-Za-z0-9_]+)$")


class _Tok:
    __slots__ = ("e", "s", "t", "w")

    def __init__(self, s: int, e: int, t: str) -> None:
        self.s, self.e, self.t, self.w = s, e, t, t.lower()


def _embed_uncached(text: str) -> NDArray[float64]:
    # One text per call: no batch padding, so the vector never depends on neighbours.
    # NOTE: `numpy` is slow to load; only this code path needs it.
    import numpy as np

    if _MODEL is None:
        raise RuntimeError("The embedding model is not loaded.")

    v = next(iter(_MODEL.embed([text])))
    v = np.asarray(v, dtype=np.float64)

    return v / (np.linalg.norm(v) or 1.0)


@lru_cache(maxsize=4096)
def _embed(text: str) -> NDArray[float64]:
    return _embed_uncached(text)


# Stays here because it needs _embed and _embed_uncached at import.
if _MODEL is not None:  # colint: ignore[STY-004]
    import numpy as np

    _ANCH = {
        k: np.stack([_embed(t) for t in v])
        for k, v in (("act", ACTION_ANCHORS), ("obj", OBJECT_ANCHORS), ("vague", VAGUE_ANCHORS))
    }


def _best(text: str, kind: str) -> float:
    return float(np.max(_ANCH[kind] @ _embed(text.lower())))


def action_margin(text: str) -> float:
    """How much closer the text is to action anchors than object anchors."""
    t = text.lower()

    return _best(t, "act") - _best(t, "obj")


def vague_margin(text: str) -> float:
    """How much closer the text is to vague anchors than action anchors."""
    t = text.lower()

    return _best(t, "vague") - _best(t, "act")


def _tokens(line: str, base: int) -> list[_Tok]:
    return [_Tok(base + m.start(), base + m.end(), m.group()) for m in _TOKEN.finditer(line)]


def _is_word(tok: _Tok) -> bool:
    return tok.t[0].isalnum() or tok.t[0] == "_"


def _match(words: list[str], i: int, phrases: list[str]) -> int:
    """Length (in words) of the longest phrase matching at words[i], else 0."""
    best = 0

    for p in phrases:
        pw = p.split()
        n = len(pw)

        if n > best and words[i : i + n] == pw:
            best = n

    return best


def _lines(text: str) -> Iterator[tuple[str, int]]:
    pos = 0

    for raw in text.split("\n"):
        yield raw, pos
        pos += len(raw) + 1


def _without_list_markers(toks: list[_Tok]) -> list[_Tok | None]:
    """Replace a leading bullet or item number with None, which acts as a boundary."""
    # drop list markers
    keep: list[_Tok | None] = []
    i = 0
    first = True

    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else None

        if first and t.t in "-*•" and len(t.t) == 1:
            keep.append(None)
            i += 1
            first = False

            continue

        if t.t.isdigit() and nxt is not None and ((nxt.t == ")") or (first and nxt.t == ".")):
            keep.append(None)
            i += 2
            first = False

            continue

        keep.append(t)
        i += 1
        first = False

    return keep


def _chunks(text: str) -> Iterator[tuple[list[_Tok], str]]:
    """Yield (tokens, kinds): token chunks between hard boundaries and soft joiners.

    kinds is the boundary that ended the chunk: 'hard', 'soft', or 'and' (a candidate).
    """
    for raw, base in _lines(text):
        toks = _tokens(raw, base)
        keep = _without_list_markers(toks)

        cur: list[_Tok] = []
        words = [t.w if t is not None else "\0" for t in keep]
        i = 0

        while i < len(keep):
            maybe_token = keep[i]

            if maybe_token is None or maybe_token.t in _HARD:
                if cur:
                    yield cur, "hard"

                cur = []
                i += 1

                continue

            t = maybe_token
            n = _match(words, i, _SOFT_PHRASES)

            if n:
                if cur:
                    yield cur, "soft"

                cur = []

                # keep retraction/drop phrases as their own chunk start
                if words[i] in ("no", "scratch", "forget", "never"):
                    cur = [x for x in keep[i : i + n] if x is not None]
                    i += n

                    if words[i - n] != "no":  # drop phrases stand alone
                        yield cur, "soft"
                        cur = []

                    continue

                i += n

                continue

            if (
                t.w == "then"
                or t.w == "also"
                or (t.w == "next" and (i == 0 or words[i - 1] not in _DET))
            ):
                if cur:
                    yield cur, "soft"

                cur = []
                i += 1

                continue

            if t.w == "and" and cur and [x.w for x in cur[-2:]] != ["go", "ahead"]:
                yield cur, "and"
                cur = []
                i += 1

                continue

            cur.append(t)
            i += 1

        if cur:
            yield cur, "hard"
        elif keep:
            pass

        # line end is a hard boundary
        yield [], "line"


def _trim(toks: list[_Tok]) -> tuple[list[_Tok], bool, bool]:
    """Strip edge filler/joiners/punctuation. Returns (tokens, replace_flag, drop_flag, negated)."""
    replace = drop = False
    toks = list(toks)
    changed = True

    while changed and toks:
        changed = False
        words = [t.w for t in toks]
        n = _match(words, 0, _DROP_PHRASES)

        if n:
            drop = True
            toks = toks[n:]
            changed = True

            continue

        n = _match(words, 0, _RETRACT_FRONT)

        if n:
            replace = True
            toks = toks[n:]
            changed = True

            continue

        n = _match(words, 0, _FRONT)

        if n:
            toks = toks[n:]
            changed = True

            continue

        if not _is_word(toks[0]) and toks[0].t not in "\"'":
            toks = toks[1:]
            changed = True

            continue

        words = [t.w for t in toks]

        for p in _BACK:
            pw = p.split()

            if words[-len(pw) :] == pw and len(toks) >= len(pw):
                toks = toks[: -len(pw)]
                changed = True

                break
        else:
            if not _is_word(toks[-1]) and toks[-1].t not in "\"'":
                toks = toks[:-1]
                changed = True

    # unbalanced edge quotes
    if toks and sum(1 for t in toks if t.t == '"') % 2:
        if toks[0].t == '"':
            toks = toks[1:]
        elif toks[-1].t == '"':
            toks = toks[:-1]

    return toks, replace, drop


def _text(text: str, toks: list[_Tok]) -> str:
    return text[toks[0].s : toks[-1].e]


def _negated(toks: list[_Tok]) -> bool:
    w = [t.w for t in toks]

    return bool(w) and (w[0] in ("don't", "dont", "never") or w[:2] == ["do", "not"])


def _bare_negation_or_do(toks: list[_Tok]) -> bool:
    return [t.w for t in toks] in (["don't"], ["do"], ["do", "not"], ["dont"])


def _verbless(piece: str, use_embed: bool) -> bool:
    words = re.findall(r"[A-Za-z0-9_']+", piece)
    low = " ".join(w.lower() for w in words)

    if len(words) == 1 and _ID_ONLY.match(words[0]):
        return True

    if low in _STATUS:
        return True

    return bool(use_embed and len(words) <= 3 and action_margin(piece) <= _ACT_MARGIN)


def _swap(prev: str, new: str) -> str | None:
    """Replace the identifier/status in prev with new (same kind). None if no match."""
    w = new.strip()
    pats = []

    if re.fullmatch(r"[A-Za-z]+_[A-Za-z0-9_]+", w):
        pats = [r"[A-Za-z]+_[A-Za-z0-9_]+"]
    elif re.fullmatch(r"sh\d+", w, re.I):
        pats = [r"\bsh\d+\b"]
    elif w.lower() in _STATUS:
        pats = [r"\b(?:{})\b".format("|".join(re.escape(s) for s in _STATUS))]

    for p in pats:
        ms = list(re.finditer(p, prev, re.I))

        if ms:
            m = ms[-1]

            return prev[: m.start()] + w + prev[m.end() :]

    return None


def _decide_and(left: list[_Tok], right: list[_Tok], text: str, use_embed: bool) -> bool:
    """True if the 'and' between left and right separates two intents."""
    if not right or not left:
        return False

    rt = _text(text, right)
    [t.w for t in right]

    if _ID_ONLY.match(rt):
        return False

    if not use_embed:
        return True

    # trim filler so "and could you play it" is judged on the action itself
    inner, _, _ = _trim(right)

    if not inner:
        return False

    full = _text(text, inner)
    head = " ".join(full.split()[:2])

    return max(action_margin(full), action_margin(head)) > _ACT_MARGIN


def _pieces(text: str, use_embed: bool) -> list[tuple[list[_Tok], str]]:
    """Join token chunks into pieces, deciding at each "and" whether to cut."""
    # wanna-split: ignore[WS213]  # the helper is already this first pass
    raw = list(_chunks(text))
    pieces: list[tuple[list[_Tok], str]] = []  # (tokens, boundary after)
    acc: list[_Tok] = []

    for idx, (toks, kind) in enumerate(raw):
        if kind == "line":
            if acc:
                pieces.append((acc, "hard"))
                acc = []

            continue

        if kind == "and":
            nxt = raw[idx + 1][0] if idx + 1 < len(raw) and raw[idx + 1][1] != "line" else []

            if _decide_and(acc + toks, nxt, text, use_embed):
                pieces.append((acc + toks, "and"))
                acc = []
            else:
                # not a cut: keep the "and" word inside the piece (it sits in the gap)
                acc = acc + toks
                acc.append(_Tok(-1, -1, "and"))  # marker, fixed up below

            continue

        acc = acc + toks
        pieces.append((acc, kind))
        acc = []

    if acc:
        pieces.append((acc, "hard"))

    return pieces


def _split(text: str, use_embed: bool) -> list[str] | None:
    if not text or not text.strip():
        return None

    if _HEDGE.search(text):
        return None

    # Pass 1: chunks with boundary kinds; resolve each "and" candidate.
    pieces = _pieces(text, use_embed)

    # Merged pieces contain placeholder "and" tokens: rebuild exact spans from the original text.
    def span_text(toks: list[_Tok]) -> str:
        real = [t for t in toks if t.s >= 0]

        return text[real[0].s : real[-1].e] if real else ""

    intents: list[str] = []
    pending = False
    markers = 0

    for toks, _kind in pieces:
        real = [t for t in toks if t.s >= 0]
        # strip placeholder at edges only (they are interior by construction)
        tr, replace, drop = _trim(real)

        if replace or drop:
            markers += 1

        if drop and not tr:
            if intents:
                intents.pop()

            pending = False

            continue

        if not tr:
            if replace:
                pending = True

                if _bare_negation_or_do(real):
                    pass

            continue

        if _bare_negation_or_do(tr):
            if (replace or pending) and intents:
                intents.pop()

            pending = False

            continue

        if _negated(tr):
            if (replace or pending) and intents:
                intents.pop()

            pending = False

            continue

        content = text[tr[0].s : tr[-1].e]

        if (replace or pending) and intents:
            if _verbless(content, use_embed):
                swapped = _swap(intents[-1], content)
                intents[-1] = swapped if swapped is not None else content
            else:
                intents[-1] = content
        else:
            intents.append(content)

        pending = False

    if markers >= 3:
        return None

    if use_embed:
        for it in intents:
            if len(it.split()) <= 4 and vague_margin(it) > _VAGUE_MARGIN:
                return None

    if not intents and markers == 0:
        return None

    return intents


def split(text: str) -> list[str] | None:
    """Split the text into intents using rules vetted by embeddings."""
    return _split(text, True)


def split_rules_only(text: str) -> list[str] | None:
    """Same rules, embedding vetoes off: cut on every candidate."""
    return _split(text, False)
