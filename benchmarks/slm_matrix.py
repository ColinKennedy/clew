"""Run `clew bench` for every (model, device) pair against a local llama.cpp `llama-server`.

Usage: python benchmarks/slm_matrix.py --models-dir D --cpu-server X --cuda-server Y --index I
-o OUT_DIR
Each pair starts a fresh server on a free port, waits until it is healthy, runs the bench, stops it.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.host_fixture import HOST_ROOT

ROOT = Path(__file__).resolve().parents[1]  # the clewkit checkout



def free_port() -> int:
    """Return a local TCP port that is free right now."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))

        return int(s.getsockname()[1])


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--models-dir", type=Path, required=True)
    ap.add_argument("--cpu-server", type=Path, required=True)
    ap.add_argument("--cuda-server", type=Path)
    ap.add_argument("--index", type=Path, required=True)
    ap.add_argument("--cases", type=Path, default=HOST_ROOT / "checks" / "bench.feature")
    ap.add_argument("--scenarios", type=Path, default=HOST_ROOT / "scenarios")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("-o", "--output", type=Path, required=True)

    return ap.parse_args()


def main() -> int:
    """Benchmark every model file on each device and save the results."""
    args = _parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    models = sorted(args.models_dir.glob("*.gguf"))
    devices = [("cpu", args.cpu_server, ["-ngl", "0", "-t", str(args.threads)])]

    if args.cuda_server:
        devices.append(("gpu", args.cuda_server, ["-ngl", "99"]))

    for model in models:
        if args.only and not any(o in model.name for o in args.only):
            continue

        for device, server, flags in devices:
            out = args.output / f"{model.stem}.{device}.json"

            if out.exists():
                continue

            port = free_port()
            log = (args.output / f"{model.stem}.{device}.log").open("w")
            proc = subprocess.Popen(
                [
                    str(server),
                    "-m",
                    str(model),
                    "--port",
                    str(port),
                    "-c",
                    "4096",
                    "--jinja",
                    "--no-webui",
                    *flags,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=server.parent,
            )

            try:
                deadline = time.time() + 240

                while time.time() < deadline:
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2)

                        break
                    except Exception as error:
                        if proc.poll() is not None:
                            raise RuntimeError(f"server exited early; see {log.name}") from error

                        time.sleep(1)

                env = {
                    **os.environ,
                    "CLEW_LLM_URL": f"http://127.0.0.1:{port}",
                    "CLEW_LLM_MODEL": model.stem,
                }
                # warm-up request so one-time load/compile cost is not charged to the first case
                subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        (
                            "from clew.local_llm import from_env; from_env().itemize('warm up the "
                            "server')"
                        ),
                    ],
                    env=env,
                    check=False,
                    capture_output=True,
                )
                cmd = [
                    "uv",
                    "run",
                    "--project",
                    str(ROOT),
                    "clew",
                    "bench",
                    str(args.cases),
                    str(args.scenarios),
                    "--index",
                    str(args.index),
                    "--repeats",
                    str(args.repeats),
                    "--itemizer",
                    "clew.local_llm:from_env",
                    "--judge",
                    "clew.local_llm:from_env",
                    "--output",
                    str(out),
                ]
                r = subprocess.run(cmd, env=env, capture_output=True, text=True)
                print(
                    f"{model.stem} [{device}] rc={r.returncode}"
                    f"\n{r.stdout[-700:]}{r.stderr[-300:]}",
                    flush=True,
                )
            finally:
                proc.terminate()

                try:
                    proc.wait(15)
                except subprocess.TimeoutExpired:
                    proc.kill()

                log.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
