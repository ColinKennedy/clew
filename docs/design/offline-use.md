# Work without internet or models

ClewKit has to run on computers with no internet connection. For example,
someone on an isolated network installs an app that uses ClewKit, asks for
“open the versions tab” and expects the usual plan. They should
not have to find a model file first, and nothing should pause to look for one.

## Before this change

We ran ClewKit with an empty model folder and every outside connection refused.

| What we ran | Result |
|---|---|
| `clew index scenarios --output index` | Retried for 15 seconds, then failed with exit code 2 |
| The same with `--no-embeddings` | Worked, no network use |
| A planner using an index that has a model | Same download attempt on the first request, then keyword search |
| `clew thresholds` with default settings | Stopped, because `embeddings` was on by default |

A network that drops packets silently would take longer than one that refuses them.

## What the English model is worth

The test host's 151 graded English requests, 107 of them held back, with
`bge-small-en-v1.5` and without it. No AI ran.

| Scenarios | Model | Held back right (107) | Held back wrong (107) |
|---|---|---|---|
| With example phrases | on | 107 | 0 |
| With example phrases | off | 107 | 0 |
| Without example phrases | on | 48 | 46 |
| Without example phrases | off | 44 | 42 |

The model does nothing where example phrases exist and little where they don't.
This is one host, and its example phrases were tuned on these request sets.

## Decision

- An index has no model unless `clew index --model` names one.
  Before, leaving out the option chose the English model. `--no-embeddings` still works.
- `Embedder` uses local files only. `download=True`, or `clew index --download`,
  is the only way ClewKit fetches a model.
- `embeddings` in a threshold test is off by default.
- [Korean matching](korean-requests.md#the-shipped-matcher) needs no model. It
  can [use one](korean-requests.md#the-optional-model) that is already on the
  computer, and works without it when the file is missing.
- [Run without internet](../offline.md) lists every feature that can use a model.

[test_offline.py](../../tests/test_offline.py) runs the CLI, planner, Korean
matching and threshold tests with outside connections refused and an empty model
folder. It fails if anything looks up an outside address.

Anyone who relied on the old defaults must now pass `--model` and
`--download`, or `embeddings: true`. A runtime computer that used to
fetch the model on its first request now warns and uses keyword search.

Copying a model folder needs care. It contains links, and a plain `cp -r` on
Windows left files that would not load. `cp -rL` and `robocopy` worked with the network blocked.

## Still open

`fastembed` is a required dependency, although most installs never load a
model. It brings in `onnxruntime`, `tokenizers` and `huggingface-hub`. An optional
extra such as `clewkit[meaning]` would make an offline install smaller.
Hosts that use meaning search would need to add the extra.
