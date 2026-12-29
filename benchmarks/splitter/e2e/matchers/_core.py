"""Shared machinery for the matchers: the scenario library, its search index, cached features.

Nothing here is specific to one matcher. Everything is generic: step verbs and objects are read
from each step's Gherkin text, never from hand-written per-step lists.
"""

from __future__ import annotations

import dataclasses
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache, lru_cache
from pathlib import Path
from typing import ClassVar, TypedDict, cast

from numpy.typing import NDArray

os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np
from benchmarks.host_fixture import HOST_ROOT

from clew.config import RankingConfig
from clew.index import _STOPWORDS, Embedder, SearchIndex
from clew.index import _stemmer as _snowball
from clew.loader import load_library

from ...simplifiers.rules_simple import base_verb, simplify
from ...spelling.fixer import get_fixer
from ...spelling.lang_en import ENGLISH, LanguagePack

SCENARIOS = Path(os.environ.get("CLEW_HOST_SCENARIOS") or HOST_ROOT / "scenarios")

_TOKEN = re.compile(r"[A-Za-z0-9_]+")
_ID_LIKE = re.compile(r"[A-Za-z]+_[A-Za-z0-9_]+|\w*\d\w*|[A-Z]{3,}")
_EXTRA_STOP = frozenset(["me", "again", "actually", "just", "now", "up", "out"])
_CUT = frozenset(["and", "about", "but", "or", "then"])

_WORDPOS = re.compile(r"[A-Za-z0-9_]+(?:'[A-Za-z]+)?")

DEFAULT_RETRIEVAL = {
    "min_keyword": RankingConfig().min_keyword,
    "min_coverage": RankingConfig().min_coverage,
    "min_meaning": RankingConfig().min_meaning,
    "meaning_floor": RankingConfig().meaning_floor,
    "w_keyword": RankingConfig().weights.keyword,
    "w_meaning": RankingConfig().weights.meaning,
}

VERB_DEFAULTS = {"tau_verb_action": 0.85, "tau_verb_look": 0.75, "verb_template": "to {}"}
OBJ_DEFAULTS = {"tau_obj": 0.70}


class Params(TypedDict, total=False):
    min_keyword: float
    min_coverage: float
    min_meaning: float
    meaning_floor: float
    w_keyword: float
    w_meaning: float
    tau_verb_action: float
    tau_verb_look: float
    verb_template: str
    tau_obj: float
    min_ngram: float
    min_phrase: float
    tau_obj_syn: float
    floor_ctx: float
    tau_ctx_look: float
    tau_ctx_action: float
    floor_assign: float
    ask_verb: float
    ask_ctx: float
    wn: bool
    wn_key: str
    wn_thr: float
    wn_level: int
    sim: bool
    sim_pass: float
    sim_ask: float
    learn: bool
    learn_pass: float
    learn_ask: float
    mem_verb: bool


@dataclass(frozen=True)
class Parsed:
    """An intent reduced to the pieces the gates compare."""

    verb: str
    object_words: tuple[str, ...]  # object + value content words
    phrase: str  # "verb object", ids removed (for phrase embedding)
    question: bool = False  # starts with a wh-word: it only asks to see something
    has_value: bool = False  # "... to pending review", "... as in progress"


@dataclass(frozen=True)
class StepInfo:
    ref: str  # "scenario/step"
    doc: int  # row in the index
    action: str
    look: str
    verb: str  # primary verb: the action's, else "look at"
    verbs: tuple[
        str, ...
        # the primary verb, plus the verb the author put first in the step's id ("start-task" ->
        # start)
    ]
    verb_kind: str  # "action" or "look"
    phrase: str  # "verb object" of the primary sentence
    words: frozenset[
        str
    ]  # stems of the content words of the step's whole index text (id, action, look, tip, facts)
    word_list: tuple[str, ...]  # the same words, unstemmed


@dataclass
class Feat:
    kw: NDArray[np.float32]  # raw BM25 over every doc
    kw_norm: NDArray[np.float32]
    cov: NDArray[np.float32]
    sem: NDArray[np.float32] | None
    ms: float  # time it took to compute (retrieval cost, charged to each matcher)


