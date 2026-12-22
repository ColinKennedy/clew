# Benchmarks

See the [design history](docs/design/README.md) for what shipped, which
experiments fell short and what still fails.

The [three matching experiments](docs/design/matching-trials.md) kept all
209 automatic completions from the previous experiment and added four.
Three more succeeded after review. On 56 short requests, automatic
completions rose from 27 to 37 and wrong results fell from 11 to zero.
The report distinguishes the experiments from the numbered selections
now available in ClewKit.

The [selective classic experiment](docs/design/selective-classic.md) kept
all 209 automatic completions on the same host screens while cutting
AI calls from 211 to 13. It split locally first and returned to classic on
ties. The report also covers
the remaining unsupported suggestions and the weaker results on
unfamiliar wording. This experiment leaves the installed modes unchanged.

The [comparison of classic and batched matching](docs/design/batched-matching.md)
tested 433 requests with the same local model. Batched matching made
69% fewer calls, gave six fewer wrong results and completed two fewer
supported requests. The report includes end-to-end timings, the
unfamiliar wording tests and a check of whether the judge changed any
decisions.

Earlier tests on the reference app (host, `~/repositories/host`)
addressed two questions.

1. Is clewkit faster and cheaper than letting an agent generate the UI with A2UI alone?
2. Which small local model should be the optional default for clewkit's two planning AI jobs?

Everything here is reproducible. Model-comparison scripts and raw results are in `benchmarks/` in this repo
(see its `README.md`). The A2UI-vs-clewkit script needs Qt, so it lives in `host/benchmarks/`. Dates: measured 2026-12-19, llama.cpp build b13526.

## 1. A2UI alone vs clewkit

Same three requests (`checks/requests.feature`), 5 repeats each, fresh app and agent session per run,
Claude as the agent. Agent start-up (about 9 s, or 17.5 s for the two sessions clewkit starts) is not counted.
"End state" means the case's expected final screen was reached (panel open, item selected).

| | A2UI only (n=15) | clewkit + Claude splitter (n=15) | clewkit, no AI (n=90) |
|---|---|---|---|
| Wall time, median (p95) | 12.6 s (15.0 s) | 2.2 s (3.9 s) | 0.045 s (0.070 s) |
| First UI change, median | 8.0 s | 2.2 s | not measured |
| Total tokens, median | ~210k | ~34k | 0 |
| Output tokens, median | 654 | 8 | 0 |
| Agent tool calls, median | 5 (max 10) | 0 | 0 |
| End state reached | 6 / 15 | 14 / 15 | 90 / 90 |

- clewkit + Claude: about 2.1 s of the 2.2 s is the one AI call that splits the request. Local planning is about
  5 ms and driving the UI about 27 ms.
- "clewkit, no AI" uses a stub in place of the splitter (the request is one intent). It is the cost of clewkit
  itself, not a user-facing number.
- Token totals include cache reads. About 32k of clewkit's ~34k is the Claude agent's fixed prompt, re-read on
  each call; the two modes are not measured on identical terms, so read the ratio as indicative.
- A2UI's misses include malformed catalog calls (for example the target `shot_list.sh0040`).

Raw data: `host/benchmarks/results/live.json`, `local.json`.

### 1b. clewkit with the local model doing the splitting and tie-break

Same three requests, 5 repeats, Qwen3.5-2B (llama.cpp `llama-server`) as both splitter and judge, run through
The host with `CLEW_LLM_URL` set. No Claude call happens on a guided request, so Claude tokens are 0. The "first
request" rows are repeat 0 (the first request after the server started); "steady state" is repeats 1-4.

