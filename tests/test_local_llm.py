"""LocalLLM, its backends and the model download, with fakes: no network model, no real server."""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator, Mapping
from typing import ClassVar

import pytest

from clew.local_llm import LocalLLM, OpenAICompatBackend, from_env
from clew.model import Step
from clew.plugins import Itemizer, Judge


class ScriptedBackend:
    """Replies with the given texts in order (an exception instance is raised instead)."""

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str, Mapping[str, object]]] = []

    def complete(
        self, system: str, user: str, schema: Mapping[str, object], max_tokens: int
    ) -> str:
        self.calls.append((system, user, schema))
        reply = self.replies.pop(0)

        if isinstance(reply, Exception):
            raise reply

        return reply


def step(step_id: str, action: str | None = None) -> Step:
    return Step(id=step_id, action=action)


def test_plays_both_roles() -> None:
    """Allow one local backend to serve as both itemizer and judge."""
    llm = LocalLLM(ScriptedBackend())
    assert isinstance(llm, Itemizer) and isinstance(llm, Judge)


def test_itemize_happy_path() -> None:
    """Convert a valid model reply into ordered intents."""
    backend = ScriptedBackend('["open shot sh0040", " read its frames ", ""]')
    llm = LocalLLM(backend)
    assert llm.itemize("open sh0040 then read frames") == ["open shot sh0040", "read its frames"]
    assert len(backend.calls) == 1 and "sh0040" in backend.calls[0][1]
    assert len(llm.latency_ms["itemize"]) == 1 and llm.stats["itemize_failed"] == 0


def test_itemize_retries_then_accepts() -> None:
    """Accept a valid retry after a malformed itemization."""
    llm = LocalLLM(ScriptedBackend("sure! here you go", '["a b"]'))
    assert llm.itemize("x y") == ["a b"]
    assert len(llm.latency_ms["itemize"]) == 2 and llm.stats["itemize_failed"] == 0


@pytest.mark.parametrize("bad", ["not json", "[]", '["ok", 3]', '{"a": 1}'])
def test_itemize_falls_back_to_the_whole_request(bad: str) -> None:
    """Keep the complete request when the model cannot split it reliably."""
    llm = LocalLLM(ScriptedBackend(bad, bad))
    assert llm.itemize("do the thing") == ["do the thing"]
    assert llm.stats["itemize_failed"] == 1


def test_oserror_falls_back_instead_of_raising() -> None:
    """Fall back to local behavior when the model transport fails."""
    llm = LocalLLM(ScriptedBackend(ConnectionRefusedError("down"), TimeoutError("slow")))
    assert llm.itemize("hello world") == ["hello world"]
    assert llm.stats["itemize_failed"] == 1
    judge = LocalLLM(ScriptedBackend(OSError("down"), OSError("down")))
    assert judge.judge("x", [[step("a")], [step("b")]]) == []
    assert judge.stats["judge_failed"] == 1


def test_judge_filters_and_dedupes_indexes() -> None:
    """Discard invalid and duplicate candidate indexes from judge replies."""
    backend = ScriptedBackend("[2, 7, 2, -1, 0]")
    llm = LocalLLM(backend)
    assert llm.judge("play it", [[step("a")], [step("b", "click b")], [step("c")]]) == [2, 0]
    user = backend.calls[0][1]
    assert '"1": ["click b"]' in user and '"0": ["a"]' in user  # the action text, else the step id


def test_judge_fallback_keeps_local_order() -> None:
    """Preserve local ranking when model judgment is unavailable."""
    llm = LocalLLM(ScriptedBackend("nope", "nope"))
    assert llm.judge("x", [[step("a")], [step("b")]]) == []


class _Handler(http.server.BaseHTTPRequestHandler):
    seen: ClassVar[list[dict[str, object]]] = []
    headers_seen: ClassVar[list[str | None]] = []

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append({"path": self.path, **body})
        type(self).headers_seen.append(self.headers.get("Authorization"))
        reply = {
            "choices": [{"message": {"content": '["one"]'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
        }
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    _Handler.seen, _Handler.headers_seen = [], []
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def test_openai_compat_request_and_usage(server: str) -> None:
    """Verify the compatible request format and token usage accounting."""
    backend = OpenAICompatBackend(server + "/", model="tiny", api_key="k")
    schema = {"type": "array", "items": {"type": "string"}}
    assert backend.complete("sys", "usr", schema, 99) == '["one"]'
    backend.complete("sys", "usr", schema, 99)
    [body, _] = _Handler.seen
    assert body["path"] == "/v1/chat/completions"
    assert body["model"] == "tiny" and body["temperature"] == 0 and body["max_tokens"] == 99
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "answer", "schema": schema},
    }
    assert body["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
    ]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert _Handler.headers_seen[0] == "Bearer k"
    assert backend.usage == {"prompt_tokens": 20, "completion_tokens": 4}


def test_local_llm_over_http(server: str) -> None:
    """Exercise the local model adapter through an HTTP endpoint."""
    assert LocalLLM(OpenAICompatBackend(server)).itemize("anything") == ["one"]


def test_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Construct the local backend from environment settings."""
    monkeypatch.setenv("CLEW_LLM_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("CLEW_LLM_MODEL", "m")
    backend = from_env().backend
    assert isinstance(backend, OpenAICompatBackend)
    assert backend.base_url == "http://127.0.0.1:1" and backend.model == "m"