class Core:
    """The scenario library, the index, and caches. One per process (see `get_core`)."""

    def _index_steps(self) -> list[StepInfo]:
        """Describe every step of the index in the terms the gates compare."""
        steps: list[StepInfo] = []

        for doc_i, doc in enumerate(self.index.docs):
            if doc.level != "step":
                continue

            step = self.library[doc.scenario].step(doc.step_ids[0])
            text = step.action or step.look or ""
            verb = _verb_of(text)
            kind = "action" if step.action else "look"
            sent = re.sub(r"^the user\s+", "", text.strip())
            rec = simplify(sent)
            obj_words = content_words(_strip_slots(rec["object"]), cut=False)
            # every word the index knows about the step: its id, action, look, tips and facts
            words = content_words(
                _strip_slots(re.sub(r"\bthe user (looks at )?", " ", doc.text)), cut=False
            )
            steps.append(
                StepInfo(
                    f"{doc.scenario}/{step.id}",
                    doc_i,
                    step.action or "",
                    step.look or "",
                    verb,
                    _step_verbs(verb, step.id, doc.text if kind == "look" else ""),
                    kind,
                    " ".join([verb, *obj_words]),
                    frozenset(stem(w) for w in words),
                    tuple(words),
                )
            )

        return steps

    def _with_class_verbs(self) -> list[StepInfo]:
        """Give each step the verbs of every other step with the same shape."""
        classes: dict[str, list[str]] = {}

        for s in self.steps:
            classes.setdefault(self._shape(s), []).extend(s.verbs)

        steps = [
            dataclasses.replace(s, verbs=tuple(dict.fromkeys(classes[self._shape(s)])))
            if self._shape(s) != "other"
            else s
            for s in self.steps
        ]

        return steps

    def __init__(self, scenarios: Path = SCENARIOS, model: str | None = None) -> None:
        self.library = load_library(str(scenarios))
        model = model or os.environ.get("CLEW_BENCH_MODEL")  # experiments: another fastembed model
        self.embedder = Embedder(model) if model else Embedder()
        self.index = SearchIndex.build(self.library, embedder=self.embedder)
        self.defaults = RankingConfig()
        self.steps = self._index_steps()

        # a look step is satisfied by any verb the library's authors used for looking: "look
        # at", and the first
        # word of each look step's id ("check-review", "read-shot-frames", "inspect-shot-list")
        # ... and a step that assigns a value ("sets the task status to in progress") by any
        # verb the library uses
        # for such steps ("sets", "changes")
        if os.environ.get("CLEW_STEP_VERB_CLASSES", "1") == "1":
            self.steps = self._with_class_verbs()

        self.step_docs = np.array([s.doc for s in self.steps])
        self._feat: dict[str, Feat] = {}
        self._emb: dict[str, NDArray[np.float32]] = {}
        self._emb_ms: dict[str, float] = {}
        self._cos: dict[tuple[str, str], float] = {}
        self._verb_cache: dict[tuple[str, str, str], float] = {}
        self._obj_cache: dict[tuple[tuple[str, ...], str], tuple[float, str]] = {}
        self._cand_cache: dict[tuple[str | float, ...], list[tuple[StepInfo, float]]] = {}
        self._grams: list[dict[str, float]] | None = None
        self._idf: dict[str, float] = {}
        self._phr_cache: dict[str, list[str]] = {}
        self._target_cache: dict[str, str] = {}
        self._ids_cache: dict[str, frozenset[str]] = {}
        self._lib_stems: frozenset[str] | None = None
        self._wn_cache: dict[tuple[str, str], dict[str, float]] = {}
        self._kind_cache: dict[str, set[str]] = {}

    @staticmethod
    def _shape(step: StepInfo) -> str:
        """Return `look` (observes), `assign` (sets a value, "... to in progress") or `other`."""
        if step.verb_kind == "look":
            return "look"

        sentence = re.sub(r"^the user\s+", "", step.action.strip())

        return "assign" if simplify(sentence)["value"] else "other"

    # -------------------------------------------------------------- features

    def feat(self, text: str) -> Feat:
        got = self._feat.get(text)

        if got is None:
            t0 = time.perf_counter()
            kw = self.index.keyword_scores(text)
            best = float(np.max(kw))
            kw_norm = kw / best if best > 0 else np.zeros_like(kw)
            cov = self.index.keyword_coverage(text, kw)
            vec = self.index.embed_queries([text])
            sem = self.index.meaning_scores(vec)[0] if vec is not None else None
            got = self._feat[text] = Feat(kw, kw_norm, cov, sem, (time.perf_counter() - t0) * 1000)

        return got

    def embed(self, texts: list[str]) -> NDArray[np.float32]:
        """Unit vectors (document mode, so comparisons are symmetric), cached per text."""
        missing = [t for t in dict.fromkeys(texts) if t not in self._emb]

        if missing:
            t0 = time.perf_counter()
            vecs = self.embedder.embed_documents(missing)
            per = (time.perf_counter() - t0) * 1000 / len(missing)

            for t, v in zip(missing, vecs, strict=False):
                self._emb[t], self._emb_ms[t] = v, per

        return np.vstack([self._emb[t] for t in texts])

    def cos(self, a: str, b: str) -> float:
        key = (a, b) if a <= b else (b, a)
        got = self._cos.get(key)

        if got is None:
            va, vb = self.embed([a, b])
            got = self._cos[key] = float(va @ vb)

        return got

    def ngram_scores(self, text: str) -> NDArray[np.float32]:
        """Character 2+3-gram TF-IDF cosine of `text` with every step doc.

        This tolerates typos.
        """
        if self._grams is None:
            docs = [self.index.docs[s.doc].text for s in self.steps]
            counts = [_grams(d) for d in docs]
            df: dict[str, int] = {}

            for c in counts:
                for g in c:
                    df[g] = df.get(g, 0) + 1

            n = len(docs)
            self._idf = {g: np.log((1 + n) / (1 + k)) + 1.0 for g, k in df.items()}
            self._grams = [self._vec(c) for c in counts]

        q = self._vec(_grams(text))

        return np.array([_dot(q, d) for d in self._grams], dtype=np.float32)

    def _vec(self, counts: dict[str, int]) -> dict[str, float]:
        v = {g: (1 + np.log(c)) * self._idf.get(g, 1.0) for g, c in counts.items()}
        norm = float(np.sqrt(sum(x * x for x in v.values()))) or 1.0

        return {g: x / norm for g, x in v.items()}

    def embed_cost(self, texts: list[str]) -> float:
        return sum(self._emb_ms.get(t, 0.0) for t in texts)

    # -------------------------------------------------------------- shared retrieval

    def _score_steps(self, text: str, p: Params) -> tuple[NDArray[np.bool_], NDArray[np.float32]]:
        """Mark which steps `text` accepts and how strongly it matches each one."""
        f = self.feat(text)
        # wanna-split: ignore[WS213]  # the helper is already this scoring step
        d = self.step_docs
        kw, cov = f.kw[d], f.cov[d]
        accepted = (kw >= p["min_keyword"]) & (cov >= p["min_coverage"])
        w_kw, w_sem = p["w_keyword"], p["w_meaning"]
        strength = f.kw_norm[d]

        if f.sem is not None:
            sem = f.sem[d]
            accepted = accepted | (sem >= p["min_meaning"])
            sem_norm = np.clip((sem - p["meaning_floor"]) / (1 - p["meaning_floor"]), 0.0, 1.0)
            strength = (w_kw * f.kw_norm[d] + w_sem * sem_norm) / ((w_kw + w_sem) or 1.0)

        return accepted, strength

    def candidates(self, text: str, p: Params) -> list[tuple[StepInfo, float]]:
        """Accepted steps, best first, as clewkit's `_retrieve` scores them.

        accepted = (bm25 >= min_keyword and coverage >= min_coverage) or cosine >= min_meaning
        strength = (w_kw * kw_norm + w_sem * sem_norm) / (w_kw + w_sem)
        """
        ckey = (
            text,
            p["min_keyword"],
            p["min_coverage"],
            p["min_meaning"],
            p["meaning_floor"],
            p["w_keyword"],
            p["w_meaning"],
        )
        hit = self._cand_cache.get(ckey)

        if hit is not None:
            return hit

        accepted, strength = self._score_steps(text, p)

        order = [i for i in np.argsort(-strength, kind="stable") if accepted[i]]
        out = self._cand_cache[ckey] = [(self.steps[i], float(strength[i])) for i in order]

        return out