| Setup | n | median s | mean s | sd | min | p95 | max | plan median s | end state |
|---|---|---|---|---|---|---|---|---|---|
| A2UI alone | 15 | 12.64 | 12.11 | 1.79 | 8.14 | 15.01 | 15.01 | 0.00 | 6 / 15 |
| clewkit + Claude splitter | 15 | 2.19 | 1.99 | 0.81 | 1.12 | 3.92 | 3.92 | 2.13 | 14 / 15 |
| clewkit + local 2B, CPU, all | 15 | 0.84 | 1.65 | 1.87 | 0.45 | 5.63 | 5.63 | 0.73 | 15 / 15 |
|   first request (CPU) | 3 | 5.29 | 5.22 | 0.45 | 4.74 | 5.63 | 5.63 | 5.22 | 3 / 3 |
|   steady state (CPU) | 12 | 0.73 | 0.75 | 0.28 | 0.45 | 1.45 | 1.45 | 0.62 | 12 / 12 |
| clewkit + local 2B, GPU, all | 15 | 0.41 | 0.39 | 0.13 | 0.21 | 0.58 | 0.58 | 0.27 | 15 / 15 |
|   first request (GPU) | 3 | 0.34 | 0.34 | 0.07 | 0.27 | 0.41 | 0.41 | 0.21 | 3 / 3 |
|   steady state (GPU) | 12 | 0.43 | 0.41 | 0.13 | 0.21 | 0.58 | 0.58 | 0.29 | 12 / 12 |

- Local 2B is about 3x faster than the Claude splitter on CPU (steady state) and about 5x on GPU, with 15 / 15
  end states against 14 / 15.
- **Cold start:** on CPU the first request after the server starts takes 4.7-5.6 s (slower than Claude), because
  the server reads its fixed prompt for the first time. GPU shows no such penalty. A start-up warm-up with the
  real prompts is not built yet.
- Caveats: n is small (3 for first request, 12 for steady state). The run used `--jobs 3`, so three requests
  shared the one model server and the one machine at a time; single-request latency may be a little lower.
  The local model is only used when `CLEW_LLM_URL` is set; it is not the default in the test app yet.
- Per-call numbers for every model are in section 2. Detour classification and gap filling have no local-model
  numbers yet.

Raw data and the statistics script: `benchmarks/results/e2e/`, `benchmarks/e2e_stats.py`.

## 2. Small local model for splitting and tie-breaking

clewkit's two planning AI jobs are replaceable plugins (`Itemizer`, `Judge`). `clewkit[local-llm]` provides
`clew.local_llm.LocalLLM`, which does both with a small model behind any OpenAI-compatible server
(llama.cpp `llama-server`, Ollama, LM Studio) or in-process through `llama-cpp-python`. Output is constrained to
a JSON schema, one retry, then a safe fallback (the whole request as one intent; the local ranking order).
Consumers may use it, replace either job with their own model, or run with neither.

### Method

- Seven candidate models, all 4-bit (Q4_K_M) GGUF, each run on CPU (8 threads) and GPU (RTX 3090), one fresh
  `llama-server` per run, one warm-up request.
- `clew bench` over the host's `checks/bench.feature`: 16 requests, expected routes hand-checked from the scenario text.
  3 repeats at temperature 0 (so effectively 16 samples per model).
  - Splitter: latency; whether the route planned from its intents matches the expected route; whether it kept the
    intent count and identifiers such as `sh0040`.
  - Tie-breaker: the judge is forced on for every ambiguous choice (a stress setting; real use asks far less
    often), then the planned route is compared with the expected one.
- Quality: Claude (`claude -p`) scored each model's split of each request 1-5 for faithfulness, minimality and
  kept identifiers, with the 7 outputs anonymised and shuffled per request. 16 calls.
- References with no AI: planning the whole request as one intent gets **88%** of routes right; planning the
  case's own correct intents gets **100%**.

### Results

