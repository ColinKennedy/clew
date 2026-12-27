# ClewKit benchmarks

Run `git lfs pull` before replaying saved responses or analyzing raw results.
Git LFS holds per-run measurements, model responses, detailed grading and
audit logs. Scripts, authored inputs, Markdown and aggregate summaries such
as `results/slm/table.json` and `results/e2e/stats.json` use regular Git.

Model-agnostic speed and quality measurements for clewkit's AI plugins. Analysis and results: [BENCHMARKS.md](../BENCHMARKS.md).
The cases and scenarios come from the reference app (`../host`); pass `--scenarios` and `--cases` to use your own.

| Script | What it does | Spends tokens? |
|---|---|---|
| [Compare Python and YAML drivers](drivers/README.md) | Time and verify the same selections in two apps. | No |
| [Compare chat tool calls](drivers/README.md#what-happens-in-chat) | Compare asking the agent to select each item with asking Clew to run both steps. | Only with `--live` |
| `run_slm_benchmark.py` | Everything below: download, serve each model, bench, grade, table. | 16 grading calls (`--skip-grading` avoids them) |
| `slm_matrix.py` | One `clew bench` per (model, device) against a local `llama-server`. | No |
| `grade_outputs.py` | Blind Claude grading (1-5) of each model's request splits (`claude -p`). | 16 calls |
| `matrix_table.py` | Merge matrix JSON + grading into one table. | No |

```powershell
uv run python benchmarks/run_slm_benchmark.py --work-dir D:/slm-bench --output benchmarks/results/slm
```

Needs `gh`, `huggingface_hub` and about 15 GB. Raw results of the published run: `results/slm/` (`matrix/` per model and device, `quality.json`, `table.json`).
To test one model or your own plugin directly: `clew bench CASES SCENARIOS --index INDEX --itemizer MODULE:ATTR --judge MODULE:ATTR --output out.json`.
The A2UI-vs-clewkit latency script (needs Qt) is `host/benchmarks/latency.py`.

End-to-end statistics (A2UI, Claude splitter, local splitter on CPU and GPU): `python benchmarks/e2e_stats.py benchmarks/results/e2e --output benchmarks/results/e2e/stats.md`. The inputs are the `latency.py` result files in `results/e2e/`.

A2UI routes by model (full session, slim session, A2UI Express, app-built UI): `python benchmarks/a2ui_stats.py benchmarks/results/e2e/a2ui-variants.json --output benchmarks/results/e2e/a2ui-variants.md`. The input comes from `host/benchmarks/a2ui_matrix.py`, which needs Qt and a signed-in Claude agent.