@dataclass
class Pick:
    """A matcher's answer: a step ref or a refusal, with its reason and cost.

    The ref is "scenario/step"; None means refuse.
    """

    step: str | None
    why: str = ""
    ms: float = 0.0
    detail: dict[str, object] = field(default_factory=dict)
    ask: bool = False  # `step` is only the best guess: confirm with the user before running it


class Matcher:
    """Base class. Subclasses set `name`, `DEFAULTS` and implement `pick`."""

    name = "?"
    DEFAULTS: ClassVar[dict[str, object]] = {}

    def __init__(self, core: Core | None = None, **params: object) -> None:
        self.core = core or get_core()
        unknown = set(params) - set(self.DEFAULTS)

        if unknown:
            raise TypeError(f"{self.name}: unknown parameter(s) {sorted(unknown)}")

        self.p = cast(Params, {**self.DEFAULTS, **params})

    def pick(self, intent: str) -> Pick:  # pragma: no cover
        raise NotImplementedError


def stem(word: str) -> str:
    return _snowball.stem_words([word.lower()])[0]


def osa(a: str, b: str) -> int:
    """Optimal string alignment distance (insert, delete, substitute, adjacent swap)."""
    if a == b:
        return 0

    prev2, prev = None, list(range(len(b) + 1))

    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)

        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))

            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb and prev2 is not None:
                cur[j] = min(cur[j], prev2[j - 2] + 1)

        prev2, prev = prev, cur

    return prev[-1]


