# Intent splitter experiments

See [Intent splitting and matching results](intent-splitter-results.md) for the measured outcomes.

## The owner's words

> A local LLM does a poor job of splitting an artist's or a user's intent, which could be a
> block of text that has many, many steps. They could say do this and then do that and then
> do this and then do that and then do this. It should be able to split that up very easily
> into a list of strings of intents, and ideally within the same call, split it but then also
> simplify the wording while retaining verb and noun and identifiers. It shouldn't be renaming
> "print the version" to "select the version". We need a splitting mechanism that is fast,
> ideally deterministic, that always splits correctly while preserving the user's intent.

> Build from the ground up. Really isolated tests that are just simple, that can be iterated
> on thousands of times without consuming AI tokens, very quickly and cheaply. Give it example
> inputs of what a user working on host would write: combinations built from the scenario
> titles, shorter or longer, some really big, with humanisms. A user says to do one thing and
> retracts it mid-sentence: "do A, actually I want you to do B and then do C, or actually
> don't do C, do D instead". From simple to complex we need very high quality output, fast.
> Do everything but the LLM for now. If the LLM is tested, keep those tests small.

## Why the last run failed

Gemma did two jobs in one call: it split the request and reworded each part into a menu
action. Every bad row in `clewkit-capability-validation/THREE-WORKTREE-STATS-PLAN.md` comes
from the rewording ("print" became "read", "approve" became "read status", "contact sheet"
vanished). These experiments keep the two jobs apart:

1. **Split**: return pieces of the user's own text, and nothing else.
2. **Simplify**: pull the verb, object and identifiers out of each piece. Never write new words.
3. **Match** (outside these experiments): map the verb to a Gherkin action through a reviewed
   list, or refuse.

## Shared groundwork (build first)

Everything lives in `benchmarks/splitter/` in clewkit. It has no Qt, no network, no model
calls and no host import. It reads the scenario files only once, to export a frozen
vocabulary file. The whole suite must run in seconds with `python -m unittest`.

### 1. Vocabulary export

`export_vocab.py` reads `host/scenarios/*.feature` and writes `vocab.json` with:

