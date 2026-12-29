"""Gates that let paraphrases through and keep different actions out.

There are no per-verb or per-step lists.

Retrieval is the char n-gram one of `ngram`, plus every step that holds an identifier the intent
names. What
changes is how the intent and the step are compared:

  * The intent is parsed as a whole (`_core.parse_intent`): a phrasal verb is one unit ("bring
  up", "kick off",
    "go to"), "take a look at" is "look at", polite frames and trailing scope ("for me", "for
    this shot") are
    dropped, and a real English verb is never corrected into another one ("lock" stays "lock",
    never "look").
  * A question ("what's the status of ...", "can I see ...") only asks to see something: it is a
  look intent.
  * Object: every content word must be in the step. A word the library itself uses must match
  exactly (its
    other uses belong to other steps); only a word the library does not use may match by
    meaning. A qualifier
    of another step ("latest" in "play the latest version") passes when the noun it qualifies is
    in the step.
  * Identifiers: an id must have the shape of an id the step takes (sh0040 is a shot, not a
  task); a step that
    holds the id in its examples is a candidate even when its words do not match.
  * Verb, three outcomes. PASS: close to a step verb, or a question, or a value ("... to pending
  review") for a
    step that assigns one. ASK: not close, but the object fits and the verb read in the context
    of the step's own
    object ("pull up the job monitor" next to "look at the job monitor") is near: the best step
    is suggested for
    confirmation. Otherwise REFUSE.
  * Of the steps that pass, the best weakest link (verb, object) wins; a tie goes to the step
  whose own verb the
    user typed ("start the task" -> start-task), then to the one that holds the id, then to
    retrieval strength.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import ClassVar

from ...simplifiers.rules_simple import simplify
from ._core import (
    _ID_LIKE,
    _TOKEN,
    Core,
    Params,
    Parsed,
    Pick,
    StepInfo,
    _is_modifier_word,
    _strip_slots,
    _strong_verb,
    content_words,
    osa,
    parse_intent,
    stem,
    typo_close,
    verb_score,
)
from ._params import FLEX
from .ngram import NGram

# ------------------------------------------------------------------------------ the two gates

_is_modifier = lru_cache(maxsize=None)(_is_modifier_word)


class Flex(NGram):
    """Matcher that gates n-gram candidates on verb, object and identifiers."""
    name = "flex"
    DEFAULTS: ClassVar[dict[str, object]] = dict(FLEX)

    def pick(self, intent: str) -> Pick:
        """Return the gated choice for the intent."""
        out = run_flex(self.core, intent, self._cands(intent), self.p)
        out.ms = self.core.feat(intent).ms

        return out


# Stays here because it needs Flex at import.
Matcher_ = Flex  # colint: ignore[STY-004]


# ------------------------------------------------------------------------------ step facts


def _target(core: Core, step: StepInfo) -> str:
    """The step's own object phrase ("job monitor", "latest version"), from its Gherkin sentence."""
    cache = core._target_cache
    got = cache.get(step.ref)

    if got is None:
        sent = re.sub(r"^the user\s+", "", (step.action or step.look).strip())
        got = cache[step.ref] = " ".join(
            content_words(_strip_slots(simplify(sent)["object"]), cut=False)
        )

    return got


def _library_stems(core: Core) -> frozenset[str]:
    got = core._lib_stems

    if got is None:
        got = core._lib_stems = frozenset(w for s in core.steps for w in s.words)

    return got


def shape(token: str) -> str:
    """The form of an identifier.

    For example "sh0040" -> "a0", "ORBIT" -> "A", "ORBIT_sh0040_anim" -> "A_a0_a".
    """
    out: list[str] = []

    for ch in token:
        c = "A" if ch.isupper() else "a" if ch.islower() else "0" if ch.isdigit() else ch

        if not out or out[-1] != c:
            out.append(c)

    return "".join(out)


def _shapes_agree(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) >= 3 and osa(a, b) <= 1)


def _collect_step_ids(core: Core, step: StepInfo) -> set[str]:
    """Gather the literal ids of the step's sentences and its slots' example values."""
    scenario, sid = step.ref.split("/", 1)
    # wanna-split: ignore[WS201]  # the helper is already this collection
    scen = core.library[scenario]
    st = scen.step(sid)
    vals = {
        t
        for text in (st.action, st.look)
        for t in _TOKEN.findall(text or "")
        if _ID_LIKE.fullmatch(t)
    }

    for slot in st.slots:
        vals |= {str(row[slot]) for row in scen.examples if row.get(slot)}

    return vals


def step_ids(core: Core, step: StepInfo) -> frozenset[str]:
    """Identifiers the step takes, lowercased.

    They are literals in its sentences and the example values of its slots.
    """
    cache = core._ids_cache
    got = cache.get(step.ref)

    if got is None:
        vals = _collect_step_ids(core, step)

        got = cache[step.ref] = frozenset(vals)

    return got


def intent_ids(intent: str) -> list[str]:
    """Return the words of the intent that look like identifiers."""
    return [t for t in _TOKEN.findall(intent) if _ID_LIKE.fullmatch(t)]