def typo_close(a: str, b: str) -> bool:
    """Two words that differ like a typo would: one edit (two for long words), 4+ letters."""
    if min(len(a), len(b)) < 4:
        return False

    return osa(a, b) <= (2 if min(len(a), len(b)) >= 8 else 1)


def content_words(text: str, *, cut: bool = True) -> list[str]:
    """Lowercase content words: no stopwords, no identifiers, no slots; cut at 'and' / 'about'."""
    out = []

    for tok in _TOKEN.findall(text):
        low = tok.lower()

        if cut and low in _CUT:
            break

        if _ID_LIKE.fullmatch(tok) or low in _STOPWORDS or low in _EXTRA_STOP or len(low) < 2:
            continue

        out.append(low)

    return out


def _strip_slots(text: str) -> str:
    return re.sub(r"<[^>]*>|\"[^\"]*\"", " ", text)


def _grams(text: str) -> dict[str, int]:
    out: dict[str, int] = {}

    for tok in _TOKEN.findall(text.lower()):
        if tok in _STOPWORDS:
            continue

        padded = f" {tok} "

        for n in (2, 3):
            for i in range(len(padded) - n + 1):
                g = padded[i : i + n]
                out[g] = out.get(g, 0) + 1

    return out


def _dot(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a

    return sum(x * b.get(g, 0.0) for g, x in a.items())


@lru_cache(maxsize=1)
def _real_word() -> Callable[[str], bool] | None:
    """Check with wordfreq whether a word is already real English.

    It is None when wordfreq is not installed.
    """
    try:
        return get_fixer().is_real
    except Exception:
        return None


def _lemma(word: str) -> str:
    try:
        # NOTE: `lemminflect` is not a project dependency; only this code path needs it.
        from lemminflect import getLemma

        got = getLemma(word, "VERB")

        if got:
            return got[0]
    except Exception:
        # NOTE: lemminflect is not a required dependency, so fall back to the rule-based lemmatizer.
        pass

    return base_verb(word) or word


def _lang() -> LanguagePack:
    return ENGLISH


def _frame(text: str) -> list[tuple[str, int]]:
    """(words as (lowercase, start) after the polite frame, is it a question).

    Drops leading filler and request frames ("please", "can I", "let me", "I'd like to") using
    the grammar pack.
    """
    lang = _lang()
    toks = [(m.group().lower().replace("\u2019", "'"), m.start()) for m in _WORDPOS.finditer(text)]
    prefixes = sorted(
        {
            tuple(p.split())
            for p in (*lang.filler_phrases, *lang.request_prefixes, *lang.joiner_phrases)
            if p not in ("for me", "then", "and")
        },
        key=lambda t: -len(t),
    )
    i = 0

    while i < len(toks):
        for ph in prefixes:
            if tuple(w for w, _ in toks[i : i + len(ph)]) == ph:
                i += len(ph)

                break
        else:
            break

    toks = toks[i:]

    return toks


def _clean_tail(words: list[str], lang: LanguagePack) -> list[str]:
    """Cut the object at "for me", "please" or a trailing scope phrase.

    Scope phrases are like "for this shot" or "in this project".
    """
    out = []
    low = [w.lower() for w in words]

    for k, w in enumerate(low):
        if w == "please" or (w == "for" and k + 1 < len(low) and low[k + 1] in ("me", "us")):
            break

        if (
            w in lang.prepositions
            and w not in ("the", "a", "an")
            and k + 1 < len(low)
            and low[k + 1] in lang.demonstratives
        ):
            break

        out.append(words[k])

    return out


def _object_text(text: str, start: int, lang: LanguagePack) -> str:
    """Cut the object phrase out of `text`, keeping the original casing."""
    raw_rest = text[start:]
    obj_tokens = _clean_tail(re.findall(r"[A-Za-z0-9_]+", raw_rest), lang)
    obj = _strip_slots(" ".join(obj_tokens))

    return obj


@cache
def parse_intent(text: str) -> Parsed:
    lang = _lang()
    rec = simplify(text)
    is_real = _real_word()
    toks = _frame(text)

    if not toks:
        return Parsed("", (), "")

    words = [w for w, _ in toks]
    question = words[0] in lang.question_words
    i = 0

    if question:
        verb = "look at"
        i = 1
        do_support = len(words) > 1 and words[1] in (
            "do",
            "does",
            "did",
        )  # "what do the notes say": the last word is the verb

        while i < len(words) and words[i] in ("is", "are", "do", "does", "did", "was", "were"):
            i += 1
    else:
        head = words[0]
        i = 1

        if head in lang.light_verbs and i + 1 < len(words) and words[i] in lang.determiners:
            # "take a look at": the noun after the article is the verb, when it can be one
            noun = words[i + 1]

            if (
                noun.isalpha()
                and (is_real is None or is_real(noun))
                and _lemma(noun) == noun
                and noun not in lang.function_all
            ):
                head, i = noun, i + 2
        elif (
            i < len(words)
            and words[i] in ("me", "us")
            and i + 1 < len(words)
            and words[i + 1] in lang.particles
        ):
            i += 1  # "take me to ..."

        if head.isalpha() and (
            (is_real is not None and is_real(head)) or _strong_verb(head, any_verb=True)
        ):
            verb = _lemma(
                head
            )  # a word that is already English is the user's verb: never "corrected"
        else:
            verb = (rec["verb"] or head).lower()

            if " " in verb and head != verb.split()[0]:
                verb = verb.split()[0]

        parts = [verb]

        while (
            i < len(words)
            and words[i] in lang.particles
            and len(parts) < 3
            and words[i] not in lang.determiners
        ):
            parts.append(words[i])
            i += 1

        verb = " ".join(parts) if len(parts) > 1 else verb

        if (
            " " in verb
        ):  # a typo-corrected phrasal verb from the simplifier already holds its particle
            verb = " ".join(dict.fromkeys(verb.split()))

    start = (
        toks[i][1] if i < len(toks) else len(text)
    )  # the original casing matters for id detection
    obj = _object_text(text, start, lang)
    ow = content_words(obj)

    if question and do_support and len(ow) > 1:
        ow = ow[:-1]

    value_words = content_words(rec["value"]) if rec["value"] else []
    words_all = list(dict.fromkeys([*ow, *value_words]))
    phrase = " ".join(
        [verb, *content_words(obj, cut=False), *content_words(rec["value"], cut=False)]
    ).strip()

    return Parsed(verb, tuple(words_all), phrase, question, bool(rec["value"]))


def _is_modifier_word(word: str) -> bool:
    """An adjective or participle that is never a noun ("updated", "selected")."""
    try:
        # NOTE: `lemminflect` is not a project dependency; only this code path needs it.
        from lemminflect import getAllLemmas

        lem = getAllLemmas(word)
    except Exception:
        return False

    return ("ADJ" in lem or ("VERB" in lem and word.endswith(("ed", "ing")))) and "NOUN" not in lem


def _strong_verb(word: str, any_verb: bool = False) -> bool:
    """A word that English knows as a verb (and, unless `any_verb`, never as a noun)."""
    try:
        # NOTE: `lemminflect` is not a project dependency; only this code path needs it.
        from lemminflect import getAllLemmas

        lem = getAllLemmas(word)

        return "VERB" in lem and (any_verb or "NOUN" not in lem)
    except Exception:
        return False


def _verb_of(text: str) -> str:
    """Step verb from its Gherkin sentence: 'the user chooses project ...' -> 'choose'."""
    body = re.sub(r"^the user\s+", "", text.strip())
    verb = (simplify(body)["verb"] or body.split()[0]).lower()
    head, _, particle = verb.partition(" ")
    base = base_verb(head)

    if base is None:
        for suffix in ("es", "s"):
            if head.endswith(suffix) and len(head) > 3:
                base = head[: -len(suffix)]

                break

    return " ".join(p for p in (base or head, particle) if p)


def _step_verbs(primary: str, step_id: str, text: str = "") -> tuple[str, ...]:
    """The Gherkin verb, plus the step id's leading verb if it has one ("start-task").

    For a look step the text may say what the screen does ("the badge shows ..."): that verb counts
    as well.
    """
    found = [primary]
    first = re.split(r"[-_ ]", step_id)[0].lower()

    if first.isalpha():
        real = _real_word()
        found.append(
            _lemma(first) if (real and real(first)) else (base_verb(first) or "")
        )  # "inspect" is not "insert"

    words = re.findall(
        r"[a-z]+", text.lower().split(". ", 1)[-1]
    )  # skip the step id the index text starts with

    for prev, w in zip(["the", *words], words, strict=False):
        # "shows", "displays": a verb the library's author used for looking. Not "notes" in "the
        # updated notes":
        # a word after an article or a modifier is a noun.
        if not w.endswith("s") or not base_verb(w) or base_verb(w) == w:
            continue

        if prev in _lang().determiners or _is_modifier_word(prev):
            continue

        base = base_verb(w)

        if base is not None:
            found.append(base)

    return tuple(dict.fromkeys(v for v in found if v))


@lru_cache(maxsize=1)
def get_core() -> Core:
    return Core()


# ------------------------------------------------------------------- the two gates


def _is_english(word: str) -> bool:
    """Never treat a real English word as a typo of a library verb.

    For example "lock" is not "look".
    """
    real = _real_word()

    return bool(real and real(word.split()[0]))


def verb_score(core: Core, intent_verb: str, step: StepInfo, template: str) -> float:
    """1.0 for the same verb (or stem); else cosine of the two verbs in `template`."""
    key = (intent_verb, step.ref, template)
    got = core._verb_cache.get(key)

    if got is None:
        a = intent_verb
        got = 0.0

        for b in step.verbs:
            if (
                not a
                or a == b
                or stem(a.split()[0]) == stem(b.split()[0])
                or (typo_close(a, b) and not _is_english(a))
            ):
                got = 1.0

                break

            got = max(got, core.cos(template.format(a), template.format(b)))

        core._verb_cache[key] = got

    return got


def object_score(core: Core, words: tuple[str, ...], step: StepInfo) -> tuple[float, str]:
    """Worst match of the intent's object words against the step's words: (score, worst word).

    A word scores 1.0 if the step has it (same stem, or a one-typo spelling), else the best
    embedding cosine to any word of the step. Empty object: 1.0.
    """
    key = (words, step.ref)
    hit = core._obj_cache.get(key)

    if hit is not None:
        return hit

    worst, who = 1.0, ""

    for w in words:
        s = stem(w)

        if s in step.words or any(typo_close(w, o) for o in step.word_list):
            continue

        best = max(core.cos(w, o) for o in step.word_list) if step.word_list else 0.0

        if best < worst:
            worst, who = best, w

    core._obj_cache[key] = (worst, who)

    return worst, who


def run_gates(
    core: Core,
    intent: str,
    cands: list[tuple[StepInfo, float]],
    p: Params,
    *,
    verb: bool,
    obj: bool,
) -> Pick:
    """Every accepted step whose verb (and object) fit the intent passes; the best fit wins.

    Best fit = the weaker of its verb score and object score (a step that matches the verb
    exactly but
    only half the object loses to one that matches the object exactly and the verb closely),
    then the
    retrieval strength. Nothing passing: refuse.
    """
    parsed = parse_intent(intent)
    why = "no accepted step" if not cands else ""
    best: tuple[tuple[float, float], Pick] | None = None

    for step, strength in cands:
        fit = 1.0

        if verb:
            tau = p["tau_verb_action"] if step.verb_kind == "action" else p["tau_verb_look"]
            vs = verb_score(core, parsed.verb, step, p["verb_template"])

            if vs < tau:
                why = f"verb {parsed.verb!r} vs {step.verb!r} ({step.ref}): {vs:.2f} < {tau:.2f}"

                continue

            fit = min(fit, vs)

        if obj:
            os_, who = object_score(core, parsed.object_words, step)

            if os_ < p["tau_obj"]:
                why = f"object word {who!r} not in {step.ref}: {os_:.2f} < {p['tau_obj']:.2f}"

                continue

            fit = min(fit, os_)

        key = (round(fit, 2), strength)

        if not best or key > best[0]:
            best = (key, Pick(step.ref, f"strength {strength:.2f}"))

    return best[1] if best else Pick(None, why)