- actions as verb plus object, taken from the When and Then lines ("open shot", "play
  version", "set task status", "add review note", "submit review job");
- identifiers and their shapes (`ORBIT`, `sh0040`, `ORBIT_sh0040_anim`, `pending review`);
- a short list of **unsupported** verbs and objects that sound close (print, approve, flag,
  delete, export, archive, restore, sort, contact sheet, trailer). Splitting must keep them
  exactly as written so the match step can refuse them later.

The file is checked into git. Tests use the file, not the scenarios, so they stay fast and stable.

### 2. Request generator with gold answers

`generate.py --seed N --count K` builds requests from the vocabulary and writes each request
with its expected answer. The generator builds the text, so it knows the correct answer
without any human or model labeling.

Each case is:

```json
{"id": "t3-00412", "tier": 3, "text": "open sh0040, actually no, open sh0050 and then play it",
 "gold": [{"span": "open sh0050", "verb": "open", "object": "shot", "ids": ["sh0050"]},
          {"span": "play it", "verb": "play", "object": "it", "ids": []}],
 "dropped": ["open sh0040"], "unsure": false}
```

Rule: every `span` is an exact substring of `text`. Gold never contains a word the user didn't type.

Tiers, from simple to hard:

| Tier | What it covers | Example |
|---|---|---|
| 0 | One action, plain | "open shot sh0040" |
| 1 | Two or three actions, clear joiners | "pick ORBIT, then open sh0040 and play the latest version" |
| 2 | Long chains of 5 to 12 actions, mixed joiners, commas, line breaks, numbered lists | "1. open ORBIT 2. go to sh0040 3. ..." |
| 3 | Humanisms: filler, politeness, retractions, replacements | "could you um open sh0040, actually no, sh0050, then play it, actually don't play it, add a note about lighting instead" |
| 4 | Genuinely unclear | "open the shot, or maybe the version, not sure" → `unsure: true` |

Phrasing parts the generator mixes:

- joiners: "and", "then", "and then", "after that", "next", "once that's done", ";", ",", newline, numbered and bulleted lists;
- a non-joining "and" inside one action ("look at the description and frame range", "pick
  shots and versions" should not split when the scenario treats it as one look);
- fillers: "please", "can you", "um", "I want you to", "go ahead and", "real quick";
- retractions: "actually", "no wait", "scratch that", "sorry, I mean", "instead", "don't do X, do Y", "not X but Y", "forget the last part";
- word-only changes: "sh0040" vs "shot 40" vs "shot sh0040"; "the anim task" vs "ORBIT_sh0040_anim";
- unsupported verbs placed anywhere in a chain.

**Avoid grading the generator against itself.** Group the phrasing parts into families and
hold some families out of anything that is tuned or trained. Report results on held-out
families separately.

### 3. Hand-written cases

`cases/hand.jsonl` holds about 100 requests written by a person, in the same format. Start
with the 151 recorded requests from the capability run and add the owner's own wording. This
set is never used for tuning. It's the honest check.

### 4. Scorer

`score.py` runs any splitter against any case file and reports by tier:

- **exact**: the list of spans matches gold in order;
- **count**: the right number of pieces;
- **verbatim**: every piece is a substring of the input (must be 100%);
- **verb kept**: the verb of each piece is one the user typed (must be 100%);
- **ids kept**: every identifier survives unchanged (must be 100%);
- **retraction**: dropped parts are dropped and replacements are kept;
- **unsure honesty**: a wrong answer is worse than `unsure`. Count "wrong and confident" separately. That's the number to drive to zero;
- **speed**: p50 and p99 milliseconds per request.

It prints the failing cases with a short diff, so each iteration ends with clear next fixes.

### Pass bar

| Measure | Tiers 0 to 2 | Tier 3 | Tier 4 |
|---|---|---|---|
| exact | at least 99.5% | at least 95% | n/a |
| wrong and confident | 0 | at most 1% | 0 |
| verbatim, verb kept, ids kept | 100% | 100% | 100% |
| `unsure` flagged | - | the rest | at least 95% |

---

## Experiment 1: rule-based splitter

**Idea.** Hand-written rules split the text and resolve retractions. They give the same
answer every time, run in under a millisecond, and can only return pieces of the input.

**Pieces.**

1. **Normalize without changing words**: keep a map from cleaned positions to original
   positions so spans always point back to the user's text.
2. **Hard breaks**: newlines, list markers, ";", "then", "and then", "after that", "next".
3. **Soft breaks**: "," and "and". Split only when a known action verb comes next. Start with
   a verb list from `vocab.json` plus common verbs (pure Python, no tagger). Add spaCy's small
   English model in a second pass only if the verb list keeps missing verbs, and compare both.
4. **Filler trim**: strip leading "please", "can you", "um" and similar from the edges of a
   span. Nothing inside a span is removed.
5. **Retraction pass** over the list of pieces:
   - "actually / no wait / sorry I mean / scratch that + X": X replaces the piece before it.
     If X has no verb ("actually sh0050"), keep the earlier verb by span reference and swap
     only the identifier. The span still points at "sh0050". The verb comes from the earlier span.
   - "don't do X, do Y" or "not X but Y": drop X and keep Y.
   - "forget the last part": drop the piece before it.
   - "X instead" with no earlier match, or an "actually" that is only emphasis ("I actually
     want to open it"): no change. Mark `unsure` only when the rule can't tell.
6. **Unsure rules**: "or maybe", "not sure", two retractions that disagree. Return `unsure`
   with the pieces so far.

**Steps.**

1. Tier 0 and 1 rules. Run the scorer. Fix until it passes.
2. Tier 2 lists and long chains.
3. Tier 3 retractions, one rule per family, each with its own small unit tests.
4. Tier 4 unsure rules.
5. Run on held-out families and the hand-written set. Record the gap.

**Cost.** None beyond CPU time. Thousands of cases per second.

**Risk.** Rules get brittle on wording nobody wrote a rule for. The held-out score shows
whether that's happening. Keep a rule log: each new rule names the failing case it fixed.

## Experiment 2: small boundary-tagging model

**Idea.** A tiny model labels each word as the start of an action, inside an action, filler,
or retracted. It's the same kind of task as splitting sentences, so a small model should learn
it well. It returns labels, not text, so it can't rename anything.

**Pieces.**

1. **Labels**: `B` (starts an action), `I` (inside), `O` (filler or joiner), `R` (retracted or
   dropped). The generator writes them along with the gold answer.
2. **Model**: start with a very small BERT-style model (about 4M parameters, for example
   `prajjwal1/bert-tiny`). Try `distilbert-base-uncased` only if the tiny model misses the bar.
   Download it once and run offline after that.
3. **Training data**: 20k to 50k generated cases from the training families only.
4. **Training**: CPU, a few minutes per run. No AI service calls.
5. **Decode**: turn labels into spans with the original text positions. Fill identifiers back
   into "actually sh0050" style edits the same way as Experiment 1, or leave that to the rules
   and let the model handle only boundaries and `R`.
6. **Confidence**: if the label score for any boundary is below a threshold, return `unsure`.

**Steps.**

1. Train on tiers 0 to 2 only. Score.
2. Add tier 3. Score on held-out families, which matters most here because the model can
   memorize the generator.
3. Compare with Experiment 1 on the hand-written set, case by case.
4. Try a hybrid: the model places boundaries and the rules handle retractions.

**Cost.** CPU minutes per training run. Inference under 10 ms per request on CPU.

**Risk.** It may learn the generator's habits and look better than it is. Only the held-out
families and the hand-written set count as results.

## Experiment 3: simplify by extraction (verb, object, identifiers)

**Idea.** Turn each piece from Experiment 1 or 2 into a small record. Every field comes from
the piece's own words, so "print the shot list" stays `print` and the match step can refuse it.

**Pieces.**

1. **Identifiers**: regexes built from `vocab.json` shapes (project codes, `shNNNN`,
   `PROJECT_shNNNN_dept`, status names). Also accept loose forms ("shot 40", "the anim task")
   and record both the user's text and the normalized id. Report a loose form as a guess, not a fact.
2. **Verb**: the first action word in the piece, as typed. Store its base form too ("opened" → "open").
3. **Object**: the noun after the verb, as typed ("shot list", "latest version", "contact sheet").
4. **Pronouns**: "it", "that", "this one" stay as typed with `refers_to` pointing at the
   earlier piece. Nothing is filled in silently.
5. **Synonym list** (`synonyms.json`, reviewed by a person): user verb to Gherkin verb, for
   example "bring up" → "open", "go to" → "open", "change" → "set". A verb not on the list
   stays unmapped, and the match step refuses it.
6. **Guard**: a check run on every record from any splitter, including an LLM:
   the verb is in the piece or the synonym list, every id is in the input, and the span is a
   substring. Any failure means the record is rejected.

**Steps.**

1. Build it on gold spans first, so its errors are measured apart from splitting errors.
2. Then run it on the Experiment 1 and 2 output.
3. Run the 8 failing rows from the capability run through it. Each must keep the user's verb
   ("print", "approve", "flag", "start", "restore", "make contact sheet") and reach the match
   step as unsupported or as the correct action.

**Cost.** None. Pure Python.

## Experiment 4: LLM limited to cut points (small and capped)

**Idea.** For comparison only. The local model may return only positions in the text and
which pieces to drop. Code rebuilds the pieces from the original text, so the model can't
reword anything. It shows whether a model helps on tier 3 and 4 where rules are weakest.

**Limits.** Local model only (Gemma 4 on Ollama). No paid service. At most 200 fixed cases
(40 per tier), chosen once with a seed. Each reply is cached by a hash of the prompt and
request, so a re-run with an unchanged prompt costs nothing. Run it only after Experiments 1
to 3 have results, and at most once per prompt change.

**Pieces.**

1. llama.cpp grammar (GBNF) or Ollama's JSON schema output: `{"cuts": [int], "drop": [int], "unsure": bool}`.
2. The rebuilt pieces go through the same scorer and the Experiment 3 guard.

**Steps.**

1. One run on the 200 cases. Compare per tier with Experiments 1 and 2.
2. If it wins only on tier 3 or 4, consider using it as a fallback just for requests the rules mark `unsure`.

**Cost.** About 3 minutes of local model time per run, then cached.

## What not to test here

- **Embeddings for splitting.** An embedding model scores how alike two texts are. It doesn't
  find boundaries. Embeddings stay in ranking, after the split, with a strict cutoff.
- Ranking, the UI, and the QML shell. Hook the winner back into
  `benchmarks/split_requests.py` only once it passes the bar on its own.

## Order of work

1. Shared groundwork: vocabulary export, generator, hand-written set, scorer.
2. Experiment 1 and Experiment 3 together, since rules plus extraction is the likely winner.
3. Experiment 2, compared against 1 on held-out families.
4. Experiment 4, once, capped.
5. Replay the 151 recorded requests with the winner through the capability gate.

## Status

- 20 December 2026: plan written.
- 20 December 2026: first step built as plain unit tests in `benchmarks/splitter/` (168 dev
  cases, 79 hidden holdout cases, raw input to raw output). Holdout results, "intent kept"
  meaning right count, the user's verb and identifiers kept, and None when unclear:
  Gemma 4 baseline 26.6% (5.1% exact), rules 94.9%, spaCy 92.4%, embeddings 91.1%.
  Rules beat the baseline on 54 holdout cases and lost on none. Their 4 misses are all
  unclear requests that should return None. Run `python -m benchmarks.splitter.compare --holdout`.
  Caveat: an AI wrote both case sets; real user wording is still needed.
- 20 December 2026: typo sets made by code (`typos.py`), a typo-tolerant splitter
  (`rules_fuzzy`), a generic spelling fixer (`spelling/`, needs `wordfreq`), step labels
  (`step_gold*.py`) and an end-to-end test (`e2e/`). Hidden-set "case right" for the whole
  chain, Gemma + current retrieval → rules_fuzzy + spelling + ngram matcher with verb and
  object gates: clean 62.7% → 95.5%, near-miss 35.0% → 92.5%, typos 91.2% (Gemma not
  recorded on all typo cases). Unsupported requests that ran a step on the hidden clean set:
  12 → 0. Known gaps: rules_fuzzy uses hand-written guard lists; some supported verbs
  ("check", "start") are wrongly refused by the verb gate; one wrong-meaning spelling fix
  ("wnat" → "want"). Run `uv run --with wordfreq python -m benchmarks.splitter.e2e.report --holdout`.
- 20 December 2026: gaps settled on dev cases only. rules_fuzzy no longer uses hand-written
  domain lists (old version kept as `rules_fuzzy_v1.py`); verbs come from the scenario library
  and `lemminflect`. The spelling fixer keeps real words ("playback", "loop") and flags short-word
  ties. Hidden-set "case right", rules_fuzzy + spelling + ngram: clean 97.0%, near-miss 95.0%,
  typos 92.6% (v1: 97.0%, 95.0%, 92.1%). Unsupported requests that ran a step: 0/23 clean,
  2/41 near-miss, 0/179 typos. Run
  `uv run --with wordfreq --with lemminflect python -m benchmarks.splitter.e2e.report --holdout --splitters gemma_baseline rules_fuzzy`.
  Next: the same 151 requests through clewkit's planner and the QML shell, like the
  three-worktree study, in worktree `clewkit-investigate-splitter`.
- 20 December 2026: real end-to-end run (151 study requests through clewkit's planner and the
  offscreen QML shell, worktree `clewkit-investigate-splitter`, run dir
  `host-investigate-parity/.local/splitter-e2e-20261220-145245/`). Exact supported / clean
  refusals / unsupported that ran UI / silent: Gemma, gates off 72/75, 62/76, 13, 1 (reproduced);
  Gemma, gates on 54/75, 68/76, 8, 0; new splitter, old capability check 4/75, 76/76, 0, 0;
  new splitter, gates 25/75, 72/76, 2, 2. The gates refuse paraphrased verbs ("pull up",
  "kick off", "watch") that the AI-written benchmark cases rarely used. The old capability
  check accepts only intents worded like the step, so raw user wording never passes it.
  The benchmark numbers above did not carry over. Next: paraphrase dev cases and a gate redesign.
- 20 December 2026: same QML run with the `flex` matcher (pass / refuse / ask), parameters
  frozen: 33/75 supported (36/75 after confirming asks), 75/76 clean refusals, 0 unsupported
  ran UI, 1 silent ("Select every shot": step already satisfied). Gemma reference 72/75, 62/76,
  13, 1. Main losses: wording far from the step ("comment" for note, "kick off a review run"),
  questions that imply a step ("What frame range does sh0040 have?"), and close steps in other
  scenarios (pick-shot versus open-orbit-shot). Run dir
  `host-investigate-parity/.local/splitter-e2e-flex-20261220-155325/`.
- Decided: split and simplify are separate steps; output words must come from the user's text;
  LLM tests are capped and local only.
- Open: whether spaCy is worth adding over a plain verb list (Experiment 1 step 3 measures this).
