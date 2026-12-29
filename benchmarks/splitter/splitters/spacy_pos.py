"""Intent splitter that asks spaCy's tagger/parser where a new command starts.

Needs spaCy plus `en_core_web_sm`; without them the module sets SKIP_REASON and the harness
skips it. Deterministic, no LLM.

What the tagger decides (see spacy_pos_notes.md): whether the words after a weak joiner
("and", "next", "also") start a new imperative clause or only continue a noun phrase, and
whether a correction ("actually sh0050") is verbless. What rules decide: punctuation and list
markers, edge filler and joiner trimming, retraction words, hedge words (None), and where a
verbless correction is swapped in. Output is sliced from the original text.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


import re
from functools import lru_cache

try:
    import spacy

    _NLP = spacy.load("en_core_web_sm", disable=["ner", "lemmatizer"])
except Exception as exc:
    SKIP_REASON = f"spaCy or en_core_web_sm unavailable: {type(exc).__name__}: {exc}"
else:
    # ---------------------------------------------------------------- tagger helpers
    # Short prefixes turn a bare imperative into a sentence the small model tags reliably
    # (it often calls a sentence-initial "Play" a noun). Each prefix is a vote.
    _PREFIXES = ("Please ", "Now ", "You must ")

    def _verb_votes(words: list[str]) -> int:
        """Count the prefixes after which the tagger reads the first word as a verb."""
        short = " ".join(words[:10])
        # wanna-split: ignore[WS201] # the helper is already just this count
        votes = 0

        for doc, prefix in zip(_NLP.pipe([p + short for p in _PREFIXES]), _PREFIXES, strict=False):
            k = len(prefix.split())

            if len(doc) > k and doc[k].tag_ in ("VB", "VBP"):
                votes += 1

        return votes


    @lru_cache(maxsize=4096)
    def _starts_verb_clause(tail: str) -> bool:
        """True if `tail` begins with an imperative verb that has its own arguments."""
        words = tail.split()

        if len(words) < 2:  # a lone word is an argument ("sh0050"), not a command
            return False

        first = words[0].lower()

        if first in _SUBJECTS:  # "I actually want to play it"
            return True

        votes = _verb_votes(words)

        return votes >= 2

    # ---------------------------------------------------------------- rules
    _SUBJECTS = {"i", "we", "you"}
    _FILLER = (
        r"please|can you|could you|would you|um|uh|ok|"
        r"okay|so|i want you to|i['\u2019]d like you to|"
        r"i['\u2019]d like to|go ahead and|let['\u2019]s"
    )
    _JOIN = (
        r"and then|and also|and after that|and next|and|then|after that|next|also|"
        r"once that['\u2019]s done|when that['\u2019]s done"
    )
    _TRAIL = rf"please|for me|real quick|instead|um|uh|{_JOIN}"
    _LEAD_RE = re.compile(rf"^(?:{_FILLER}|{_JOIN})(?=[\s,;:.!?]|$)[\s,;:.!?]*", re.I)
    _TRAIL_RE = re.compile(rf"[\s,;:.!?]*\b(?:{_TRAIL})\s*$", re.I)
    _PUNCT_L = re.compile(r"^[\s,;:.!?\-*]+")
    _PUNCT_R = re.compile(r"[\s,;:.!?\-*]+$")

    _DROP_RE = re.compile(
        r"^(?:scratch that|forget that|never mind(?: that)?)(?=[\s,;:.!?]|$)", re.I
    )
    _REPL_RE = re.compile(r"^(?:no,? wait|wait|sorry|i mean|actually)(?=[\s,;:.!?]|$)", re.I)
    _NEG_RE = re.compile(r"^(?:don['\u2019]t|do not|never)(?=\s)", re.I)

    _HEDGE_RE = re.compile(
        r"\b(?:or|but|maybe|perhaps|whichever|whatever|not sure|can['\u2019]t decide|you know|"
        r"something|same as|the usual|the thing|(?:that|"
        r"this|those|these) one|from before|last time|"
        r"better|different|random(?:ly)?|keep it)\b",
        re.I,
    )
    _VAGUE_VERB_RE = re.compile(
        r"^(?:fix|improve|tweak|polish|redo)\s+(?:it|this|that|them)\s*$", re.I
    )

    _JOIN_SCAN = re.compile(
        (
            "\\b(?:(?:and|then|next|also|after that|once that['\\u2019]s done|when "
            "that['\\u2019]s done)\\b[\\s,]*)+"
        ),
        re.I,
    )
    _STRONG = re.compile(r"\bthen\b|after that|once that|when that", re.I)

    _LIST_MARK = re.compile(r"^[ \t]*(?:\d+[.)]|[-*])[ \t]+")
    _INLINE_MARK = re.compile(r"(?:(?<=\s)|^)\d+[.)]\s+")
    _PUNCT_CUT = re.compile(r"[,;.!?]+(?=\s|$)")

    _ID_SHAPES = (
        re.compile(r"^[A-Za-z]+_\w+$"),
        re.compile(r"^[A-Za-z]+\d+$"),
        re.compile(r"^[A-Z]{3,}$"),
    )

    def _trim(text: str, s: int, e: int) -> tuple[int, int, list[str]]:
        """Trim filler/joiners/punctuation; return (s, e, markers). Markers: drop, repl, neg."""
        marks: list[str] = []

        while True:
            seg = text[s:e]
            m = _PUNCT_L.match(seg)

            if m:
                s += m.end()

                continue

            m = _PUNCT_R.search(seg)

            if m and m.start() > 0:
                e = s + m.start()

                continue

            m = _TRAIL_RE.search(seg)

            if m and m.start() > 0:
                e = s + m.start()

                continue

            m = _DROP_RE.match(seg)

            if m:
                marks.append("drop")
                s += m.end()

                continue

            m = _REPL_RE.match(seg)

            if m:
                marks.append("repl")
                s += m.end()

                continue

            m = _NEG_RE.match(seg)

            if m and "neg" not in marks:
                marks.append("neg")
                s += m.end()

                continue

            m = _LEAD_RE.match(seg)

            if m:
                s += m.end()

                continue

            return s, e, marks

    def _pieces(text: str) -> Iterator[tuple[int, int]]:
        """Yield (start, end) spans: lines -> list markers -> punctuation -> joiners (tagger)."""
        pos = 0

        for line in text.split("\n"):
            ls, le = pos, pos + len(line)
            pos = le + 1
            m = _LIST_MARK.match(line)

            if m:
                ls += m.end()

            # inline "1) a 2) b" markers
            cuts = [ls]
            spans = []

            for im in _INLINE_MARK.finditer(text, ls, le):
                if im.start() > ls:
                    spans.append((cuts[-1], im.start()))
                    cuts = [im.end()]
                else:
                    cuts = [im.end()]

            spans.append((cuts[-1], le))

            for a, b in spans:
                last = a

                for pm in _PUNCT_CUT.finditer(text, a, b):
                    yield from _joiner_split(text, last, pm.start())
                    last = pm.end()

                yield from _joiner_split(text, last, b)

    def _joiner_split(text: str, a: int, b: int) -> Iterator[tuple[int, int]]:
        cut = a
        lead = _trim(text, a, b)[0]  # leading filler such as "go ahead and" is not a joiner

        for m in _JOIN_SCAN.finditer(text, lead, b):
            if m.start() <= cut:
                continue

            tail_s, tail_e, _ = _trim(text, m.end(), b)
            nxt = _JOIN_SCAN.search(text, tail_s, tail_e)  # judge only up to the next joiner
            tail = text[tail_s : nxt.start() if nxt else tail_e]

            if not tail:
                continue

            if _STRONG.search(m.group(0)) or _starts_verb_clause(tail):
                if text[cut : m.start()].strip():
                    yield cut, m.start()

                cut = m.start()

        if text[cut:b].strip():
            yield cut, b

    def _swap(prev: str, core: str) -> str:
        """Put a verbless correction into the previous intent (same identifier shape or tail)."""
        toks = core.split()

        if len(toks) == 1:
            for shape in _ID_SHAPES:
                if shape.match(toks[0]):
                    hits = [
                        m for m in re.finditer(r"\S+", prev) if shape.match(m.group(0).strip('"'))
                    ]

                    if hits:
                        h = hits[-1]

                        return prev[: h.start()] + core + prev[h.end() :]

        idx = max(
            prev.lower().rfind(" to "), prev.lower().rfind(" as "), prev.lower().rfind(" into ")
        )

        if idx >= 0:
            return prev[:idx] + _keep_prep(prev, idx) + core

        n = len(toks)
        parts = prev.split()

        return " ".join(parts[:-n] + toks) if len(parts) > n else core

    def _keep_prep(prev: str, idx: int) -> str:
        m = re.match(r"\s(to|as|into)\s", prev[idx:], re.I)

        return m.group(0) if m else " "

    def split(text: str) -> list[str] | None:
        """Split the text where spaCy finds a new command."""
        # The splitter protocol uses None to decline blank or hedged requests.
        if not text or not text.strip():  # colint: ignore[API-001]
            return None

        if _HEDGE_RE.search(text):
            return None

        out: list[str] = []
        negs: set[int] = set()
        pending = False
        n_marks = 0
        saw_content = False

        for a, b in _pieces(text):
            s, e, marks = _trim(text, a, b)
            core = text[s:e]
            n_marks += sum(1 for k in marks if k in ("drop", "repl"))

            if "neg" in marks and "drop" in marks:
                return None  # "don't scratch that"

            if not core:
                if "drop" in marks and out:
                    out.pop()
                    negs.discard(len(out))
                elif "repl" in marks or "drop" in marks:
                    pending = pending or "repl" in marks

                continue

            if _VAGUE_VERB_RE.match(core):
                return None

            saw_content = True
            repl = pending or "repl" in marks
            pending = False

            if "drop" in marks and out:
                out.pop()
                negs.discard(len(out))

            if (
                repl
                and "drop" not in marks
                and out
                and not _starts_verb_clause(core)
                and "neg" not in marks
            ):
                out[-1] = _swap(out[-1], core)

                continue

            if repl and out and "drop" not in marks:
                out.pop()
                negs.discard(len(out))

            if out and (len(out) - 1) in negs:  # "don't X, Y instead": Y replaces the negated X
                negs.discard(len(out) - 1)
                out.pop()

            if "neg" in marks:
                negs.add(len(out))

            out.append(core)

        if n_marks >= 3:
            return None

        out = [o for i, o in enumerate(out) if i not in negs]

        if not out and not saw_content and n_marks == 0:
            return None

        return out
