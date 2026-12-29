"""Optional small local model for clewkit's two planning AI jobs (extra: ``clewkit[local-llm]``).

``LocalLLM`` is an ``Itemizer`` and a ``Judge``. It is only one choice: a host may pass any other
itemizer, judge or gap filler, or none. The model runs behind a small ``ChatBackend``:

* ``OpenAICompatBackend``: any local OpenAI-compatible server (llama.cpp ``llama-server``, Ollama,
  LM Studio). Standard library only; nothing to compile.
* ``LlamaCppBackend``: in-process through ``llama-cpp-python`` (install the ``local-llm`` extra).

Both ask for JSON that matches a schema, so a small model cannot answer in prose. If the answer
is still unusable after one retry, ``LocalLLM`` falls back to a safe value (the whole request as
one intent; the local ranking order) and counts the failure in ``stats``.

Example::

    from clew.local_llm import LocalLLM, OpenAICompatBackend
    llm = LocalLLM(OpenAICompatBackend(url))
    planner = Planner.from_paths(scenarios, itemizer=llm, judge=llm)
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, cast

from clew.model import Step
from clew.plugins import Feedback, JudgeBatch
from clew.telemetry import span

__all__ = [
    "GUIDED_ITEMIZE_PROMPT",
    "GUIDED_JUDGE_PROMPT",
    "ITEMIZE_PROMPT",
    "ITEMIZE_SCHEMA",
    "JUDGE_PROMPT",
    "JUDGE_SCHEMA",
    "ChatBackend",
    "LlamaCppBackend",
    "LocalLLM",
    "OpenAICompatBackend",
    "from_env",
]

ITEMIZE_SCHEMA: dict[str, object] = {
    "type": "array",
    "items": {"type": "string", "minLength": 2},
    "minItems": 1,
    "maxItems": 8,
}
JUDGE_SCHEMA: dict[str, object] = {
    "type": "array",
    "items": {"type": "integer"},
    "minItems": 1,
    "maxItems": 8,
}

ITEMIZE_PROMPT = """\
You split a user's request about a desktop app into the ordered list of separate UI intents.
Rules:
- One short intent per distinct thing the user wants done or shown, in the order they said it.
- Keep names and identifiers exactly as written (for example sh0040, ORBIT, v003).
- Do not invent steps. Do not explain. A single-goal request is a list with one intent.
- Answer with only a JSON array of strings.
Examples:
Request: "show my tasks and open the newest one"
["show my tasks", "open the newest task"]
Request: "open the render settings"
["open the render settings"]
Request: "find shot sh0010, then compare its last two takes, then leave a note"
["find shot sh0010", "compare its last two takes", "leave a note"]
"""

JUDGE_PROMPT = """\
You choose which candidate best matches what the user wants. Each candidate is a list of UI steps.
Prefer the candidate that does exactly what the intent says, with no unrelated extra steps, and
that covers all of it. Answer with only a JSON array of the candidate numbers, best first,
listing every candidate once.
"""

GUIDED_ITEMIZE_PROMPT = ITEMIZE_PROMPT + """\
A first attempt did not match what the user wanted. The user marked some planned steps as bad
and may have explained why. Split the request again so the new intents avoid those mistakes and
follow the explanation. Preserve accepted steps and copy the intents that still describe them
verbatim. Answer with only a JSON array of strings.
"""

GUIDED_JUDGE_PROMPT = JUDGE_PROMPT + """\
The user rejected an earlier plan. Use their explanation and the rejected steps to prefer
candidates that avoid what they disliked.
"""


class ChatBackend(Protocol):
    """Runs one chat request; returns the model's text, constrained to ``schema`` where possible."""

    def complete(
        self, system: str, user: str, schema: Mapping[str, object], max_tokens: int
    ) -> str:
        """Return the model's reply to the prompts, as JSON text that follows ``schema``."""


