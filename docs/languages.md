# Optional · Accept requests in Korean

ClewKit reads English and Korean requests. Keep one set of scenario files
in English and add Korean example lines to them. This needs
[no model and no internet](offline.md). A model can
[help with more wording](#optional--add-a-model) on computers that have one.
English requests work as before.

## Required · Write Korean example lines

Put `# example(ko):` lines under a step, next to the English ones. Write
what a person would type, such as “노트 보여줘”, and not a word for word
translation of the English line. Two or three per step is a good start.

Create a `korean` directory and save **`korean/notes.feature`**.

```gherkin korean/notes.feature
# __version__: 1.0.0
Feature: Shot notes
  Scenario Outline: Read the notes of a shot
    # step: pick-shot
    # example: open shot <shot>
    # example(ko): <shot> 샷 열어줘
    # example(ko): <shot> 샷 선택해줘
    When the user opens shot "<shot>" in the shot list
    Then shot "<shot>" is selected

    # step: read-notes
    # example: show the notes
    # example(ko): 노트 보여줘
    # example(ko): 이 샷 노트 확인해줘
    Given shot "<shot>" is selected
    Then the user looks at the notes

    Examples:
      | shot   |
      | sh0040 |
      | sh0050 |
```

Save **`korean/notes.layout.yaml`** beside it.

```yaml korean/notes.layout.yaml
__version__: "1.0.0"
feature: notes.feature
scenario: Read the notes of a shot
start: [shot_list, notes]
steps:
  pick-shot: {action: shot_list}
  read-notes: {explanation: notes}
```

A line also covers other spacing, particles, polite endings and common verbs
with the same meaning. “sh0050 샷을 열어 주세요” matches the first line above.
Two commands joined with “-고” or “다음에” are split. Every word of
the request must be explained by a line. Otherwise nothing runs.

A tag must be a language code such as `ko`. Only Korean lines are matched
today. ClewKit keeps lines in other languages but does not use them.

## Recommended · Match similar wording

People rarely type your exact lines. If you list what your app **cannot** do,
ClewKit also matches requests that are close to a line. Save
**`korean_ranking.yaml`**.

```yaml korean_ranking.yaml
use_meaning: false
refused_requests:
  - 샷 삭제해줘
  - 샷 이름 바꿔줘
  - 샷 복제해줘
  - 샷 공유해줘
  - 노트 삭제해줘
  - 노트 수정해줘
  - 노트 내보내줘
  - 담당자 바꿔줘
```

There is always a nearest line, even for “delete the shot”. The list tells
ClewKit when a request is closer to something you don't support. Cover
each kind of thing people might ask for, such as delete, rename, share, export
and undo. In our test app with 11 scenarios, a list of 90 let no wrong action run
in 581 requests. A list of 20 let 6 run.

Save **`korean_requests.py`**.

```python korean_requests.py
from clew import ObservedState, PhraseMatch, PhraseResolution, Planner, RankingConfig
from shots import SHOT_IDS


def resolve(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
    shot = match.values.get("shot", state.selection.get("shot"))
    return PhraseResolution({"shot": shot}) if shot in SHOT_IDS else None


config = RankingConfig.load("korean_ranking.yaml")
planner = Planner.from_paths("korean", config=config, resolve_phrase=resolve)
screen = ObservedState(selection={"shot": "sh0040"})

# An example line explains every word, so it runs.
plan = planner.plan_request("sh0050 샷을 열어 주세요", screen)
assert plan.path == ["notes/pick-shot"] and not plan.requires_review
# No line has this wording, but it is very close to one, so it runs too.
plan = planner.plan_request("이 샷에 달린 노트 보여줘", screen)
assert plan.path == ["notes/read-notes"] and not plan.requires_review
# Less close. The user approves it first.
plan = planner.plan_request("이 샷 노트 내용 확인해줘", screen)
assert plan.path == ["notes/read-notes"] and plan.requires_review
# Your app cannot do these.
assert planner.plan_request("이 노트 삭제해줘", screen).path == ["GAP"]
assert planner.plan_request("노트 보여주지 마", screen).path == ["GAP"]
```

| The request | What happens |
|---|---|
| Every word is explained by example lines | It runs |
| Very close to one line and far from every refused request | It runs |
| Less close, or it contains free text without quotes | `plan.requires_review` is true. Show the plan and wait for the user, as in [plan review](planning.md). |
| Anything else | A gap for your app or its AI, as with an unmatched English request |

Your `resolve_phrase` still checks every record. Some wording is refused
however close it is, because “mute it” and “don't mute it” have almost
the same letters:

- “not”, “undo”, “all”, “if”, “until” and “tomorrow”, unless the example line
  has the same word
- a name or ID that the example has no place for
- “show” matched to a step that changes something, or “change” matched to
  a step that only shows it

ClewKit compares letters, not meaning. It will not find “who has this
ticket?” from “show the assignee”. Add a line for wording like that, or
[add a model](#optional--add-a-model).

### Settings

| Setting | Meaning | Default |
|---|---|---|
| `refused_requests` | Requests your app cannot do. Listing them turns this matching on. | None |
| `near_run` | Lowest similarity, from 0 to 1, to run without asking | `0.6` |
| `near_run_lead` | How far that must be above the nearest refused request | `0.4` |
| `near_ask` | Lowest similarity to ask the user | `0.35` |
| `near_ask_lead` | How far that must be above the nearest refused request | `0.04` |

Set `near_run` to 2 to always ask.

## Optional · Add a model

> ⚠ **This needs a model file on each computer that should use it.** It is a
> 197 MB download, and Google's Gemma license terms apply to it. ClewKit does not
> include it and never downloads it unless you pass `--download`. A computer
> without the file still accepts Korean requests, as described above.

A model compares meaning, so it can find “who has this ticket?” from
“show the assignee”. ClewKit then uses both methods:

| Letters and model | What happens |
|---|---|
| Both find the same steps, and at least one is a very close match | It runs |
| They find different steps, only one finds any, or neither is very close | `plan.requires_review` is true |
| Neither finds any | A gap |

To turn it on, add `example_model` to your ranking settings. It needs
`refused_requests`. Save **`korean_model_ranking.yaml`**.

```yaml korean_model_ranking.yaml
use_meaning: false
example_model: google/embeddinggemma-300m-q4
refused_requests:
  - 샷 삭제해줘
  - 샷 이름 바꿔줘
  - 샷 복제해줘
  - 노트 삭제해줘
```

Then fetch the model and build the index on a computer with internet access:

    clew index korean --output korean-index --config korean_model_ranking.yaml --download

The index stores what the model needs to know about your lines, so
the first request is faster. Rebuild it when lines or `refused_requests` change.
To use the model on an isolated computer, [copy it over](offline.md#optional--bring-a-model).

If the file is missing at runtime, ClewKit warns once and compares letters
only. It does not wait for a network. So the same request can run on one
computer and ask first on another. The `clew.model` attribute of
the `clew.phrases.nearest` trace says whether the model was used.

The first request takes a few seconds while the model loads. After that, each
takes about 40 ms, and about 1 ms without the model.

| Setting | Meaning | Default |
|---|---|---|
| `example_model` | The model's name. Leave it out to use no model. | None |
| `example_model_run` | Like `near_run`, for the model's score | `0.75` |
| `example_model_run_lead` | Like `near_run_lead` | `0.12` |
| `example_model_ask` | Like `near_ask` | `0.75` |
| `example_model_ask_lead` | Like `near_ask_lead` | `0.02` |

The defaults were measured with this model. Another [fastembed
model](https://qdrant.github.io/fastembed/examples/Supported_Models/) that reads
Korean and English needs its own values.

## Check your own requests

We tested the defaults on 677 Korean requests. Our apps support 309 of them.

| | Without a model | With the model |
|---|---|---|
| Right | 208 | 248 |
| of which asked first | 111 | 96 |
| Ran something wrong | 0 | 2 |
| Asked about something wrong | 29 | 62 |

With only 20 refused requests listed instead of 90, our largest test app ran 6 wrong
actions without the model and 11 with it. A longer list matters more
once you add a model.

The counts may be slightly high, because we had seen scores for these requests
when choosing between methods. A computer wrote or translated the requests and no
Korean speaker has reviewed them, so test with your own users' wording.

Write requests with their expected steps, including some that must be refused,
and score them with [`clew thresholds`](evaluation.md#test-settings-models-and-prompts-in-ci).
Put `refused_requests` under `settings` in that file. Use different requests
in the list and in the test, or the result will look better than it is. The
report counts a match that would ask first like one that runs. To count only what
runs, set `near_ask` and `near_ask_lead` to the same values as the `run` settings.

## Optional · Show steps and tips in Korean

A scenario file can be entirely in Korean. Start it with `# language: ko`,
in lowercase, below the version line. It matches requests no better than
Korean lines in an English file, so do this only if people read the steps.
The `# example(ko):` lines are still needed. Two parts need care:

- Facts such as “샷이 선택되어 있다” need Korean patterns in
  the vocabulary that you pass to ClewKit.
- A look line still starts with the English words `the user looks at`.
