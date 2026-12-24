# Korean requests

ClewKit should handle requests in English and Korean. For example,
“버전 탭 열어줘” should find the same step as “open the versions tab”.
A fix should do that without matching requests that no scenario covers.

**What shipped:** English files with `# example(ko):` lines, and [matching by
similar wording](#the-shipped-matcher) that needs no model. The question at the
start was whether a Korean-capable model works better than the English one plus
example lines. A model that reads both languages gave the most right answers,
and [fully Korean files](#full-korean-files) did worse. ClewKit [has to work
offline](offline-use.md), so no model is needed. A host can add the
two-language model, and [both methods then work together](#the-optional-model).

## Before this change

[The comparison](../../benchmarks/ranker/korean.py) asks 12 supported and 10
unsupported requests in both languages. It uses the seven ranking fixtures
in English and a Korean copy with the same steps, IDs and facts. The Korean
text is machine translated and no Korean speaker has reviewed it.
“Right” means the plan contains the wanted step, even if it also runs others.

| Scenario text | Request | Meaning model | Right | No match | Wrong | Unsupported but matched |
|---|---|---|---|---|---|---|
| English | English | default | 12/12 | 0 | 0 | 2/10 |
| English | Korean | default | 0/12 | 12 | 0 | 2/10 |
| Korean | Korean | default | 2/12 | 0 | 10 | 9/10 |
| Korean | Korean | off | 0/12 | 12 | 0 | 3/10 |
| Korean | Korean | multilingual MiniLM | 0/12 | 12 | 0 | 3/10 |

With a Korean library and the default settings, “피자 주문해줘” (“order a
pizza”) proposes the task status steps. With an English library, a Korean
request usually matches nothing and goes to the host's free AI.

There are two causes:

- [The word matcher](../../src/clew/index.py) keeps only `a-z` and `0-9`.
  Korean words are dropped and “café” becomes “caf”. In “note 삭제해줘”
  (“delete the note”) only “note” is left, so it counts as a full match for
  adding a note. “Delete the note” matches the same steps in English.
- The default model, `bge-small-en-v1.5`, only knows English. It scores
  unrelated Korean sentences up to 0.84, above the 0.72 cutoff.

## Other places that assume English

- `# example:` phrases work in Korean when the wording and spacing match
  exactly. The built-in variations, polite endings and joining words are
  English. “재생해주세요” does not match an example ending in “재생해줘”.
- Korean attaches particles to the word before. “sh0040을 열어줘” captures
  `sh0040을` as the shot. A host that checks the ID will decline it.
- “sh0040 열고 최신 버전 재생해줘” is not split into two actions. A comma works.
- Text typed as separate letter parts (Unicode NFD, common in macOS file
  names) does not match the same text in the usual composed form.
- Korean Gherkin keywords load with `# language: ko`. The look line must
  still start with the English words “the user looks at”. Facts need a
  host vocabulary with Korean patterns.
- On a Windows console using cp1252, `clew lint` crashed with
  `UnicodeEncodeError` when a problem it reported contained Korean text.
  Fixed: it now prints an escape code for a letter the console cannot show.

Scenario files are read and written as UTF-8, so Korean text loads correctly.

## Trial: match pairs of Korean letters

`--bigrams` makes the word matcher also index each pair of neighboring
Korean letters, so “버전을” and “버전” share a pair. These are the results
for the same Korean library and Korean requests:

| Meaning model | Right | No match | Wrong | Unsupported but matched |
|---|---|---|---|---|
| off | 9/12 | 3 | 0 | 0/10 |
| multilingual MiniLM | 9/12 | 3 | 0 | 0/10 |
| default | 11/12 | 0 | 1 | 9/10 |

Results for English requests did not change. The multilingual model added
nothing at the current cutoffs. The next section explains why. Korean
requests against an English library still find none of the 12 steps.

## Trial: meaning model without the request ending

The multilingual model does understand Korean. It scores “버전 탭 열어”
against “open the versions tab” at 0.85. Adding the ending “-줘”, which
most requests have, drops that to 0.35. Unrelated requests with the same
ending score close to each other.

`--meaning` ranks the steps by the model alone. It asks the 12 supported
requests and 8 more that use different words from the steps, such as “see
if it was approved”. “Clear” counts right answers that score higher than
all 10 unsupported requests, so a cutoff could separate them.

| Scenario text | Request | Model | Same words | Different words | Clear |
|---|---|---|---|---|---|
| English | English | default | 11/12 | 4/8 | 15/20 |
| English | Korean | multilingual | 2/12 | 2/8 | 0/20 |
| English | Korean, ending removed | multilingual | 7/12 | 3/8 | 4/20 |
| Korean | Korean | multilingual | 2/12 | 3/8 | 0/20 |
| Korean | Korean, ending removed | multilingual | 6/12 | 2/8 | 3/20 |

Removing the ending helps, but too few right answers are clear to choose a
cutoff. This model is not ready to use for Korean. Other multilingual
models have not been tried.

## Example lines or a Korean model

[Tuning the Korean model](#tuning-the-korean-model) replaces the conclusion
of this section. The results for the example lines still stand.

[The comparison](../../benchmarks/ranker/korean_host.py) uses the test
host's 11 scenarios and its 151 graded requests, translated into Korean.
75 can be done and 76 should be refused. 107 were held back. No AI ran.

- **Example lines.** 164 `# example(ko):` lines beside the 193 English ones,
  with [rules for spacing, particles and verb endings](../../src/clew/_korean.py).
  Every word of a request must come from an example.
- **Korean model.** Multilingual MiniLM on the same English scenarios. A step
  with example lines never runs on a meaning score, so this needs scenarios
  without any. We tried ten cutoffs, with and without the “-줘” ending.

Results on the 107 held-back requests:

| Setup | Did the request (49) | Did something wrong (107) |
|---|---|---|
| Today, Korean requests | 0 | 0 |
| Example lines, first version | 19 | 0 |
| Example lines, after one tuning round | 21 | 0 |
| Korean model, cutoff with most right in tuning (0.25) | 23 | 57 |
| Korean model, cutoff 0.5 | 12 | 21 |
| English requests with English example lines | 49 | 0 |

“Something wrong” counts wrong steps and any action on a request that should
be refused. At cutoff 0.5 the model opened a shot when asked to duplicate it.
Two pairs of steps that do the same thing in different scenarios count as equal.

- Turning the English model off changed nothing with example lines, in either
  language. The examples do the work, not the English model.
- English shows the same pattern. Without example lines, English requests with
  the English model got 48 of 107 right and 46 wrong. With them, all 107 were
  right.
- The tuning round added six lines and three rules from tuning misses. It
  raised tuning from 14 to 24 of 26 but held-back only from 19 to 21. Examples
  help the wording they cover and carry over little to new wording.
- English results did not change with the Korean lines loaded.

Limits: one author wrote the scenarios' Korean lines, then translated the
requests. The lines were fixed before the requests were read. No Korean
speaker has reviewed either. The English examples had many tuning rounds on
these request sets and the Korean ones had one, so the two languages are not
a fair race. Only one multilingual model was tried.

The host also needs Korean words in its own checks. It reads “latest” or
“approved” from the matched example, so it now reads 최신 and 승인 as well.

## Tuning the Korean model

The first comparison gave the model long English step descriptions and one
cutoff. [The second](../../benchmarks/ranker/korean_model.py) changed this:

- Each request is compared with the short English `# example:` lines.
- Joined commands are split first, and every part must match.
- A request and its example must name the same kinds of record.
- The host's record checks run on the match, as they do for example lines.
- Confidence uses the best score and its lead over the closest tuning request
  that must be refused.

We wrote 126 more Korean requests for tuning, 54 supported and 72 not. The
saved file has 120 of them, because a case file cannot select a finished job.
Settings came from tuning requests only. Results on the same 107 held-back
requests, with `embeddinggemma-300m`:

| Setup | Did the request (49) | Did something wrong (107) |
|---|---|---|
| Example lines | 21 | 0 |
| Model | 39 | 1 |
| Example lines, then model | 43 | 1 |
| Example lines, then model, looser cutoff | 45 | 6 |

The wrong action opened a project that the user asked to archive. The looser
cutoff allowed 2 wrong actions in tuning instead of none.

On the extra tuning requests, which the example lines had never seen, the
lines handled 8 of 54 and the model 25 of 54 at the strict cutoff. Neither did
anything wrong. The model's cutoff was chosen with these requests, so its
count is optimistic.

### Models tried

Each cutoff allowed at most 2 wrong actions in tuning. Example lines are off.
This table predates [the splitter fixes](#full-korean-files).

| Model | Parameters | Did the request (49) | Did something wrong (107) |
|---|---|---|---|
| embeddinggemma-300m | 303M | 42 | 2 |
| bge-m3 | 568M | 33 | 4 |
| KURE-v1, trained for Korean | 568M | 31 | 3 |
| KoE5, trained for Korean | 560M | 30 | 2 |
| BGE-m3-ko, trained for Korean | 568M | 29 | 4 |
| multilingual-e5-large | 560M | 29 | 5 |
| LaBSE | 472M | 28 | 2 |
| multilingual-e5-base | 278M | 25 | 6 |
| multilingual MPNet | 278M | 23 | 5 |
| Qwen3-Embedding-0.6B | 596M | 20 | 4 |
| multilingual-e5-small | 118M | 17 | 3 |
| multilingual MiniLM, used before | 118M | 5 | 0 |

- The larger models usually put the right step first. They differ in how well
  their scores separate a supported request from an unsupported one.
- Removing the “-줘” ending did not help embeddinggemma.
- Without the list of requests to refuse, the strict cutoff gave 34 right and
  3 wrong from the score alone. The list is worth keeping.
- Checking matches with a second model changed little. An entailment model gave
  43 right and 2 wrong, and a reranker the same. Both together gave 42 right
  and none wrong at the strict cutoff. One fewer wrong action could be chance,
  and the pair adds about 850M parameters.
- A 4-bit build of embeddinggemma is 197 MB instead of 1.2 GB. After the
  example lines it gave 38 right and 1 wrong at the strict cutoff, or 43 and 2
  when 2 were allowed. One request took about 40 ms on four processor threads.
- Over 200 resamples of the tuning requests, the lines and the full model
  together gave 44 to 46 right in the middle 80%. The median was 2 wrong.

### Limits

- For 22 of the 49 held-back requests, the English original is already an
  example line. The model got 20 of those 22 and 19 of the other 27. The
  example lines got 8 and 13.
- The held-back results had been seen once before this tuning. The settings
  did not use them, but the author had read some of the requests.
- One author wrote every Korean request. No Korean speaker has reviewed them.
- The splitting rules miss some joined commands. “내보낸 다음에” (after
  exporting) is one, and the looser cutoff then plays without exporting.

## Full Korean files

This test asks whether a fully Korean copy of the scenarios with a model
trained for Korean beats English files. All 11 scenarios were translated:
keywords, steps, facts and tips. The look line keeps its English prefix. The
193 English example lines were machine translated into 174 Korean ones, and 18
clear errors were fixed by hand.

**New requests.** A local Korean language model (`A.X-4.0-Light`) wrote requests
from a description of each action. It never saw an example line. Garbled and
mislabeled ones were removed before any scoring. About 90 of the unsupported
requests are fixed combinations such as “sh0040 샷 복제해줘” (duplicate the
shot). That gave 238 supported and 262 unsupported requests. The saved file
has 212 and 262, because a case file cannot select a finished job.

**Splitter.** It cut “그리고”, single commands with commas and some two-sentence
requests in the wrong place. The fixes came from reading how the new requests
were split, before any scoring. Every setup below uses the same splitter. The
fixes make the new counts somewhat optimistic for all of them.

Results from [the saved benchmark](../../benchmarks/ranker/korean_model.py).
Every setup was tuned the same way, and each cutoff allowed 2 wrong actions in
tuning:

| Files | Lines compared | Model | Held back (49) | Wrong (107) | New (212) | Wrong (474) |
|---|---|---|---|---|---|---|
| English | Korean, exact wording rules | none | 21 | 0 | 29 | 0 |
| Korean | Korean | bge-m3-korean | 37 | 3 | 99 | 8 |
| Korean | Korean | KURE-v1 | 35 | 3 | 95 | 14 |
| Korean | Korean | embeddinggemma | 43 | 5 | 141 | 10 |
| English | English | embeddinggemma | 43 | 6 | 132 | 20 |
| English | both, exact wording first | embeddinggemma | 44 | 5 | 142 | 11 |

With no wrong actions allowed in tuning, the last row gave 41 right and 1 wrong
on the held-back requests, and 112 right and 3 wrong on the new ones.

- **The file language does not matter, the lines do.** The same Korean lines in
  English files and in Korean files gave the same result on all 777 requests.
  This held for 164, 174 and 297 lines and for three models.
- **Korean lines help embeddinggemma.** At the same share of wrong actions (2%)
  it handled 13 points more of the 238 new requests with the 174 Korean lines
  than with the English ones. The 95% range from resampling was 3 to 23.
- **The Korean models did not catch up.** With the 174 Korean lines,
  embeddinggemma handled 15 points more than bge-m3-korean, the best of them.
  The range was 5 to 26.
- **Without example lines the model does poorly.** Matching only the Korean step
  descriptions, embeddinggemma got 14 of 49 and 70 of 238.
- **Current ClewKit with Korean files is not usable.** With Korean steps, no
  example lines and only the meaning model changed, nine models got 3 to 18 of 49
  right with 17 to 26 wrong actions out of 107.

New requests handled out of 238 when each model is allowed the same number of
wrong actions out of 500. The Korean files here have all 297 lines, the 174
above and the 164 written for the English files, with repeats removed:

| Model | Trained for Korean | English files, 10 wrong | Korean files, 5 wrong | 10 wrong | 20 wrong |
|---|---|---|---|---|---|
| embeddinggemma-300m | no | 122 | 148 | 159 | 177 |
| Qwen3-Embedding-0.6B | no | 90 | 116 | 141 | 162 |
| bge-m3-korean | yes | 88 | 106 | 125 | 144 |
| multilingual-e5-large | no | 76 | 111 | 122 | 132 |
| snowflake-arctic-embed-l-v2.0-ko | yes | 65 | 103 | 120 | 147 |
| ko-sroberta-multitask | yes | 83 | 71 | 116 | 140 |
| bge-m3 | no | 93 | 96 | 111 | 138 |
| LaBSE | no | 101 | 98 | 110 | 130 |
| BGE-m3-ko | yes | 82 | 82 | 108 | 136 |
| PIXIE-Rune-Preview | yes | 57 | 101 | 105 | 137 |
| KoE5 | yes | 59 | 90 | 99 | 130 |
| KURE-v1 | yes | 79 | 85 | 95 | 132 |
| multilingual-e5-base | no | 62 | 69 | 90 | 112 |
| KR-SBERT-V40K | yes | 29 | 67 | 83 | 109 |

These cutoffs were picked on the new requests themselves, so the table compares
models and does not predict results. Each Korean model and embeddinggemma also
chose its own lines, scoring inputs and use of the “-줘” ending from tuning
requests. The best Korean model was then 120 of 238 at 10 wrong and
embeddinggemma was 159.

**A bug found on the way.** A step whose only lines were `# example(ko):` could
still be run by word search or a meaning score. Korean files could therefore
guess where English files refuse. The planner now treats those lines like
English ones for a Korean request. `test_a_korean_file_runs_and_never_guesses`
covers it.

Limits: the Korean lines and requests have still not been reviewed by a Korean
speaker. One language model wrote the new requests, so they share its habits.
Its requests are harder than the translated ones for every setup. All results
come from one host.

## Ideas for authoring in other languages

- **`# example(<language>):`** is built on this branch for matching Korean.
  Other languages load and are not matched yet. An untagged example uses the
  language of its file. The user's language should be a hint and not a strict filter,
  because a Korean user may type English. An unknown code such as `kr` is
  an error.
- **One feature file per language** loads today with Gherkin's `# language: ko`
  header, which must be lowercase, and a host vocabulary for the fact lines.
  [It matched requests no better](#full-korean-files) than Korean lines in the
  English file. It is still the way to show steps and tips in Korean. ClewKit
  would need to load only the user's language and check that the copies have
  the same step IDs.
- **The look line** is not changed. It could be a known sentence that a host can add to, like
  the facts. A `# look` comment above the line also parses and needs no
  setup per language, but moves the meaning into a comment.

## Trial: the two-language model in the planner

This version was built and tested but not shipped on its own. [The optional
model](#the-optional-model) replaced it. It was off until a host set a model name. It differed
from the benchmark in these ways, and the shipped matcher keeps the
first four:

- **Fixed cutoffs.** The benchmark fits a confidence curve to one host's
  requests. A new host has none, so the settings are a lowest similarity
  and a lowest lead over the nearest refused request.
- **Two levels.** A clear match runs. A less certain one sets
  `requires_review`, so the user approves it first. Free text without quotes
  always asks.
- **No patterns per host.** The benchmark knew what this host's IDs look like.
  The matcher takes any Latin word or number that no example line uses as a
  name, and compares its form with the scenario's Examples rows.
- **Fixed rules before the score.** Words such as “not”, “undo”, “all”, “if”
  and “tomorrow” must also be in the example line. “Show” and “change”
  cannot stand in for each other.
- **Saved vectors.** The index stored the model's numbers for each line.

### Which build

The 4-bit build was as good: 197 MB instead of 1.2 GB. Both ran at the same
cutoffs, which were chosen with the 4-bit build:

| Held-back requests | Supported | 4-bit right | Full right | 4-bit wrong | Full wrong |
|---|---|---|---|---|---|
| Test host, 107 | 49 | 43 | 44 | 0 | 3 |
| Test host, new, 474 | 212 | 150 | 149 | 3 | 3 |
| Helpdesk app, 48 | 24 | 22 | 21 | 0 | 0 |
| Mixer app, 48 | 24 | 20 | 20 | 3 | 2 |
| Total, 677 | 309 | 235 | 234 | 6 | 8 |

“Right” includes matches that asked first: 74 for the 4-bit build and 64 for
the full one. “Wrong” counts what ran without asking. The 4-bit build also asked
the user to approve 48 wrong matches, and the full one 40.

### How its cutoffs were chosen

They come from 164 tuning requests of the test host and two of the [four example
apps](../../tests/fixtures/outcomes/README.md), newsroom and dispatch. A lead
of 0.12 was the lowest with no wrong runs there. The rules for “undo”, “show”
and “change” came from reading those two apps' results. Nothing changed after
helpdesk, mixer and the other host requests were scored.

The host results are somewhat optimistic. The rules for “not” and “all” were
written after the benchmark above had made those mistakes on the same host
requests. Helpdesk and mixer had not been asked in Korean before.

Three of the six wrong runs were on the host: lock a shot, export a shot and
share a project. Its refusal list has no “lock”, and has “export” only for a
version and “share” only for a shot. The other three were “leave it
muted”, “from solo to stereo” and “play it solo” in the mixer.

### Its refusal list

The same test on the host's 581 held-back requests:

| Refused requests | Right (261) | of which asked | Wrong runs | Wrong but asked |
|---|---|---|---|---|
| 90 | 193 | 61 | 3 | 42 |
| 20 of them, picked at random | 196 | 30 | 25 | 46 |
| none | 198 | 148 | 0 | 87 |

A short list was worse than none, because it ran matches it had no
reason to doubt.

## The shipped matcher

[The matcher](../../src/clew/_nearest.py) compares a request with the Korean
example lines by the groups of one, two and three letters they share. Polite
endings and fillers are removed first, verbs such as 보여 and 알려 count
as the same, and names become a placeholder. It has the
two levels and fixed rules of the model version. Listing `refused_requests` turns it on.
[Setup is a user page](../languages.md). One request takes about 1 ms.

Results at the default settings on the same 677 held-back requests, 309 of
them supported:

| Version | Right | of which asked | Wrong runs | Wrong but asked | Download |
|---|---|---|---|---|---|
| Example lines only | 59 | 0 | 0 | 0 | none |
| **Similar wording** | 208 | 111 | 0 | 29 | none |
| Two-language model | 235 | 74 | 6 | 48 | 197 MB |

By set, for similar wording:

| Held-back requests | Supported | Right | Wrong runs | Wrong but asked |
|---|---|---|---|---|
| Test host, 107 | 49 | 38 | 0 | 8 |
| Test host, new, 474 | 212 | 127 | 0 | 14 |
| Helpdesk app, 48 | 24 | 22 | 0 | 4 |
| Mixer app, 48 | 24 | 21 | 0 | 3 |

With 20 refused requests instead of 90, the host had 6 wrong runs. The model had 25.

**How it was chosen.** We tried seven ways to compare letters: whole words or
the full text, syllables or separate vowels and consonants, and with or without extra weight
for rare groups. The one that ran the most tuning requests with none wrong
was kept, and the cutoffs come from the same tuning requests: the host's 164,
newsroom and dispatch. The held-back scores of all seven were on
screen when that choice was made, so the result may be slightly optimistic. The
host's scores have the same caveat as [the model's](#how-its-cutoffs-were-chosen).

**What it misses.** It has no idea what words mean. “이 티켓 누가 맡고 있어?”
(who has this ticket?) shares no letters with “담당자 보여줘” (show the assignee).
The model found it. An extra example line fixes such a case.

**A bug found on the way.** The model version skipped a refused request when the user
typed exactly that request. That was meant for tuning only.
`test_refused_requests_and_similar_ones_are_refused` covers it.

[test_nearest.py](../../tests/test_nearest.py) covers the rules and settings.
[test_korean_apps.py](../../tests/test_korean_apps.py) asks the four apps all
192 requests. 84 of 96 supported ones are right, 24 after asking, and nothing
wrong runs. Both run in the normal test jobs with no download.

## The optional model

The owner first dropped the model because of offline use, then asked for both:
use a model when one is available and work without it otherwise. For example,
one computer has the file and another is on an isolated network, with the
same app and settings.

A host sets `example_model`. If the file is on the computer, letters and model
both read the request, after the same fixed rules. If not, letters
decide alone, exactly as before.

**How to combine them.** We compared six rules, using saved scores for the 260 tuning
requests, 122 of them supported. None ran anything wrong.

| Rule | Right | of which ran | Wrong but asked |
|---|---|---|---|
| Letters alone | 98 | 68 | 13 |
| Model alone | 105 | 85 | 18 |
| Model, then letters if it finds nothing | 107 | 85 | 24 |
| Letters run, and the model may only suggest | 108 | 68 | 23 |
| **Agree**: run if both find the same steps and one is sure, otherwise ask | 107 | 81 | 24 |
| The same, but sure letters also run when the model finds nothing | 107 | 81 | 24 |
| Strict: like the last, but refuse when only one finds it and is unsure | 99 | 81 | 5 |
| The model must find it, and runs if letters agree | 105 | 81 | 18 |

“Agree” and “strict” were then scored on the 677 held-back requests. Both ran 2
wrong. “Strict” got 208 right, no more than letters alone, with 15 wrong
questions. “Agree” got 252. We kept “agree”, because a host adds a
model to understand more wording, and a wrong question changes nothing in the app.

The shipped code on the same requests:

| Version | Right | of which asked | Wrong runs | Wrong but asked |
|---|---|---|---|---|
| Letters, no model | 208 | 111 | 0 | 29 |
| **Letters and model** | 248 | 96 | 2 | 62 |
| Model alone, from the trial | 235 | 74 | 6 | 48 |

| Held-back requests | Supported | Right | Wrong runs | Wrong but asked |
|---|---|---|---|---|
| Test host, 107 | 49 | 44 | 0 | 17 |
| Test host, new, 474 | 212 | 159 | 0 | 34 |
| Helpdesk app, 48 | 24 | 22 | 0 | 8 |
| Mixer app, 48 | 24 | 23 | 2 | 3 |

The code requires the captured values to match too, so its counts differ a little from
the saved scores. The two wrong runs mute a channel
that should stay muted (“이 채널은 음소거된 채로 놔둬”) and solo one that should
change from solo to stereo (“솔로에서 스테레오로 바꿔줘”).

With 20 refused requests instead of 90, on the 581 host requests:

| Version | Right (261) | Wrong runs | Wrong but asked |
|---|---|---|---|
| Letters, no model | 168 | 6 | 31 |
| Letters and model | 204 | 11 | 66 |
| Model alone, from the trial | 196 | 25 | 46 |

Held-back scores of each method alone were known before the rules were
compared, so these counts may be slightly optimistic.

**Costs.** The file is 197 MB and Google's Gemma license terms apply. The first request takes
about 4 seconds and later ones about 40 ms, against 1 ms. A request can run on
one computer and ask on another, so the trace records whether the model was used.

[test_example_model.py](../../tests/test_example_model.py) covers the rules with a
stand-in model. A CI job of its own downloads the real one, caches it and runs
[test_korean_apps.py](../../tests/test_korean_apps.py). It runs beside the other jobs.
Locally that test is skipped if the file is missing.

## Decision

Keep English files, add `# example(ko):` lines, and match similar wording when
the host lists what it cannot do. No model is needed. One can be added, and
is used only where its file is present.

This replaces four earlier decisions: example lines without any looser matching,
embeddinggemma with the English lines, embeddinggemma with both sets of lines, and
no model support at all.

Rejected: a required model, the model without letters, fully Korean files as a way
to match better, the models trained for Korean, the MiniLM model, and a second
checking model.

What could change this: requests from Korean speakers, since every request
and line here was written or translated by a computer. So could a host
where similar wording misses too much. Requests without Korean letters, in any other
language, still use the English path.

Measure the matcher on the test host with
`clew thresholds checks/korean/thresholds.yaml --output .local/korean`. Its
`run_only` row counts one wrong held-back run, which opens the right shot
through an identical step in another scenario.

Run the comparison with `uv run python -m benchmarks.ranker.korean`. Add
`--bigrams` for the second table or `--meaning` for the third. It needs
both models in the fastembed
cache. Use `--model none` to run without them. The docstring of
`benchmarks/ranker/korean_host.py` shows how to run the host comparison, and
`benchmarks/ranker/korean_model.py` how to run the tuned model. Add `--lines both`
for the last row of the comparison of files. Add
`--scenarios checks/korean/files --lines ko` for the Korean files, and `--model`
for another model. Models that fastembed does not list need
sentence-transformers.