@dataclass
class OpenAICompatBackend:
    """A local OpenAI-compatible chat server. ``extra`` is merged into the request body."""

    base_url: str = "http://127.0.0.1:8080"
    model: str = "local"
    timeout: float = 60.0
    api_key: str | None = None
    # Qwen-style models "think" first unless told not to; other servers ignore unknown fields.
    extra: dict[str, object] = field(
        default_factory=lambda: {"chat_template_kwargs": {"enable_thinking": False}}
    )
    usage: dict[str, int] = field(default_factory=dict)  # cumulative prompt/completion tokens

    def complete(
        self, system: str, user: str, schema: Mapping[str, object], max_tokens: int
    ) -> str:
        """Request a JSON reply from the server's chat completions API."""
        body: dict[str, object] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": schema},
            },
            **self.extra,
        }
        headers = {"Content-Type": "application/json"}

        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        request = urllib.request.Request(
            self.base_url.rstrip("/") + "/v1/chat/completions",
            data=json.dumps(body).encode(),
            headers=headers,
        )

        with (
            span("clew.local_llm.http", clew_url=request.full_url),
            urllib.request.urlopen(request, timeout=self.timeout) as response,
        ):
            reply = cast(dict[str, object], json.load(response))

        _add_usage(self.usage, reply.get("usage"))
        choices = cast(list[dict[str, dict[str, str]]], reply["choices"])

        return choices[0]["message"]["content"]


class LlamaCppBackend:
    """In-process ``llama-cpp-python``. ``n_gpu_layers=-1`` uses the GPU if the build has one."""

    def __init__(self, model_path: str | Path, *, n_gpu_layers: int = 0, n_ctx: int = 4096) -> None:
        """Load the model file in this process."""
        try:
            # NOTE: needs the optional `local-llm` extra, so only the code that uses it imports it.
            from llama_cpp import Llama  # type: ignore[import-not-found,unused-ignore]
        except ImportError as exc:
            raise ImportError(
                "LlamaCppBackend needs llama-cpp-python: pip install 'clewkit[local-llm]'"
            ) from exc

        self.usage: dict[str, int] = {}

        with span(
            "clew.local_llm.load_model", clew_path=str(model_path), clew_n_gpu_layers=n_gpu_layers
        ):
            self._llm = Llama(
                model_path=str(model_path), n_gpu_layers=n_gpu_layers, n_ctx=n_ctx, verbose=False
            )

    def complete(
        self, system: str, user: str, schema: Mapping[str, object], max_tokens: int
    ) -> str:
        """Run one chat completion and return the reply text."""
        reply = cast(
            dict[str, object],
            self._llm.create_chat_completion(
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={"type": "json_object", "schema": dict(schema)},
                temperature=0,
                max_tokens=max_tokens,
            ),
        )
        _add_usage(self.usage, reply.get("usage"))
        choices = cast(list[dict[str, dict[str, str]]], reply["choices"])

        return choices[0]["message"]["content"]


