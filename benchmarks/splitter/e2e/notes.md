# e2e intent matching: notes

Run (clewkit root): `uv run python -m benchmarks.splitter.e2e.report` (tables), `--tune [--write]`,
`--verbs`, `--failures wrongly_ran`, `--holdout` (owner only; refuses to tune).
Tests: `uv run python -m unittest discover -s benchmarks/splitter -t .`

## Design
text -> splitter (by name) -> optional spelling fixer per intent (`fix(text).text`; "fixer" =
`spelling/fixer.py`, listed only if it imports; today it needs `wordfreq`, which clewkit's env lacks, so
"spell on" rows are not produced) -> matcher (`matchers/<name>.py`) -> step ref or REFUSE.

Step verbs and objects are read from each step's Gherkin ("the user chooses project ..." -> choose;
look-only step -> "look at"). No per-step hand lists. Intent verb/object come from
`simplifiers/rules_simple.simplify`.

## Baseline vs the full planner (`current`)
Same scoring as `_retrieve` (BM25 normalized by the best doc + cosine, default weights/thresholds, accepted if
(bm25 >= min_keyword and coverage >= min_coverage) or cosine >= min_meaning), but: step docs only (no chunk or
scenario specs, no multi-intent alignment), best accepted step wins, no ui/followed factors, no judge, no
state/pins. The Gemma "before" row replays the recorded split and its recorded latency (p50 ~1.2 s).
Gemma was recorded on the 120 near-miss texts (80 dev + 40 holdout; the holdout texts were loaded
programmatically, never printed). Gemma has no recording for typo-dev, so those rows are n/a.

## Scoring
Per gold intent: step ok / wrong step / refuse ok / wrongly ran / wrongly refused. Gold and split intents are
matched by position when counts agree (Gemma paraphrases), else by word overlap >= half. A split intent that
matches no gold intent but runs a step is an "extra" (shown as `+n`). Cases whose gold is None (tier 4) are left
out. Typo-dev gold is carried index by index from the original case (variants rebuilt from the same pieces);
variants whose counts or words do not line up are skipped.
p50 ms = split + spelling + match; retrieval features are cached, so their measured compute time is charged.

## Matchers
- current: baseline above.
- verb_gate: + verb check on each accepted step in rank order (same stem/typo passes; else cosine of the
  two verbs in a template vs a threshold, separate for action and look steps).
- object_gate: + every content word of the intent's object/value (up to "and"/"about"; ids, stopwords ignored)
  must be in the step (stem or one typo) or within a cosine threshold of one of its words.
- tuned: both gates, retrieval thresholds and weights tuned (see `matchers/_params.py`).
- ngram: char 2+3-gram TF-IDF replaces BM25 (typo tolerant); gates as tuned. Equal to tuned on the clean sets; slightly
  better on typos (80.0 vs 78.9 step ok).
- phrase: embed only "verb object" against each step's; gates as tuned. Fewest wrong steps, but slower and lower step ok.

Tuning: coordinate descent on 1263 unique dev intents (dev, near-miss, typo-dev, equal weight per set). Objective:
fewest wrongly ran, then most step ok, but only among settings keeping >= 85% of `current`'s step ok (without a floor
"refuse everything" wins; `--floor` changes it). Dev-only: holdout never read.

## Verb embeddings
Synonyms separate cleanly (to choose/select/pick 0.90-0.92 vs archive/delete/rename/export vs choose 0.62-0.72),
but open/click/look-at/bring-up are only 0.71-0.80 from their step verbs while close~open is 0.81, sort~select 0.77,
rename~change 0.82. Over all dev pairs (17 compatible, 82 incompatible) AUC is 0.90 ("to X"), 0.92 (bare), 0.95
("the user Xs the item"); best single threshold ~89-93% of pairs. Verbs alone cannot do it; the object gate closes the gap.

## Gate changes (generic, from the Gherkin text)
- A step's verbs: the action verb, the verb its id starts with ("start-task" -> start, "check-review" -> check), and for
  look steps the verbs the text itself uses for what the screen does ("the badge shows"). All look steps share
  that set (any of them may be asked as "check", "read", "inspect", "show"); all steps that assign a value
  ("changes/sets the task status to ...") share theirs ("set", "change", "start").
- Step words used by the object gate come from the whole indexed text of the step (id, action, look, tips), not only
  its action line, so "play it in the preview" and "play the latest version" find the play step.
- All steps passing both gates are compared; the best is the one with the highest min(verb score, object score), then
  retrieval strength (before: first passing in retrieval order).
- A verb the user typed that is already real English ("loop") is never corrected to another verb ("look") by the
  simplifier.

