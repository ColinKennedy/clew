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
        """Answer each completion with the next reply."""
        self.replies = list(replies)
        self.calls: list[tuple[str, str, Mapping[str, object]]] = []

    def complete(
        self, system: str, user: str, schema: Mapping[str, object], max_tokens: int
    ) -> str:
        """Record the prompt, then return or raise the next reply."""
        self.calls.append((system, user, schema))
        # wanna-split: ignore[WS201,WS202]  # a helper would only wrap the fake reply
        reply = self.replies.pop(0)

        if isinstance(reply, Exception):
            raise reply

        return reply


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


def _step(step_id: str, action: str | None = None) -> Step:
    return Step(id=step_id, action=action)


def test_plays_both_roles() -> None:
    """Allow one local backend to serve as both itemizer and judge."""
    llm = LocalLLM(ScriptedBackend())
    assert isinstance(llm, Itemizer) and isinstance(llm, Judge)


def test_itemize_happy_path() -> None:
    """Convert a valid model reply into ordered intents."""
    backend = ScriptedBackend('["open shot sh0040", " read its frames ", ""]')
    llm = LocalLLM(backend)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["open shot sh0040", "read its frames"] == llm.itemize("open sh0040 then read frames")
    assert len(backend.calls) == 1 and "sh0040" in backend.calls[0][1]
    assert len(llm.latency_ms["itemize"]) == 1 and llm.stats["itemize_failed"] == 0


def test_itemize_retries_then_accepts() -> None:
    """Accept a valid retry after a malformed itemization."""
    llm = LocalLLM(ScriptedBackend("sure! here you go", '["a b"]'))
    assert ["a b"] == llm.itemize("x y")
    assert len(llm.latency_ms["itemize"]) == 2 and llm.stats["itemize_failed"] == 0


@pytest.mark.parametrize("bad", ["not json", "[]", '["ok", 3]', '{"a": 1}'])
def test_itemize_falls_back_to_the_whole_request(bad: str) -> None:
    """Keep the complete request when the model cannot split it reliably."""
    llm = LocalLLM(ScriptedBackend(bad, bad))
    assert ["do the thing"] == llm.itemize("do the thing")
    assert 1 == llm.stats["itemize_failed"]


def test_oserror_falls_back_instead_of_raising() -> None:
    """Fall back to local behavior when the model transport fails."""
    llm = LocalLLM(ScriptedBackend(ConnectionRefusedError("down"), TimeoutError("slow")))
    assert ["hello world"] == llm.itemize("hello world")
    assert 1 == llm.stats["itemize_failed"]
    judge = LocalLLM(ScriptedBackend(OSError("down"), OSError("down")))
    assert [] == judge.judge("x", [[_step("a")], [_step("b")]])
    assert 1 == judge.stats["judge_failed"]


def test_judge_filters_and_dedupes_indexes() -> None:
    """Discard invalid and duplicate candidate indexes from judge replies."""
    backend = ScriptedBackend("[2, 7, 2, -1, 0]")
    llm = LocalLLM(backend)
    assert [2, 0] == llm.judge("play it", [[_step("a")], [_step("b", "click b")], [_step("c")]])
    user = backend.calls[0][1]
    assert '"1": ["click b"]' in user and '"0": ["a"]' in user  # the action text, else the step id


def test_judge_fallback_keeps_local_order() -> None:
    """Preserve local ranking when model judgment is unavailable."""
    llm = LocalLLM(ScriptedBackend("nope", "nope"))
    assert [] == llm.judge("x", [[_step("a")], [_step("b")]])


@pytest.fixture
def server() -> Iterator[str]:
    """Serve the fake model endpoint on a local port."""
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
    assert '["one"]' == backend.complete("sys", "usr", schema, 99)
    backend.complete("sys", "usr", schema, 99)
    [body, _] = _Handler.seen
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "/v1/chat/completions" == body["path"]
    assert body["model"] == "tiny" and body["temperature"] == 0 and body["max_tokens"] == 99
    assert {
        "type": "json_schema",
        "json_schema": {"name": "answer", "schema": schema},
    } == body["response_format"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
    ] == body["messages"]
    assert {"enable_thinking": False} == body["chat_template_kwargs"]
    assert "Bearer k" == _Handler.headers_seen[0]
    assert {"prompt_tokens": 20, "completion_tokens": 4} == backend.usage


def test_local_llm_over_http(server: str) -> None:
    """Exercise the local model adapter through an HTTP endpoint."""
    assert ["one"] == LocalLLM(OpenAICompatBackend(server)).itemize("anything")


def test_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Construct the local backend from environment settings."""
    monkeypatch.setenv("CLEW_LLM_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("CLEW_LLM_MODEL", "m")
    backend = from_env().backend
    assert isinstance(backend, OpenAICompatBackend)
    assert backend.base_url == "http://127.0.0.1:1" and backend.model == "m"