class LocalLLM:
    """An ``Itemizer`` and a ``Judge`` backed by a small model. Either role can be used alone."""

    def __init__(self, backend: ChatBackend, *, retries: int = 1) -> None:
        """Wrap ``backend`` and start empty latency and failure counts."""
        self.backend = backend
        self.retries = retries
        self.latency_ms: dict[str, list[float]] = {"itemize": [], "judge": []}
        self.stats = {"itemize_failed": 0, "judge_failed": 0}

    def _ask(
        self, job: str, system: str, user: str, schema: Mapping[str, object], kind: type,
        *, once: bool = False,
    ) -> list[object] | None:
        for _ in range(1 if once else self.retries + 1):
            t0 = time.perf_counter()

            try:
                with span("clew.local_llm.complete", clew_llm_job=job):
                    text = self.backend.complete(system, user, schema, 256)
            except (
                OSError
            ):  # server down, timeout: planning must still work, so use the local fallback
                text = ""

            self.latency_ms[job].append((time.perf_counter() - t0) * 1000)

            if (value := _parse_array(text, kind)) is not None:
                return value

        self.stats[f"{job}_failed"] += 1

        return None

    def itemize(self, request: str) -> list[str]:
        """Split a request into intents. Returns the whole request if the model fails."""
        value = self._ask(
            "itemize", ITEMIZE_PROMPT, f"Request: {json.dumps(request)}", ITEMIZE_SCHEMA, str
        )

        return [str(v).strip() for v in value if str(v).strip()] if value else [request]

    def itemize_guided(
        self, request: str, previous: Sequence[str], feedback: Feedback
    ) -> list[str]:
        """Split ``request`` again, knowing what the user disliked about ``previous``."""
        user = (
            f"Request: {json.dumps(request)}\nPrevious intents: {json.dumps(list(previous))}\n"
            f"{_feedback_text(feedback)}"
        )
        value = self._ask("itemize", GUIDED_ITEMIZE_PROMPT, user, ITEMIZE_SCHEMA, str)

        return [str(v).strip() for v in value if str(v).strip()] if value else list(previous)

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        """Rank the candidates for ``intent``."""
        return self._judge(intent, candidates, JUDGE_PROMPT, "")

    def judge_batch(self, batch: JudgeBatch) -> list[int]:
        """One response for every decision. Never retry or fill in a missing answer."""
        return cast(list[int], self._ask_batch_indexes(batch) or [])

    def _ask_batch_indexes(self, batch: JudgeBatch) -> list[object] | None:
        """Ask once for exactly one integer per question."""
        count = len(batch.questions)
        schema = {
            "type": "array", "items": {"type": "integer", "minimum": -1},
            "minItems": count, "maxItems": count,
        }

        return self._ask(
            "judge", "Judge UI choices. Answer in JSON.", batch.prompt(), schema, int, once=True
        )

    def judge_guided(
        self, intent: str, candidates: Sequence[Sequence[Step]], feedback: Feedback
    ) -> list[int]:
        """Rank the candidates for ``intent``, taking the user's feedback into account."""
        return self._judge(intent, candidates, GUIDED_JUDGE_PROMPT, _feedback_text(feedback))

    def _judge(
        self, intent: str, candidates: Sequence[Sequence[Step]], prompt: str, extra: str
    ) -> list[int]:
        options = {
            str(i): [step.action or step.look or step.id for step in path]
            for i, path in enumerate(candidates)
        }
        user = f"Intent: {json.dumps(intent)}\nCandidates: {json.dumps(options)}"

        if extra:
            user += "\n" + extra

        value = self._ask("judge", prompt, user, JUDGE_SCHEMA, int)

        if not value:
            return []

        return [i for i in dict.fromkeys(cast(list[int], value)) if 0 <= i < len(candidates)]


def _add_usage(total: dict[str, int], usage: object) -> None:
    """Add the integer counts in a server's ``usage`` object (nested detail objects are skipped)."""
    if isinstance(usage, dict):
        for key, value in usage.items():
            if isinstance(value, int) and not isinstance(value, bool):
                total[key] = total.get(key, 0) + value


def _parse_array(text: str, kind: type) -> list[object] | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None

    if isinstance(value, list) and value and all(type(item) is kind for item in value):
        return value

    return None


def _feedback_text(feedback: Feedback) -> str:
    lines = [f"User said: {json.dumps(feedback.note)}"] if feedback.note else []

    if feedback.rejected:
        lines.append(f"Rejected steps: {json.dumps(list(feedback.rejected))}")

    if feedback.accepted:
        lines.append(f"Accepted steps: {json.dumps(list(feedback.accepted))}")

    return "\n".join(lines)


def from_env() -> LocalLLM:
    """A ``LocalLLM`` for the server named by ``CLEW_LLM_URL`` (and optional ``CLEW_LLM_MODEL``).

    Handy as a hook value: ``clew bench --itemizer clew.local_llm:from_env``.
    """
    url = os.environ.get("CLEW_LLM_URL", "http://127.0.0.1:8080")

    return LocalLLM(OpenAICompatBackend(url, os.environ.get("CLEW_LLM_MODEL", "local")))
