# Run without internet

**Clew needs no internet connection and no model files.** Planning, example
phrases, [Korean requests](languages.md), playback, overlays, lint and scenario
tests all work on an isolated computer. Clew never downloads anything unless
you pass `--download` to `clew index` or `download=True` to `Embedder`.

## What needs a model file

Everything here is optional and off by default.

| Feature | What it needs | Without it |
|---|---|---|
| **Meaning search**: `clew index --model`, or an `Embedder` in Python | ⚠ **A model file on every computer that uses the index**, about 65 MB | Keyword search, the default |
| **`embeddings: true`** in a [threshold test](evaluation.md#test-settings-models-and-prompts-in-ci) | ⚠ **The same model file** on the computer that runs the test | `embeddings: false`, the default |
| **[Better Korean matching](languages.md#optional--add-a-model)**: the `example_model` setting | ⚠ **A 197 MB model file on every computer that should use it** | Korean requests matched by letters, the default |
| [Live driver comparison](../benchmarks/drivers/README.md) | `--live` uses a signed-in Claude CLI and internet access | The driver timing tests and saved results work offline |
| **`clewkit[local-llm]`** | ⚠ **A language model file or a local model server that you supply** | Your own AI plugins, or none |

An `Itemizer`, `Judge` or `GapFiller` that your app supplies needs whatever that
plugin uses. If it calls an online service, it won't work offline. Planning
from example phrases works without any of them.

You probably don't need meaning search. In our test app, English requests with
example phrases gave the same result with and without it: 107 of 107 right.
Without example phrases it got 48 right and 46 wrong. Keyword search
alone got 44 right and 42 wrong. [Writing example phrases](planning.md#write-alternative-phrases)
helps far more.

## Upgrading · `clew index` no longer adds a model

`clew index` used to download `BAAI/bge-small-en-v1.5` and add meaning search
unless you passed `--no-embeddings`. It now builds a keyword index.

- **Scenarios with example phrases:** English results did not change in our tests.
- **Scenarios without them:** results can change. In the test above, right answers
  went from 48 to 44 of 107, and wrong ones from 46 to 42.

To get the old behavior back, name the model:

    clew index scenarios --output file-index --model BAAI/bge-small-en-v1.5 --download

You need `--download` only the first time on each computer. An index you built
earlier still has its model, but a computer without the model file now warns and
uses keyword search instead of downloading it. Threshold tests changed too. Set
`embeddings: true` to score with the model.

## Check it yourself

Save **`offline_check.py`**. It refuses every network connection, then plans
a request.

```python offline_check.py
from unittest.mock import patch

from clew import ObservedState, PhraseMatch, PhraseResolution, Planner
from files import FILE_IDS


def resolve(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
    return PhraseResolution(match.values) if match.values.get("file") in FILE_IDS else None


blocked = OSError("something tried to use the network")
with patch("socket.getaddrinfo", side_effect=blocked):
    planner = Planner.from_paths("scenarios", resolve_phrase=resolve)
    plan = planner.plan_request("open file doc050", ObservedState())
assert plan.path == ["open_file/pick-file"]
```

## Install on an isolated computer

On a connected computer with the same operating system and Python version, build
the wheel with `uv build --wheel`. Then run
`pip download dist/clewkit-0.1.0-py3-none-any.whl -d packages` to collect it with
its dependencies. Copy `packages` over and run
`pip install --no-index --find-links packages clewkit`.

## Optional · Bring a model

Skip this unless you have measured that a model helps your app.

1. On a connected computer, run one of these.
   - Meaning search:
     `clew index scenarios --output file-index --model BAAI/bge-small-en-v1.5 --model-cache-dir models --download`
   - Korean requests:
     `clew index scenarios --output file-index --config korean_model_ranking.yaml --model-cache-dir models --download`
2. Copy `file-index` and `models` to the isolated computer. **`models` contains
   links, and an ordinary copy can break them.** Use `cp -rL` on Linux
   and macOS, or `robocopy models TARGET /E` on Windows. Each link becomes a file, so
   the copy is larger: about 190 MB for meaning search and 810 MB for Korean.
3. Set `model_cache_dir: models` in your ranking settings.

If the files are missing or broken, Clew warns once and works without the model. It
does not wait for a network.
