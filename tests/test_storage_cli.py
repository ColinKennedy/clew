import json

import pytest

from clew.cli import main
from clew.persistence import Conversation, SQLitePlanStore, StaleConversation
from clew.storage_cli import storage_main


def test_plugin():
    calls = []

    def studio(parser):
        parser.add_argument("--profile")
        jobs = parser.add_subparsers().add_parser("jobs")
        inspect = jobs.add_subparsers().add_parser("inspect")
        inspect.add_argument("--job")
        inspect.add_argument("--json", action="store_true")
        inspect.set_defaults(handler=lambda a: calls.append((a.profile, a.job, a.json)) or 9)

    providers = {"studio": studio}
    with pytest.raises(SystemExit):
        storage_main(["studio", "--help"], providers)
    assert not calls
    args = ["studio", "--profile", "local", "jobs", "inspect", "--job", "R-1234", "--json"]
    assert storage_main(args, providers) == 9
    assert calls == [("local", "R-1234", True)]


def test_storage(tmp_path, capsys):
    path = str(tmp_path / "test.db")
    store = SQLitePlanStore(path)
    key = Conversation("user", "chat", "P")
    raw = json.dumps({"current": {"plan_id": "P"}, "password": "secret"})
    token = store.save(key, raw, None)
    with pytest.raises(ValueError):
        store.commit(key, token, {("steps?", "a"): b"abc"})
    with pytest.raises(StaleConversation):
        store.delete(key, "other")
    assert store.load(key).token == token
    for action in ("inspect", "stats", "validate", "export"):
        assert main(["storage", action, path, "--plan", "P"]) == 0
    output = capsys.readouterr().out
    assert "secret" not in output and "redacted" in output
    assert store.load(key).token == token
    store.delete(key, token)
    assert store.load(key) is None