| Rank | Model | License | Size | Split, CPU (p95) | Split, GPU | Judge, CPU | Route ok (split) | Count ok | Route ok (judge) | Claude 1-5 |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Qwen3.5-2B | Apache-2.0 | 1.3 GB | 590 ms (901) | 148 ms | 703 ms | 88% | 94% | 100% | 4.56 |
| 2 | SmolLM3-3B | Apache-2.0 | 1.9 GB | 753 ms (1116) | 117 ms | 969 ms | 88% | 94% | 94-98% | 4.75 |
| 3 | Qwen3-1.7B | Apache-2.0 | 1.1 GB | 490 ms (791) | 107 ms | 573 ms | 88% | 88% | 100% | 4.56 |
| 4 | Gemma-4-E2B | Apache-2.0 | 3.1 GB | 1448 ms (1827) | 286 ms | 1109 ms | 88% | 94% | 100% | 4.88 |
| 5 | Qwen3.5-4B | Apache-2.0 | 2.7 GB | 1216 ms (1995) | 206 ms | 1684 ms | 88% | 94% | 100% | 4.69 |
| 6 | Phi-4-mini | MIT | 2.5 GB | 1025 ms (1606) | 122 ms | 1022 ms | 81% | 88% | 100% | 4.62 |
| 7 | Qwen3.5-0.8B | Apache-2.0 | 0.5 GB | 352 ms (528) | 119 ms | 362 ms | 94% | 94% | 94% | 3.88 |

All seven kept identifiers 100% of the time. For reference, Claude splits in about 2,100 ms.

### Recommendation (ranked choice)

1. **Qwen3.5-2B: the default.** Under 600 ms on CPU, 1.3 GB, perfect tie-breaking, 94% intent-count accuracy.
2. **SmolLM3-3B.** Second-best split quality; a little slower and a little less reliable as a judge.
3. **Qwen3-1.7B.** Fastest and smallest of the good models; same quality score as the 2B, but keeps the intent
   count less often.
4. **Gemma-4-E2B.** Best splits, but slowest on CPU and the largest file. Suited to machines with a GPU.
5. **Qwen3.5-4B** and 6. **Phi-4-mini:** not better than the smaller models, and slower. Phi-4-mini also had the
   lowest route accuracy.
7. **Qwen3.5-0.8B: "lite" only.** Fastest, but Claude rated its splits lowest (merged or garbled several
   requests; the route was right by luck on some).

Rejected as the default, and why: 4, 5 and 6 are slower with no matching gain; 7 is too low in quality; 2 and 3
are good alternatives rather than defaults.

### Caveats

- Small sample: one case is worth about 6 points, so the 81-94% route differences are 1-2 cases, which is noise.
  The Claude scores and the speeds separate the models better than the route rates do.
- The no-AI baseline already gets 88%: most of these requests match a single scenario, so splitting helps
  little here. It matters most for multi-part requests. Add more of them before trusting a model with those.
- Timings are single runs on one machine (RTX 3090, 2.6 GHz Xeon E5-2697 v3, 8 CPU threads). Some CPU runs
  overlapped with other work on the machine. Rerun on target hardware.
- Claude graded once; its scores are one opinion.
- The case set was written by the author of the benchmark from the scenario text. The host TODO still lists
  "check the scenarios by hand"; do that before treating the absolute numbers as final.

### Packaging notes

- **No bundling, no auto-download.** Even the smallest model (0.5 GB) is far over PyPI's default 100 MB file
  limit, and clewkit does not fetch models itself. The extra only runs a model the user supplies (a file for
  `llama-cpp-python`, or any local OpenAI-compatible server). This page recommends models; it does not install
  them. The recommended models' licenses (Apache-2.0, MIT) allow redistribution with their license text.
- **`llama-cpp-python` on older CPUs.** The prebuilt Windows wheel (0.3.38) crashed on import with an
  illegal-instruction error on a Haswell Xeon (AVX2, no AVX512), and a source build failed with the MinGW and
  llvm-mingw toolchains found here. The HTTP backend (`OpenAICompatBackend` with llama.cpp's prebuilt
  `llama-server`) had no such problem, which is why it is the backend used for these measurements.

### Rerun

```powershell
cd ~/repositories/clewkit
uv run python benchmarks/run_slm_benchmark.py --work-dir D:/slm-bench -o benchmarks/results/slm
```

Downloads about 15 GB, takes about 30 minutes, and spends 16 `claude -p` calls on grading (`--skip-grading`
avoids them). Test any other model or your own plugin with `clew bench --itemizer MODULE:ATTR --judge MODULE:ATTR`.