def id_relation(core: Core, ids: list[str], step: StepInfo) -> str:
    """How the intent's ids fit the step.

    "none" (no id or the step takes none), "hit" (the step holds this very id), "shape" (same form)
    or "clash".
    """
    have = step_ids(core, step)

    if not ids or not have:
        return "none"

    if any(i.lower() in {h.lower() for h in have} for i in ids):
        return "hit"

    mine = {shape(h) for h in have}

    if any(_shapes_agree(shape(i), s) for i in ids for s in mine):
        return "shape"

    return "clash"


def with_id_candidates(
    core: Core, intent: str, cands: list[tuple[StepInfo, float]]
) -> list[tuple[StepInfo, float]]:
    """Add steps that hold an id of the intent and drop steps taking another form."""
    ids = intent_ids(intent)

    if not ids:
        return list(cands)

    out = [(s, st) for s, st in cands if id_relation(core, ids, s) != "clash"]
    have = {s.ref for s, _ in out}
    out += [
        (s, 0.0) for s in core.steps if s.ref not in have and id_relation(core, ids, s) == "hit"
    ]

    return out


def object_fit(
    core: Core, words: tuple[str, ...], step: StepInfo, p: Params, question: bool
) -> tuple[float, str]:
    """Worst word score and the word. 1.0 = in the step (same stem or one typo)."""
    lib = _library_stems(core)
    worst, who = 1.0, ""

    for k, w in enumerate(words):
        s = stem(w)

        if s in step.words or any(typo_close(w, o) for o in step.word_list):
            continue

        if question and _strong_verb(w) and s not in lib:
            continue  # "what do the notes say": the verb of the question, not an object

        if s in lib:
            if _is_modifier(w) and any(stem(h) in step.words for h in words[k + 1 :]):
                # a qualifier of another step ("latest") in front of a noun this step has
                # ("version")
                continue

            best = 0.0  # the library has its own word for it, and the step does not use it
        else:
            best = max((core.cos(w, o) for o in step.word_list), default=0.0)
            best = best if best >= p["tau_obj_syn"] else min(best, p["tau_obj"] - 0.01)

        if best < worst:
            worst, who = best, w

    return worst, who


def context_score(core: Core, verb: str, step: StepInfo) -> float:
    """Cosine of "verb target" and "step verb target".

    The verb is read in the context of the step's own object.
    """
    tgt = _target(core, step)
    a = f"{verb} {tgt}".strip()

    return max(core.cos(a, f"{b} {tgt}".strip()) for b in step.verbs)


def verb_level(core: Core, parsed: Parsed, step: StepInfo, p: Params) -> tuple[int, float]:
    """(2 pass | 1 ask | 0 no, fit in [0, 1])."""
    a = parsed.verb
    base = verb_score(core, a, step, p["verb_template"])
    look = step.verb_kind == "look"

    if look and parsed.question:
        return 2, 1.0

    if base >= p["tau_verb_look" if look else "tau_verb_action"]:
        return 2, base

    if (
        not look
        and parsed.has_value
        and core._shape(step) == "assign"
        and base >= p["floor_assign"]
    ):
        return 2, max(base, p["tau_verb_action"])

    ctx = context_score(core, a, step) if base >= p["floor_ctx"] else 0.0

    if ctx >= p["tau_ctx_look" if look else "tau_ctx_action"]:
        return 2, ctx

    if base >= p["ask_verb"] or ctx >= p["ask_ctx"]:
        return 1, max(base, ctx - 0.15)

    return 0, base


def _cover(core: Core, parsed: Parsed, step: StepInfo) -> float:
    """Share of the step's own object words that the intent names.

    For example "shot list" for "the list of shots".
    """
    tgt = [stem(w) for w in _target(core, step).split()]
    mine = {stem(w) for w in parsed.object_words}

    return sum(w in mine for w in tgt) / len(tgt) if tgt else 0.0


def _own_verb(step: StepInfo, verb: str) -> bool:
    first = stem(verb.split()[0]) if verb else ""
    own = {stem(step.verb.split()[0]), stem(re.split(r"[-_]", step.ref.split("/", 1)[1])[0])}

    return first in own


def run_flex(core: Core, intent: str, cands: list[tuple[StepInfo, float]], p: Params) -> Pick:
    """Gate the candidates on verb, object and ids and pick the best one."""
    parsed = parse_intent(intent)
    ids = intent_ids(intent)
    cands = with_id_candidates(core, intent, cands)
    why = "no accepted step" if not cands else ""
    best: dict[int, tuple[tuple[float, float, bool, bool, float], str, float]] = {}

    for step, strength in cands:
        lvl, vf = verb_level(core, parsed, step, p)

        if lvl == 0:
            why = f"verb {parsed.verb!r} vs {step.verb!r} ({step.ref})"

            continue

        os_, who = object_fit(core, parsed.object_words, step, p, parsed.question)

        if os_ < p["tau_obj"]:
            why = f"object word {who!r} not in {step.ref}: {os_:.2f}"

            continue

        key = (
            round(min(vf, os_), 1),
            round(_cover(core, parsed, step), 1),
            _own_verb(step, parsed.verb),
            id_relation(core, ids, step) == "hit",
            strength,
        )

        if lvl not in best or key > best[lvl][0]:
            best[lvl] = (key, step.ref, strength)

    if 2 in best:
        return Pick(best[2][1], f"strength {best[2][2]:.2f}")

    if 1 in best:
        return Pick(best[1][1], "ask: verb not close, object fits", ask=True)

    return Pick(None, why)
