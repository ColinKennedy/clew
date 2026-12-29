"""Typo-tolerant variant of rules.py (standard library only).

Same rule engine as rules.py. The difference is a normalisation layer: every word token gets a
canonical form (`low`) that is used only for decisions (joiner? verb? filler? take-back?).
The output is always cut from the user's original text, typos included. See rules_fuzzy_notes.md.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import cache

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


# ---------------------------------------------------------------------------------------------
# Fuzzy normalisation layer. Everything below only decides what a word MEANS; output text is
# always cut from the original input.
# ---------------------------------------------------------------------------------------------

_KEY_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")

# Words of the app (nouns the user talks about) and plain English words that must never be
# mapped onto a verb, joiner or filler word just because they are one edit away from it.
_APP_WORDS = frozenset(
    [
        "shot",
        "shots",
        "version",
        "versions",
        "note",
        "notes",
        "job",
        "jobs",
        "monitor",
        "monitors",
        "task",
        "tasks",
        "status",
        "statuses",
        "project",
        "projects",
        "frame",
        "frames",
        "range",
        "description",
        "descriptions",
        "review",
        "reviews",
        "latest",
        "selected",
        "previous",
        "prev",
        "newest",
        "oldest",
        "first",
        "second",
        "third",
        "fourth",
        "failed",
        "failing",
        "fail",
        "passed",
        "passing",
        "simulated",
        "trailer",
        "contact",
        "sheet",
        "sheets",
        "preview",
        "previews",
        "lighting",
        "animation",
        "framing",
        "details",
        "detail",
        "take",
        "takes",
        "approved",
        "pending",
        "progress",
        "user",
        "users",
        "sequence",
        "sequences",
        "panel",
        "panels",
        "widget",
        "widgets",
        "chat",
        "docked",
        "window",
        "windows",
        "selection",
        "current",
        "name",
        "names",
        "title",
        "text",
        "date",
        "time",
        "item",
        "items",
        "thing",
        "things",
        "stuff",
        "thumbnail",
        "comment",
        "comments",
        "tag",
        "tags",
        "assignment",
        "assignments",
        "assigned",
        "layout",
        "render",
        "renders",
        "playblast",
        "dailies",
        "cut",
        "cuts",
        "episode",
        "episodes",
        "asset",
        "assets",
        "department",
        "departments",
        "the",
        "one",
        "ones",
        "list",
        "lists",
        "clip",
        "clips",
        "media",
        "image",
        "images",
        "video",
        "videos",
        "audio",
        "sound",
        "file",
        "files",
        "folder",
        "folders",
        "line",
        "lines",
        "page",
        "pages",
        "view",
        "views",
        "tab",
        "tabs",
        "button",
        "buttons",
        "menu",
        "menus",
        "field",
        "fields",
        "table",
        "tables",
        "row",
        "rows",
        "column",
        "columns",
        "priority",
        "due",
        "deadline",
        "owner",
        "owners",
        "artist",
        "artists",
        "lead",
        "leads",
        "supervisor",
        "team",
        "teams",
        "member",
        "members",
        "selected",
        "current",
        "active",
        "inactive",
        "blocked",
        "ready",
        "final",
        "draft",
        "approved",
        "rejected",
    ]
)

_COMMON = frozenset(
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
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "am",
        "it",
        "them",
        "they",
        "we",
        "you",
        "he",
        "she",
        "me",
        "him",
        "us",
        "what",
        "why",
        "how",
        "there",
        "here",
        "than",
        "then",
        "so",
        "but",
        "or",
        "nor",
        "not",
        "no",
        "yes",
        "can",
        "could",
        "would",
        "should",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "do",
        "does",
        "did",
        "has",
        "have",
        "had",
        "having",
        "just",
        "only",
        "very",
        "too",
        "also",
        "again",
        "still",
        "even",
        "ever",
        "more",
        "most",
        "much",
        "many",
        "some",
        "any",
        "all",
        "each",
        "every",
        "both",
        "other",
        "another",
        "such",
        "same",
        "own",
        "new",
        "old",
        "and",
        "want",
        "need",
        "like",
        "love",
        "hate",
        "good",
        "bad",
        "best",
        "better",
        "worse",
        "big",
        "small",
        "long",
        "short",
        "high",
        "low",
        "fast",
        "slow",
        "hard",
        "easy",
        "get",
        "got",
        "give",
        "gave",
        "goes",
        "went",
        "gone",
        "going",
        "come",
        "came",
        "know",
        "knew",
        "think",
        "thought",
        "say",
        "said",
        "tell",
        "told",
        "ask",
        "asked",
        "back",
        "down",
        "up",
        "out",
        "off",
        "away",
        "near",
        "far",
        "left",
        "right",
        "top",
        "bottom",
        "side",
        "middle",
        "center",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "zero",
        "now",
        "soon",
        "later",
        "today",
        "tomorrow",
        "yesterday",
        "always",
        "never",
        "sometimes",
        "often",
        "though",
        "although",
        "however",
        "maybe",
        "perhaps",
        "thin",
        "thick",
        "thus",
        "tho",
        "plan",
        "plot",
        "pay",
        "say",
        "way",
        "day",
        "may",
        "bay",
        "pick",
        "pack",
        "pink",
        "pace",
        "page",
        "paid",
        "pain",
        "pair",
        "send",
        "sent",
        "sand",
        "seed",
        "bend",
        "lend",
        "mend",
        "tend",
        "end",
        "line",
        "link",
        "lime",
        "like",
        "life",
        "lift",
        "mark",
        "park",
        "dark",
        "bark",
        "mask",
        "make",
        "male",
        "more",
        "move",
        "mode",
        "real",
        "read",
        "road",
        "head",
        "lead",
        "bead",
        "ready",
        "reel",
        "open",
        "oven",
        "view",
        "news",
        "look",
        "book",
        "took",
        "lock",
        "good",
        "soon",
        "moon",
        "room",
        "show",
        "shot",
        "shop",
        "slow",
        "snow",
        "how",
        "shoe",
        "find",
        "fine",
        "kind",
        "mind",
        "wind",
        "bind",
        "stop",
        "step",
        "chop",
        "drop",
        "crop",
        "save",
        "safe",
        "same",
        "sale",
        "list",
        "lost",
        "last",
        "fast",
        "past",
        "cast",
        "vast",
        "copy",
        "cope",
        "edit",
        "exit",
        "sort",
        "soft",
        "port",
        "part",
        "cart",
        "dart",
        "fort",
        "tell",
        "fell",
        "sell",
        "well",
        "bell",
        "cell",
        "need",
        "feed",
        "deed",
        "heed",
        "text",
        "test",
        "next",
        "note",
        "not",
        "now",
        "nose",
        "node",
        "none",
        "task",
        "mask",
        "ask",
        "wait",
        "want",
        "went",
        "what",
        "wart",
        "with",
        "wish",
        "wits",
        "width",
        "that",
        "thaw",
        "done",
        "dome",
        "dune",
        "bone",
        "cone",
        "once",
        "ones",
        "onto",
        "mean",
        "meat",
        "mess",
        "many",
        "bank",
        "help",
        "held",
        "hold",
        "hole",
        "holy",
        "name",
        "game",
        "came",
        "fame",
        "call",
        "tall",
        "wall",
        "fall",
        "ball",
        "hall",
        "item",
        "idea",
        "sure",
        "pure",
        "cure",
        "guess",
        "guest",
        "sorry",
        "story",
        "rather",
        "father",
        "gather",
        "close",
        "clone",
        "check",
        "chuck",
        "cheek",
        "fire",
        "hire",
        "wire",
        "tire",
        "sign",
        "sing",
        "sigh",
        "best",
        "rest",
        "vest",
        "west",
        "nest",
        "pest",
        "turn",
        "burn",
        "born",
        "torn",
        "will",
        "wild",
        "time",
        "tile",
        "tide",
        "tine",
        "fill",
        "full",
        "file",
        "film",
        "type",
        "tape",
        "tyre",
        "calm",
        "enter",
        "center",
        "count",
        "court",
        "mount",
        "group",
        "drag",
        "drug",
        "zoom",
        "boom",
        "work",
        "word",
        "worn",
        "worm",
        "data",
        "date",
        "dare",
        "user",
        "used",
        "uses",
        "quit",
        "quite",
        "quiet",
        "quick",
        "thank",
        "thanks",
        "okay",
        "please",
        "click",
        "clock",
        "press",
        "hide",
        "side",
        "wide",
        "ride",
        "pin",
        "pen",
        "pan",
        "pit",
        "pie",
        "set",
        "sit",
        "sat",
        "get",
        "let",
        "lit",
        "net",
        "add",
        "all",
        "aid",
        "fix",
        "fox",
        "mix",
        "six",
        "run",
        "sun",
        "fun",
        "gun",
        "see",
        "sea",
        "use",
        "us",
        "try",
        "dry",
        "cry",
        "fry",
        "frame",
        "frames",
        "range",
        "ranges",
    ]
)

_SHORT_TABLE = {
    "adn": "and",
    "nad": "and",
    "nd": "and",
    "teh": "the",
    "hte": "the",
    "thn": "then",
    "thne": "then",
    "u": "you",
    "ur": "your",
    "pls": "please",
    "plz": "please",
    "plse": "please",
    "b4": "before",
    "cud": "could",
    "wud": "would",
    "shud": "should",
    "nxt": "next",
}

_PHRASE_WORDS = {w for ph in _EDGE_WORDS for w in ph} | {
    w for ph in _REPLACE_MARKERS + _DROP_MARKERS for w in ph
}
_HEDGE_WORDS = frozenset(
    [
        "either",
        "maybe",
        "perhaps",
        "whichever",
        "whatever",
        "whenever",
        "something",
        "anything",
        "somehow",
        "somewhere",
        "unsure",
        "random",
        "randomly",
        "usual",
        "decide",
        "different",
        "better",
        "best",
        "you",
        "know",
        "not",
        "sure",
        "no",
        "idea",
        "guess",
        "think",
        "probably",
        "thing",
        "last",
        "time",
        "before",
        "same",
        "kind",
        "sort",
    ]
) | frozenset(["or"])
_EXTRA_TARGETS = frozenset(
    [
        "instead",
        "rather",
        "never",
        "mind",
        "wait",
        "sorry",
        "mean",
        "actually",
        "scratch",
        "forget",
        "disregard",
        "ignore",
        "oops",
        "afterwards",
        "afterward",
        "please",
        "could",
        "would",
        "okay",
        "thanks",
        "thank",
        "quick",
        "quickly",
        "ahead",
        "real",
        "once",
        "done",
        "that",
        "after",
        "then",
        "also",
        "next",
        "when",
        "want",
        "like",
        "well",
        "that's",
        "don't",
        "let's",
        "i'd",
    ]
)

# canonical targets for fuzzy matching: (stripped-of-apostrophe key) -> canonical form
_TARGETS = {}

for _w in set(VERBS) | _PHRASE_WORDS | _HEDGE_WORDS | _EXTRA_TARGETS | set(_FUNCTION):
    if len(_w.replace("'", "")) >= 4 or _w in VERBS:
        _TARGETS[_w.replace("'", "")] = _w

_TARGET_CANON = frozenset(_TARGETS.values())
_GUARD = frozenset(w for w in (_COMMON | _APP_WORDS) if len(w) >= 3 and w not in _TARGETS)
_EXACT_OK = frozenset(
    set(VERBS)
    | _PHRASE_WORDS
    | _HEDGE_WORDS
    | _EXTRA_TARGETS
    | set(_FUNCTION)
    | _COMMON
    | _APP_WORDS
    | set(_SHORT_TABLE.values())
    | {"i", "id", "dont", "lets", "thats", "don't", "let's"}
)
_SHORT_TARGETS = ("and", "the", "for")
_JOIN_WORDS = frozenset(
    ["and", "then", "next", "also", "afterwards", "afterward", "after", "once", "when"]
)
_EDGE_SINGLE = frozenset(ph[0] for ph in _EDGE_WORDS) | _JOIN_WORDS
_SPLIT_KNOWN = frozenset(
    w
    for w in (
        set(VERBS)
        | _APP_WORDS
        | set(_FUNCTION)
        | {"it", "them", "me", "one", "and", "then", "also", "next", "all", "back"}
    )
    if len(w) >= 2
)

_APOSTROPHE = {"thats": "that's"}
_INF = (99.0, 99)

_SPLIT_KNOWN_A = _SPLIT_KNOWN | {"a", "i", "actually", "please", "could", "would", "then", "also"}
_VERBS_SHORT = tuple(sorted(v for v in VERBS if 3 <= len(v) <= 5))

_IDENT_TAIL = re.compile(r"^([a-z]{2,}?)(sh\d+)$")

_EDGE_ANY = frozenset(w for ph in _EDGE_WORDS for w in ph) | _JOIN_WORDS
_MODALS = frozenset(["can", "could", "would", "will"])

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

_RUNON_VERBS = frozenset(
    [
        "open",
        "choose",
        "pick",
        "select",
        "play",
        "read",
        "add",
        "submit",
        "check",
        "look",
        "tell",
        "make",
        "print",
        "flag",
        "restore",
        "bring",
        "compare",
        "export",
        "delete",
        "archive",
        "approve",
        "show",
        "set",
        "start",
        "close",
        "pause",
        "hide",
        "expand",
        "collapse",
        "pin",
        "move",
        "find",
    ]
)
_NOT_RUNON_PREV = _FUNCTION | frozenset(
    [
        "me",
        "you",
        "i",
        "we",
        "us",
        "him",
        "her",
        "them",
        "to",
        "please",
        "and",
        "then",
        "also",
        "next",
        "so",
        "actually",
        "just",
        "not",
        "never",
        "do",
        "don't",
        "can",
        "could",
        "would",
        "will",
        "let",
        "lets",
        "let's",
        "want",
        "like",
        "dont",
    ]
)
_STRONG_MID = [
    ("scratch", "that"),
    ("forget", "that"),
    ("never", "mind"),
    ("no", "wait"),
    ("i", "mean"),
    ("or", "rather"),
    ("disregard", "that"),
    ("ignore", "that"),
]


class _Tok:
    __slots__ = ("end", "low", "raw", "res", "start", "text")

    def __init__(self, text: str, start: int, low: str | None = None, res: int = 0) -> None:
        self.text = text
        self.raw = text.lower().replace("\u2019", "'")  # as typed; canonical form is `low`
        self.low = low if low is not None else self.raw
        self.start = start
        self.end = start + len(text)
        self.res = res  # 0 known, 1 normalised, 2 unknown


def _build_near() -> dict[str, set[str]]:
    near: dict[str, set[str]] = {c: set() for row in _KEY_ROWS for c in row}

    for r, row in enumerate(_KEY_ROWS):
        for i, c in enumerate(row):
            if i + 1 < len(row):
                near[c].add(row[i + 1])
                near[row[i + 1]].add(c)

            if r + 1 < len(_KEY_ROWS):
                below = _KEY_ROWS[r + 1]

                for j in (i - 1, i):
                    if 0 <= j < len(below):
                        near[c].add(below[j])
                        near[below[j]].add(c)

    return near


# Stays here because it needs _build_near at import.
_NEAR = _build_near()  # colint: ignore[STY-004]


def _add(a: tuple[float, int], b: tuple[float, int]) -> tuple[float, int]:
    return (a[0] + b[0], a[1] + b[1])


def _sub_cost(ca: str, cb: str) -> tuple[float, int]:
    if cb in _NEAR.get(ca, ()):
        return (0.5, 1)

    if ca in "aeiou" and cb in "aeiou":
        return (1.0, 1)

    return (1.5, 1)


@cache
def _dist(a: str, b: str) -> tuple[float, int]:
    """Damerau-Levenshtein (optimal string alignment) -> (weighted cost, edit count).

    A substitution by a QWERTY neighbour costs 0.5, a vowel for a vowel 1, any other 1.5; a doubled
    letter or an extra key next to the previous letter costs 0.5 (any other extra letter 1.5); a
    dropped letter 1; a transposition 0.5. Slips that a finger makes are cheap, random edits are
    not.
    """
    la, lb = len(a), len(b)
    d = [[_INF] * (lb + 1) for _ in range(la + 1)]
    d[0][0] = (0.0, 0)

    for i in range(1, la + 1):
        prev = a[i - 2] if i > 1 else ""
        ex = (0.5, 1) if (a[i - 1] == prev or a[i - 1] in _NEAR.get(prev, ())) else (1.5, 1)
        d[i][0] = _add(d[i - 1][0], ex)

    for j in range(1, lb + 1):
        d[0][j] = _add(d[0][j - 1], (1.0, 1))

    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            ca, cb = a[i - 1], b[j - 1]
            best = d[i - 1][j - 1] if ca == cb else _add(d[i - 1][j - 1], _sub_cost(ca, cb))
            prev = a[i - 2] if i > 1 else ""
            ex = (0.5, 1) if (ca == prev or ca in _NEAR.get(prev, ())) else (1.5, 1)
            best = min(best, _add(d[i - 1][j], ex), _add(d[i][j - 1], (1.0, 1)))

            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                best = min(best, _add(d[i - 2][j - 2], (0.5, 1)))

            d[i][j] = best

    return d[la][lb]


def _limit(n: int) -> int:
    return 1 if n <= 5 else 2


def _within(cost: tuple[float, int], lim: int) -> bool:
    return cost[1] <= lim and cost[0] <= lim


def _closest_target(key: str, lim: int) -> tuple[tuple[tuple[float, int], int], str] | None:
    """Find the meaningful word nearest to `key`, with its rank."""
    best: tuple[tuple[tuple[float, int], int], str] | None = None

    for t, canon in sorted(_TARGETS.items()):
        if abs(len(t) - len(key)) > lim:
            continue

        c = _dist(key, t)

        if not _within(c, lim):
            continue

        rank = (
            c,
            0 if canon in VERBS else 1,
        )  # on a tie a verb beats filler ("pkay" is play, not okay)

        if not best or rank < best[0]:
            best = (rank, canon)

    return best


def _closest_guard(key: str, lim: int) -> tuple[tuple[float, int], str] | None:
    """Find the ordinary word nearest to `key`, with its cost."""
    gbest: tuple[tuple[float, int], str] | None = None

    for g in sorted(_GUARD):
        if abs(len(g) - len(key)) > lim:
            continue

        c = _dist(key, g)

        if _within(c, lim) and (not gbest or c < gbest[0]):
            gbest = (c, g)

    return gbest


@cache
def _fuzzy(w: str) -> tuple[str, str, float] | None:
    """Map an unknown word onto a meaningful word or an ordinary-word typo.

    A meaningful word gives kind 'T' with the canonical form; a typo of an ordinary word gives kind
    'G' and None. Returns None when the word is simply unknown.
    """
    key = w.replace("'", "")
    n = len(key)

    if n < 4:
        return None

    lim = _limit(n)
    best = _closest_target(key, lim)

    gbest = _closest_guard(key, lim)

    if gbest and (
        best is None or gbest[0][0] + 0.3 < best[0][0][0]
    ):  # a meaningful word wins ties and near ties
        return ("G", gbest[1], gbest[0][0])

    if best:
        return ("T", best[1], best[0][0][0])

    return None


@cache
def _fuzzy_short(w: str, targets: tuple[str, ...]) -> str | None:
    """Short (3 letter) word that is one slip away from one of `targets`; used only with context."""
    # wanna-split: ignore[WS201]  # the lines are the whole function
    best = None

    for t in targets:
        c = _dist(w, t)

        if c[1] <= 1 and (best is None or c < best[0]):
            best = (c, t)

    return best[1] if best else None


def _split_word(low: str) -> tuple[tuple[bool, bool, int], int] | None:
    """Split an unknown run-together token ('openshot') into two known words.

    One of them is a verb or joiner.
    """
    best = None

    for k in range(1, len(low)):
        a, b = low[:k], low[k:]

        if (len(a) < 2 and a not in ("a", "i")) or (len(b) < 2 and b != "a"):
            continue

        if a in _SPLIT_KNOWN_A and b in _SPLIT_KNOWN_A:
            vj = (a in VERBS or a in _JOIN_WORDS or a == "i") or (b in VERBS or b in _JOIN_WORDS)
            score = (vj, a in VERBS or a in _JOIN_WORDS, len(a))

            if best is None or score > best[0]:
                best = (score, k)

    return best


def _resolve(w: str, start: int) -> list[_Tok]:
    """Tokens for one raw word: usually one, two when a missing space is repaired."""
    low = w.lower().replace("\u2019", "'")

    if low in _SHORT_TABLE:
        return [_Tok(w, start, _SHORT_TABLE[low], 1)]

    if any(c.isdigit() or c == "_" for c in low):
        m = _IDENT_TAIL.match(low)

        if (
            m
            and "_" not in low
            and m.group(1) in _SPLIT_KNOWN
            and (m.group(1) in VERBS or m.group(1) in _JOIN_WORDS)
        ):
            k = len(m.group(1))

            return [_Tok(w[:k], start, low[:k]), _Tok(w[k:], start + k, low[k:])]

        return [_Tok(w, start, low)]

    if low in _SHORT_TABLE:
        return [_Tok(w, start, _SHORT_TABLE[low], 1)]

    if low in _APOSTROPHE:
        return [_Tok(w, start, _APOSTROPHE[low], 0)]

    if low in _EXACT_OK:
        return [_Tok(w, start, low)]

    if low.endswith("s") and low[:-1] in VERBS and low not in _APP_WORDS and len(low) >= 4:
        return [_Tok(w, start, low[:-1], 1)]  # "reads": a verb with a stray key

    plain = low.replace("'", "")

    if plain != low and plain in _EXACT_OK:
        return [_Tok(w, start, plain)]

    f = _fuzzy(low)

    if len(plain) >= 4 and plain == low and not (f and f[0] == "T" and f[2] <= 0.5):
        sp = _split_word(plain)

        if sp:
            (vj, _, _), k = sp[0], sp[1]

            if vj:
                return [_Tok(w[:k], start, low[:k], 1), _Tok(w[k:], start + k, low[k:], 1)]

            return [
                _Tok(w, start, low, 3)
            ]  # two ordinary words run together: understood, left whole

    if f and f[0] == "T":
        return [_Tok(w, start, f[1], 1)]

    if f:
        return [_Tok(w, start, f[1], 3)]

    return [_Tok(w, start, low, 2)]


def _is_alpha_tok(t: _Tok) -> bool:
    return t.low[0].isalpha()


def _plain_word(t: _Tok) -> bool:
    return _is_alpha_tok(t) and not any(c.isdigit() or c == "_" for c in t.raw)


def _unknown(t: _Tok) -> bool:
    return t.res == 2 and _plain_word(t)


def _typo(t: _Tok) -> bool:
    """A word as typed that is not itself a known word (it may still have been mapped to one)."""
    return (
        _plain_word(t)
        and t.raw not in _EXACT_OK
        and t.raw not in _SHORT_TABLE
        and t.raw not in _APOSTROPHE
    )


def _near1(a: str, b: str, wmax: float = 1.0) -> bool:
    c = _dist(a, b)

    return c[1] <= 1 and c[0] <= wmax


def _word_class(low: str) -> tuple[str, int] | None:
    """(canonical, res) for a word that is not a digit/identifier, or None when it is unknown."""
    if low in _EXACT_OK:
        return low, 0

    f = _fuzzy(low)

    if f:
        return f[1], 1 if f[0] == "T" else 3

    return None


def _merge_spaced(toks: list[_Tok], text: str) -> list[_Tok]:
    """Join two unknown fragments that together make a known word.

    For example 'Wou ld' or 'proj ect' become one token.
    """
    out = []
    i = 0

    while i < len(toks):
        t = toks[i]
        u = toks[i + 1] if i + 1 < len(toks) else None

        if (
            u is not None
            and _unknown(t)
            and _plain_word(u)
            and u.start - t.end == 1
            and text[t.end] == " "
            and len(t.low) >= 2
            and len(t.low) + len(u.raw) >= 5
            and (_unknown(u) or len(u.raw) <= 2)
        ):
            wc = _word_class(t.low + u.raw)

            if wc and (wc[1] == 0 or (wc[1] == 1 and _unknown(u))):
                out.append(_Tok(text[t.start : u.end], t.start, wc[0], wc[1]))
                i += 2

                continue

        out.append(t)
        i += 1

    return out


def _context(toks: list[_Tok]) -> None:
    """Apply repairs that need a neighbouring word.

    For example 'snd open', 'the play', 'once thats dne', 'can yuo'.
    """
    n = len(toks)

    for i, t in enumerate(toks):
        if not _is_alpha_tok(t):
            continue

        nxt = toks[i + 1] if i + 1 < n else None
        prev = toks[i - 1] if i else None
        pl = prev.low if prev is not None and _is_alpha_tok(prev) else ""
        pp = toks[i - 2].low if i > 1 and _is_alpha_tok(toks[i - 2]) else ""
        nxt_verb = nxt is not None and (
            nxt.low in VERBS
            or (
                _typo(nxt)
                and nxt.res == 2
                and len(nxt.raw) == 3
                and any(_near1(nxt.raw, v) for v in _VERBS_SHORT)
            )
        )
        nxt_clause = nxt_verb or (
            nxt is not None
            and (nxt.low in _EDGE_ANY or nxt.low in _NEGATION or nxt.low in ("i", "actually"))
        )

        at_start = (
            prev is None
            or not _is_alpha_tok(prev)
            or (pl in _EDGE_ANY and not (pl == "next" and pp in _FUNCTION))
        )
        low, raw = t.low, t.raw
        typo = _typo(t) and 3 <= len(raw) <= 5
        short = typo and len(raw) <= 4

        if (
            raw in ("the", "ten", "them")
            and nxt_verb
            and nxt is not None
            and nxt.low not in _APP_WORDS
            and prev is not None
            and (
                pl == "and"
                or pl in _APP_WORDS
                or pl not in (VERBS | _FUNCTION | _EDGE_ANY | _NEGATION)
            )
        ):
            t.low, t.res = "then", 1  # "sh0040 the play it": a damaged joiner, not an article
        elif (
            low in ("that", "that's")
            and pl in ("once", "when")
            and nxt is not None
            and nxt.low != "done"
            and _plain_word(nxt)
            and 3 <= len(nxt.raw) <= 5
            and _near1(nxt.raw, "done")
        ):
            nxt.low, nxt.res = "done", 1
        elif (
            short
            and pl in ("after", "mind", "scratch", "forget", "disregard", "ignore")
            and _near1(raw, "that")
        ):
            t.low, t.res = "that", 1
        elif short and pl == "no" and _near1(raw, "wait"):
            t.low, t.res = "wait", 1
        elif short and nxt is not None and nxt.low == "mind" and _near1(raw, "never"):
            t.low, t.res = "never", 1
        elif short and pl in ("id", "i'd") and _near1(raw, "like"):
            t.low, t.res = "like", 1
        elif short and pl == "i" and _near1(raw, "mean"):
            t.low, t.res = "mean", 1
        elif short and pl == "go" and _near1(raw, "ahead"):
            t.low, t.res = "ahead", 1
        elif (
            typo
            and pl == "that"
            and pp not in ("after", "mind", "scratch", "forget", "disregard", "ignore")
            and len(raw) <= 4
            and _near1(raw, "one")
        ):
            t.low, t.res = "one", 1
        elif short and nxt is not None and nxt.low == "me" and _near1(raw, "for"):
            t.low, t.res = "for", 1
        elif (
            (typo or raw == "real")
            and nxt is not None
            and (nxt.low == "quick" or (_typo(nxt) and _near1(nxt.raw, "quick")))
            and (low == "real" or _near1(raw, "real"))
        ):
            t.low, t.res = "real", 1
            nxt.low, nxt.res = "quick", 1
        elif short and nxt is not None and _kind_of(nxt) and _near1(raw, "not"):
            t.low, t.res = "not", 1
        elif (
            short
            and at_start
            and nxt is not None
            and (nxt.low == "you" or (_typo(nxt) and len(nxt.raw) <= 4 and _near1(nxt.raw, "you")))
            and _near1(raw, "can")
        ):
            t.low, t.res = "can", 1
            nxt.low, nxt.res = "you", 1
        elif short and (pl in _MODALS or pl in ("want", "like", "tell")) and _near1(raw, "you"):
            t.low, t.res = "you", 1
        elif (
            raw == "id"
            and nxt is not None
            and (
                nxt.low == "like" or (_typo(nxt) and len(nxt.raw) <= 5 and _near1(nxt.raw, "like"))
            )
        ):
            t.low, t.res = "i'd", 1
        elif raw == "fro" and nxt is not None and nxt.low == "me":
            t.low, t.res = "for", 1
        elif typo and nxt_clause and low not in _JOIN_WORDS:
            # a slip of "and"/"then"/"also"/"next" in front of a new clause ("snd open", "thrn
            # look")
            cands = []

            for j in ("and", "then", "also", "next"):
                if j == "and" and len(raw) > 4:
                    continue

                c = _dist(raw, j)

                if (
                    c[1] == 1
                    and c[0] <= (0.75 if j in ("and", "then") else 1.0)
                    and (nxt_verb or j in ("and", "then"))
                ):
                    if low in VERBS and nxt_verb is False:
                        continue

                    cands.append((c[0], j))

            if cands and (low not in VERBS or nxt_verb):
                t.low, t.res = min(cands)[1], 1
            elif short and len(raw) == 3 and at_start and not t.text.isupper():
                _verb3(t)
        elif short and len(raw) == 3 and at_start and low == raw and not t.text.isupper():
            _verb3(t)


def _verb3(t: _Tok) -> None:
    # wanna-split: ignore[WS201]  # the lines are nearly the whole function
    cands = []

    for v in _VERBS_SHORT:
        c = _dist(t.raw, v)

        if c[1] == 1 and c[0] <= 1.0:
            cands.append((c[0], v))

    if cands:
        t.low, t.res = min(cands)[1], 1


def _check_then(toks: list[_Tok]) -> None:
    """Check a "then" that came from a damaged word.

    A new clause must follow it, or else the word was "the".
    """
    n = len(toks)

    for i, t in enumerate(toks):
        if t.low == "then" and t.res == 1 and not _starts_clause(toks, i + 1, n):
            t.low = "the"


def _resolved_tokens(text: str) -> list[_Tok]:
    """Split `text` into word tokens with canonical forms, keeping punctuation."""
    toks: list[_Tok] = []

    for m in _TOKEN.finditer(text):
        w = m.group()

        if w[0].isalnum() or w[0] == "_":
            toks.extend(_resolve(w, m.start()))
        else:
            toks.append(_Tok(w, m.start()))

    return toks


def _tokenize(text: str) -> list[_Tok]:
    toks = _resolved_tokens(text)

    toks = _merge_spaced(toks, text)
    _context(toks)
    _context(toks)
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
            if i + 1 >= n or toks[i + 1].start > t.end or not _is_word(toks[i + 1]):
                flush("hard")  # end of text, ". ", or repeated marks ("..", ".,")
            elif toks[i + 1].low in VERBS or toks[i + 1].low in _EDGE_SINGLE:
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


def _ambiguous(toks: list[_Tok], idx: list[int]) -> bool:
    """One intent that hides a step boundary or a retraction scope: we cannot tell, so do not guess.

    "choose project ORBIT open shot sh0040" (two commands, no separator) and
    "open shot sh0040 play it never mind that" (a take-back in the middle of a run-on).
    """
    low = [toks[i].low for i in idx]
    n = len(low)

    for k in range(1, n):
        w = low[k]

        if w in _RUNON_VERBS and low[k - 1] not in _NOT_RUNON_PREV and _is_word(toks[idx[k - 1]]):
            return True

        for ph in _STRONG_MID:
            if tuple(low[k : k + len(ph)]) == ph:
                return True

        if w in ("don't", "dont") or (w == "do" and k + 1 < n and low[k + 1] == "not"):
            return True

        if w == "actually" and low[k - 1] not in ("i", "we", "it", "that", "which"):
            j = k + 1

            while j < n and low[j] in _EDGE_ANY | {"could", "can", "you", "please"}:
                j += 1

            if j < n and low[j] in VERBS:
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
    text = text.replace("\u2019", "'")
    toks = _tokenize(text)
    segs = _split_segments(text, toks)
    len(toks)
    out: list[list[int]] = []
    pending = False
    retracted = False
    ctext = " ".join(t.low for t in toks)
    flips = len(_DROP_RE.findall(ctext))

    if _gibberish(toks):
        return None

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

        if _ambiguous(toks, idx):
            return None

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
