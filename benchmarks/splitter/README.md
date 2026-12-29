# Intent splitter benchmark

For the [six unfamiliar wording experiments](../../docs/design/unfamiliar-wording.md),
run `./benchmarks/splitter/generalization/study.ps1` with the sibling host
environment installed. It compares complete requests, verifies the actions
in the reference app and records elapsed times. For the separate
[public test](../../docs/design/wording-transfer.md), pass
`-MassiveArchive <path>` with the local MASSIVE 1.0 archive. The
[committed results](generalization/results.json) include both comparisons.

For the [local planning study](../../docs/design/fast-path-plan.md), run
`./benchmarks/splitter/fast_path/study.ps1` with the sibling host environment installed.
The default runs the original 206 cases. Add `-Phrases` to compare shared wording
on 230 cases, including 12 new pairs. Add `-InstantScroll` to measure how much
time the offscreen UI spends waiting for rows to scroll into view.

Use `./benchmarks/splitter/fast_path/study.ps1 -Accuracy` by itself to
reproduce the [accuracy comparison](../../docs/design/fast-path-accuracy.md).
It runs 262 QML cases, then scores whole requests in the separate text sets.
Only run it after freezing any new wording. For development, use
`uv run pytest benchmarks/splitter/fast_path` without opening the text sets.
The experimental English rules stay in this benchmark. They are excluded
from the installed package and require no changes to scenario files.

A splitter is a module in `splitters/` exposing `split(text: str) -> list[str] | None`.
Dev cases: `cases.py`. Holdout: `cases_holdout.py` (do not read while building).
Generated typo and noise sets: `cases_typos.py` (see "Typo and noise sets"; it is built from the holdout too, so do not read it while building).

Run from the clewkit root:

    uv run python -m unittest discover -s benchmarks/splitter -t . -v
    uv run python -m benchmarks.splitter.report [--set NAME] [--splitter NAME] [--failures N]

`splitters/naive.py` is a deliberately naive splitter that proves the harness works.
`splitters/rules_fuzzy.py` is the spelling-tolerant rules splitter. It has no hand-written domain or verb lists: library
words, wordfreq, identifier shapes and the closed grammar pack in `spelling/lang_en.py` supply them, and
`spelling/lexicon.py` says which words are verbs (library verbs, plus lemminflect when installed:
`uv run --with wordfreq --with lemminflect ...`). `splitters/rules_fuzzy_v1.py` is its stdlib-only hand-list ancestor,
kept for comparison.
("baseline" is reserved for a later splitter.)

## Contract

- Return the ordered intents; `None` means too unclear to split safely.
- Each intent keeps the user's words in original order and casing. Never rename, never add words.
- Trim from each intent's edges: whitespace, punctuation, joiners (and, then, and then, after that,
  next, also, once that's done, when that's done) and filler (please, can you, could you, would you,
  um, uh, ok, so, I want you to, I'd like you to, I'd like to, go ahead and, let's, real quick,
  for me). Filler in the middle stays. Matching is case-insensitive; output keeps typed casing.
- List markers (`1.`, `2)`, `-`, `*`) and newlines separate intents.
- Retractions drop the retracted intent: "do A, actually do B" -> [B]; "don't do C, do D instead" -> [D];
  "scratch that" / "forget that" / "never mind that" drop the previous intent; "no wait" /
  "sorry, I mean" / "I mean" replace it. A verbless correction swaps the identifier/status in the
  earlier intent ("open shot sh0040, actually sh0050" -> "open shot sh0050").
- "actually" as emphasis ("I actually want to ...", "that actually has") is not a retraction.
- "and" joining objects of one verb does not split ("shot description and frame range", "sh0040 and sh0050").
- Pronouns stay ("play it"). Unsupported actions (print, approve, delete...) are kept verbatim.
- Truly ambiguous requests expect `None`.

## Decisions beyond the brief

- Sentence/clause punctuation `, ; . ! ?` also separates intents (ASCII only).
- A retraction affects only the immediately previous intent.
- "instead" trailing a replacement is dropped ("don't do C, do D instead" -> "do D").
- If everything is retracted the result is `[]` (clear request, nothing to do), not `None`.
- Empty, whitespace-only or filler-only input returns `None` (nothing to split).
- Balanced quotes at an intent's edge are kept (`open shot "sh0040"`); other edge punctuation is trimmed.
- Words are `[A-Za-z0-9_]+` tokens, lowercased; "I'd" is `i`, `d`.
- Identifiers checked for preservation: `NAME_x_y` style, `sh0040`, UPPERCASE words of 3+ letters, and the phrases "pending review" and "in progress".
- Tier 4 expects `None`; all other tiers expect a list (possibly `[]`).

## Typo and noise sets

Users type badly, so every clean case also gets damaged variants whose gold answer is rebuilt
automatically (`typos.py`, stdlib only, seeded `random.Random(str)` per case/level/attempt, fully
deterministic). The contract is unchanged: intents keep the user's own words as typed, so a typo
stays in the expected output ("paly it", not "play it"). Damaged filler and joiners ("plz", "thne",
"adn") are still expected to be trimmed or used as separators.

Select a set with `--set` on `report` and `compare` (`--holdout` is an alias for `--set holdout`):
`dev`, `holdout`, `typo-dev` (from dev, seed 1), `typo-holdout` (from holdout, seed 2), `id-typos`,
`scramble-dev`, `scramble-holdout`. The e2e report also has `paraphrase` (see `e2e/notes.md`). Typo sets print a per-level breakdown. A recorded splitter with
no answer for a set's texts (`gemma_baseline`) is skipped for that set and the tools say so.
Case ids are `<orig id>~<level>~<n>`; `level_of(case.id)` returns the level.