## flex: paraphrase-tolerant gates (three outcomes)
`matchers/flex.py` (n-gram retrieval, then the gates below; params `FLEX` in `_params.py`). Dev set `paraphrase`
(`step_gold_paraphrase.py`, 71 supported requests with phrasal verbs, questions and trailing words, 32 unsupported
near-misses; hand-written, never tuned on before) is part of `SET_NAMES`.
- Parse (`_core.parse_intent`, used by every matcher): phrasal verbs are one unit ("bring up", "kick off", "go to";
  particles come from `lang_en.particles`), "take a look at" is "look at" (`light_verbs`), polite frames and
  trailing scope ("can I", "let me", "for me", "for this shot") are dropped, a question (`question_words`) is a look
  intent, and a word that is already real English is the user's verb: never fuzzed into another ("lock" is not "look",
  "inspect" is not "insert"; `verb_score` no longer typo-matches real words).
- Object: a word the library uses must be in the step (no cosine rescue: "list" is not "version"); only words the
  library never uses may match by meaning (threshold `tau_obj_syn`); an adjective qualifier from another step passes
  when the noun it qualifies is in the step ("play the latest version", but not "play the failed review job").
- Ids: shape of the id ("sh0040" a0, "ORBIT" A, "ORBIT_sh0040_anim" A_a0_a) must fit an id the step takes (literals and
  Examples values); a step holding the very id joins the candidates. "pick sh0040" no longer finds pick-task.
- Verb: PASS (close to a step verb, a question for a look step, a value for an assigning step), ASK (not close, but
  the object fits and the verb in the step's own object context is near: `ask_verb`, `ask_ctx`), else REFUSE.
  Among passers the best weakest link wins; ties: share of the step's own object named, the step whose own verb was
  typed ("start the task" -> start-task), the id holder, retrieval strength.
- Look-step verbs now come from the verb position only ("shows"), not from nouns ("notes" -> "note").
- The rival-verb idea (refuse when an outside verb from wordfreq/lemminflect, ~2.5k, is closer than any library verb)
  was measured and does not separate: pair AUC 0.79 versus 0.81 for plain similarity to the step's verbs; "pull up"
  and "print" both have closer outside verbs (push, file). Context similarity (verb + the step's own object) is
  the better signal, but it is only good enough for ASK, not for PASS.

Operating points (dev + near-miss + paraphrase, 299 unique intents, 168 supported / 131 unsupported; `ask_verb`/`ask_ctx`,
default 0.74/0.92, pass thresholds 0.81 look / 0.76 action):

| ask_verb / ask_ctx | ok | ask right | ask wrong | refused | wrong step | refuse ok | ask (unsupported) | wrongly ran |
|---|---|---|---|---|---|---|---|---|
| no ask | 138 | 0 | 0 | 28 | 2 | 131 | 0 | 0 |
| 0.74 / 0.94 | 138 | 7 | 2 | 19 | 2 | 120 | 11 | 0 |
| 0.74 / 0.92 (default) | 138 | 16 | 3 | 9 | 2 | 115 | 16 | 0 |
| 0.74 / 0.90 | 138 | 19 | 4 | 5 | 2 | 98 | 33 | 0 |
| 0.70 / 0.92 | 138 | 18 | 5 | 5 | 2 | 105 | 26 | 0 |
| 0.66 / 0.92 | 138 | 22 | 4 | 2 | 2 | 87 | 44 | 0 |
| pass 0.78 / 0.74 (ask .74/.92) | 141 | 13 | 2 | 9 | 3 | 115 | 12 | 4 |
| pass 0.76 / 0.72 (ask .74/.92) | 144 | 11 | 1 | 8 | 4 | 112 | 11 | 8 |

Lowering the PASS thresholds buys a few runs and costs wrongly-ran requests at once; the ASK band is the lever with
no wrong runs. The e2e report has an "ask r/w/u" column (asked and gold has it / gold has other steps / gold is REFUSE).

## Known gaps
- The paraphrase verbs "pull up", "kick off", "preview", "work on" still fall below ASK for some objects; "hit play"
  and "start playing the selected version" pick a valid but wrong step. No verb signal separates "print" from "pull up".
- "Bring up the details for sh0040 from the shot list" is refused/asked on the wrong step ("details" has no step word).
- "play the latest version" works only through the qualifier rule; other qualifier words of the library behave the same.
- Typo-dev: wrongly refused is about 3-5%; the rest are real-word typos and object-word typos. The shared parse no
  longer corrects a real-word typo of a verb ("pay it"), which cost the older matchers (`tuned`, `ngram`) about 1.6
  points of step ok on typo-dev; `flex` is at 95.2 there.
- Tuned values overfit a little to ~1.2k intents; check `--holdout` (owner only).
