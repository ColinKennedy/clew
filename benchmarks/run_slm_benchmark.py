"""Rerun the whole small-model benchmark.

The stages are: download -> serve each model -> `clew bench` -> Claude grading -> table.

    uv run python benchmarks/run_slm_benchmark.py --work-dir D:/slm-bench -o benchmarks/results/slm

Downloads (skipped when already present): llama.cpp release binaries (Windows x64 CPU + CUDA
12.4) with `gh`,
and the candidate GGUF files with `huggingface_hub` (``pip install huggingface_hub``). On other
platforms pass
``--cpu-server`` / ``--cuda-server`` pointing at your own `llama-server`. Add a candidate by
appending to MODELS.
Pass ``--skip-grading`` to avoid spending Claude tokens (the grading is 16 `claude -p` calls).

Timings depend on the machine. Close other heavy programs while it runs, and report the CPU, GPU
and thread count.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import zipfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.host_fixture import HOST_ROOT

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # the clewkit checkout
LLAMA_CPP_TAG = "b13526"  # the release the published numbers used
MODELS = [  # (Hugging Face repo, file, license)
    ("unsloth/Qwen3.5-0.8B-GGUF", "Qwen3.5-0.8B-Q4_K_M.gguf", "Apache-2.0"),
    ("unsloth/Qwen3.5-2B-GGUF", "Qwen3.5-2B-Q4_K_M.gguf", "Apache-2.0"),
    ("unsloth/Qwen3.5-4B-GGUF", "Qwen3.5-4B-Q4_K_M.gguf", "Apache-2.0"),
    ("unsloth/Qwen3-1.7B-GGUF", "Qwen3-1.7B-Q4_K_M.gguf", "Apache-2.0"),
    ("ggml-org/SmolLM3-3B-GGUF", "SmolLM3-Q4_K_M.gguf", "Apache-2.0"),
    ("unsloth/Phi-4-mini-instruct-GGUF", "Phi-4-mini-instruct-Q4_K_M.gguf", "MIT"),
    ("unsloth/gemma-4-E2B-it-GGUF", "gemma-4-E2B-it-Q4_K_M.gguf", "Apache-2.0"),
]


def run(cmd: list[str]) -> None:
    """Print a command, run it and fail if it fails."""
    print("+", " ".join(map(str, cmd)), flush=True)
    subprocess.run(cmd, check=True)


def fetch_server(work: Path, flavor: str) -> Path:
    """Return `llama-server.exe` for the CPU or CUDA build, downloading it if missing."""
    target = work / f"llama-{flavor}"
    exe = next(target.rglob("llama-server.exe"), None) if target.exists() else None

    if exe:
        return exe

    target.mkdir(parents=True, exist_ok=True)
    names = [
        f"llama-{LLAMA_CPP_TAG}-bin-win-{'cpu-x64' if flavor == 'cpu' else 'cuda-12.4-x64'}.zip"
    ]

    if flavor == "cuda":
        names.append("cudart-llama-bin-win-cuda-12.4-x64.zip")

    for name in names:
        run(
            [
                "gh",
                "release",
                "download",
                LLAMA_CPP_TAG,
                "-R",
                "ggml-org/llama.cpp",
                "-p",
                name,
                "-D",
                str(target),
                "--clobber",
            ]
        )

        with zipfile.ZipFile(target / name) as z:
            z.extractall(target / "x")

    return next(target.rglob("llama-server.exe"))


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--work-dir",
        type=Path,
        required=True,
        help="where binaries, models and the index go (~15 GB)",
    )
    ap.add_argument("-o", "--output", type=Path, required=True)
    ap.add_argument("--scenarios", type=Path, default=HOST_ROOT / "scenarios")
    ap.add_argument("--cases", type=Path, default=HOST_ROOT / "checks" / "bench.feature")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--threads", type=int, default=8, help="CPU threads for the CPU runs")
    ap.add_argument("--cpu-server", type=Path)
    ap.add_argument("--cuda-server", type=Path, help="omit to skip GPU runs")
    ap.add_argument("--no-gpu", action="store_true")
    ap.add_argument("--skip-grading", action="store_true")

    return ap.parse_args()


def _download_models(models: Path) -> None:
    """Fetch every benchmark model that is not already in `models`."""
    # NOTE: `huggingface_hub` is not a project dependency; only this code path needs it.
    from huggingface_hub import hf_hub_download

    # wanna-split: ignore[WS208]  # the helper is already just this loop
    for repo, filename, _ in MODELS:
        if not (models / filename).exists():
            hf_hub_download(repo, filename, local_dir=models)


def main() -> int:
    """Download models and servers, run the matrix, grade it and build the table."""
    args = _parse_args()

    work = args.work_dir
    models = work / "models"
    models.mkdir(parents=True, exist_ok=True)

    _download_models(models)

    cpu = args.cpu_server or fetch_server(work, "cpu")
    cuda = None if args.no_gpu else (args.cuda_server or fetch_server(work, "cuda"))

    index = work / "index"
    run(
        [
            "uv",
            "run",
            "--project",
            str(ROOT),
            "clew",
            "index",
            str(args.scenarios),
            "--output",
            str(index),
            "--model",
            "BAAI/bge-small-en-v1.5",
            "--download",
        ]
    )
    matrix = args.output / "matrix"
    cmd = [
        sys.executable,
        str(HERE / "slm_matrix.py"),
        "--models-dir",
        str(models),
        "--cpu-server",
        str(cpu),
        "--index",
        str(index),
        "--scenarios",
        str(args.scenarios),
        "--cases",
        str(args.cases),
        "--repeats",
        str(args.repeats),
        "--threads",
        str(args.threads),
        "-o",
        str(matrix),
    ]

    if cuda:
        cmd += ["--cuda-server", str(cuda)]

    run(cmd)
    quality = args.output / "quality.json"

    if not args.skip_grading:
        run(
            [
                sys.executable,
                str(HERE / "grade_outputs.py"),
                str(matrix),
                "--cases",
                str(args.cases),
                "-o",
                str(quality),
            ]
        )

    sizes = {Path(f).stem: round((models / f).stat().st_size / 1e6) for _, f, _ in MODELS}
    (args.output / "sizes.json").write_text(json.dumps(sizes), encoding="utf-8")
    table = [
        sys.executable,
        str(HERE / "matrix_table.py"),
        str(matrix),
        "--sizes",
        str(args.output / "sizes.json"),
        "-o",
        str(args.output / "table.json"),
    ]

    if quality.exists():
        table += ["--quality", str(quality)]

    run(table)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