Word damage: QWERTY neighbor substitution, adjacent swap (play -> paly), dropped letter, doubled
letter, extra neighbor key, missing space between two words inside one intent (open shot ->
openshot), extra space inside a word (rare), random case (OPEN, oPen), missing apostrophe
(don't -> dont), and a table of real misspellings (aslo, adn, teh, thne, hte, jsut, plz, pls, u, ur,
w/, b4, ...). Punctuation damage: repeated marks (`..`, `,,`, `?!`), missing or extra space around
a mark (`sh0040,play`, `sh0040 , play`), comma swapped for a period or semicolon, stray leading
or trailing marks.

Levels: `light` one word damage; `medium` about one per 4 words plus one punctuation damage;
`heavy` about one per 2 words plus two punctuation damages; `punct` punctuation only (1 to 3).

Whole-sentence stress (`SCRAMBLE_*`, score separately): `scramble_keep_joiners` pig-latins every
non-identifier word except joiners and keeps punctuation (play -> ayplay, open -> openway);
`scramble_all` also pig-latins the joiners and removes punctuation; `flat` is lowercase with no
punctuation. Together they show which signal a splitter relies on.

`ID_TYPOS` damages exactly one identifier per case (sh0040 -> sh040, ORBIT -> ORBTI); the
expected output keeps the typo verbatim. Identifiers and the phrases "pending review" / "in
progress" are never damaged in the other sets.

Gold-answer rules: expected intents must be whole-word substrings of the clean input (cases that
need a rewrite, such as "open shot sh0040, actually sh0050" -> "open shot sh0050", yield no
variants); damage is applied to words and gaps and the expected intents are rebuilt from the same
damaged pieces; tier 4 stays `None`. A damaged word that becomes another word from the
meaningful lists (verbs, joiners, filler, take-backs, negations, hedges; `typos.MEANINGFUL`) is
rejected, since that changes the meaning.

## Simplification contract

Stage after splitting: reduce each intent to a small record. No simplifier is built yet; this
section, `simplify_gold.py` (dev) and `simplify_gold_holdout.py` (do not read while building)
define the target. Contract for a future `simplify(intent: str) -> dict` in `simplifiers/`
(a module exposing `simplify`; `SKIP_REASON` skips it):

    {"verb": str, "object": str, "value": str, "ids": list[str]}

- `verb`: the user's verb, lowercase base form, typos corrected to the intended English word
  ("paly" -> play, "opened" -> open). A particle that belongs to the verb is part of it
  ("look at", "bring up"). Never a synonym: print stays print (not read or show), display stays
  display, choose stays choose. Mapping to app actions is a later stage.
- `object`: the user's own words for the thing acted on, in order, typos kept. Lowercase except
  identifiers, which keep their typed case. Leading articles and possessives (the, a, an, this,
  that, my, its) are dropped, as are the indirect "me" ("show me the list of shots" -> "list of
  shots") and the filler "again" and "for me" anywhere in the object. Articles in the middle stay
  ("status of the newest take"). Pronouns stay ("it"). Empty string if none.
- `value`: the target of set/change/mark style intents ("set the task status to pending review" ->
  object "task status", value "pending review"; "mark the task X as done" -> value "done"). The
  linking word (to, as) is dropped. Otherwise "".
- `ids`: identifiers exactly as typed, in order: NAME_x_y, sh0040, v002, project names (ORBIT, NOVA),
  PDF, and quoted strings with their quotes (`"ORBIT"`). A word in an all-caps sentence is not an id
  just because it is upper case ("OPEN SHOT sh0040" -> ids [sh0040]).

Odd cases, decided:

- Filler before the verb is skipped: "I actually want to play it" and "I actually want you to read
  the notes" -> verb play / read.
- "actually" mid-intent stays in the object ("version that actually has the notes").
- A wh-question has no verb: "What's the frame range of sh0010" -> verb "what's" (as typed),
  object "frame range of sh0010".
- Compound objects stay whole: "notes and status of the selected version", "sh0040 and sh0050".
- "and" is not split further; one intent is one record.
- Case is ignored for the verb ("OPEN SHOT sh0040" -> open).

Typo variants (`typos.carry_simple_gold`, `SIMPLE_TYPO_DEV`, `SIMPLE_TYPO_HOLDOUT`): each variant is
replayed with its own seeds to recover the exact word damage. The verb stays the clean verb ("paly it"
-> play); object and value use the damaged words, lowercased; ids never change. A variant is skipped
(not guessed) when a missing space merges words from different roles: "openshot sh0010" (verb merged
with object) and "theshot list" (a dropped word merged with an object word) have no single right
answer. A merge inside one role ("jobmonitor") is kept: object "jobmonitor".

Scoring (`python -m benchmarks.splitter.simplify_report [--simplifier NAME] [--failures N]`): sets
clean-dev, clean-holdout, typo-dev, typo-holdout; columns exact record, verb, object, value, ids,
"kept" (verb not renamed: the gold verb, a word the user typed, or a close spelling of one) and p50
ms. The report also scores the recorded Gemma baseline: for clean cases where its split count equals
the expected count, its first word(s) against the gold verb, with the list of renamed verbs.
