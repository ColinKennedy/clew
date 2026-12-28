"""Inspect a local workflow file or invoke an installed provider's command."""

import argparse
import json
import sqlite3
import zlib
from collections.abc import Callable, Mapping, Sequence
from importlib.metadata import entry_points
from pathlib import Path
from typing import cast

from clew.persistence import TABLES, Conversation, SavedConversation, SQLitePlanStore
from clew.telemetry import span, traced

_BUILTINS = ("inspect", "stats", "validate", "export", "cleanup", "migrate", "recover")
Provider = Callable[[argparse.ArgumentParser], None]


def _redact(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: "[redacted]"
            if any(
                word in key.lower()
                for word in ("secret", "token", "password", "api_key", "authorization")
            )
            else _redact(v)
            for key, v in value.items()
        }

    if isinstance(value, list):
        return [_redact(v) for v in value]

    return value


def _required_record(store: SQLitePlanStore, key: Conversation) -> SavedConversation:
    """Load a saved plan that must exist."""
    record = store.load(key)

    if not record:
        raise ValueError("Missing plan.")

    return record


def _inspect_conversation(args: argparse.Namespace, store: SQLitePlanStore) -> int:
    """Print one page of a conversation's plan summaries, the current plan first."""
    key = Conversation(args.owner, args.chat)

    if not 1 <= args.limit <= 100 or args.offset < 0:
        raise ValueError("Invalid inspection page.")

    desktop = store.read_rows(key, "summaries", "current").get("current")
    remaining = args.limit

    if desktop and not args.offset:
        print(json.dumps(dict(json.loads(desktop), state_version=store.version(key))))
        remaining -= 1

    if remaining:
        offset = max(0, args.offset - int(desktop is not None))

        for item in store.summaries(key, offset, remaining):
            print(json.dumps(item))

    return 0


def _print_inspection(
    conversation: tuple[str, str], record: SavedConversation, data: Mapping[str, object],
    receipts: tuple[set[str], set[str]],
) -> None:
    """Print one line describing a saved plan and its attempts."""
    owner, chat = conversation
    sent, verified = receipts
    current = cast(dict[str, object], data.get("current", {}))
    print(
        json.dumps(
            {
                "owner": owner,
                "chat": chat,
                "plan_id": current.get("plan_id"),
                "revision": current.get("revision"),
                "state_version": record.token,
                "origin": data.get("origin"),
                "attempts": len(sent), "unverified": sorted(sent - verified),
                "waiting": bool(cast(dict[str, object],
                    current.get("state") or {}).get("tracker", {})) and
                    bool(current["state"]["tracker"]["waiting_for"]),  # type: ignore[index]
            }
        )
    )


def _receipts(data: Mapping[str, object]) -> tuple[set[str], set[str]]:
    """Return the attempt IDs that were dispatched, and those that were verified."""
    events = cast(list[dict[str, str]], data.get("events", []))
    sent = {e["attempt_id"] for e in events if e["operation"] == "dispatch"}
    verified = {e["attempt_id"] for e in events if e["operation"] == "verified"}

    return sent, verified


# wanna-split: ignore[WS201] # one pass over the matching plans; the receipts are already split out
def _select_plans(
    args: argparse.Namespace, db: sqlite3.Connection, store: SQLitePlanStore
) -> list[dict[str, object]]:
    """Check each selected plan's receipts. Collect it to export, or print a line about it."""
    rows = db.execute(
        "SELECT owner,chat,slot FROM conversations WHERE (? IS NULL OR owner=?) "
        "AND (? IS NULL OR chat=?) ORDER BY owner,chat,slot",
        (args.owner, args.owner, args.chat, args.chat),
    )
    matches = []

    for owner, chat, slot in rows:
        record = _required_record(store, Conversation(owner, chat, slot))

        data = record.read()
        current = cast(dict[str, object], data.get("current", {}))

        if args.plan and current.get("plan_id") != args.plan:
            continue

        sent, verified = _receipts(data)

        if args.provider == "validate" and verified - sent:
            raise ValueError("Receipt without a corresponding dispatch.")

        if args.provider == "export":
            matches.append(data)
        elif args.provider == "inspect":
            _print_inspection((owner, chat), record, data, (sent, verified))

    return matches


def _local(args: argparse.Namespace) -> int:
    if args.provider == "migrate":
        print(json.dumps({"records": SQLitePlanStore.migrate(Path(args.database), args.to)}))

        return 0

    if args.provider == "recover":
        if not args.owner or not args.chat:
            raise ValueError("Supply --owner and --chat.")

        key = Conversation(args.owner, args.chat, args.plan or "")
        store = SQLitePlanStore(args.database, readonly=True)
        print(json.dumps({"repaired": store.recover(key, args.backup, args.to)}))

        return 0

    if args.provider == "cleanup":
        if not args.owner or not args.chat or not args.plan:
            raise ValueError("Supply --owner, --chat and --plan.")

        key = Conversation(args.owner, args.chat, args.plan)
        store = SQLitePlanStore(args.database, readonly=not args.apply)
        record = _required_record(store, key)

        print(json.dumps(store.cleanup(key, record.token, apply=args.apply)))

        return 0

    store = SQLitePlanStore(args.database, readonly=True)

    with store.connection() as db:
        if args.provider == "stats" and (args.owner or args.chat or args.plan):
            raise ValueError("stats covers the full local file. Use inspect to select a plan.")

        if args.provider == "stats":
            print(
                json.dumps(
                    {
                        t: dict(
                            zip(
                                ("rows", "bytes"),
                                db.execute(
                                    f"SELECT count(*),coalesce(sum(length(payload)),0) FROM {t}"
                                ).fetchone(),
                                strict=True,
                            )
                        )
                        for t in TABLES
                    }
                )
            )

            return 0

        if args.provider == "validate" and (
            db.execute("PRAGMA quick_check").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("Invalid database structure.")

        if args.provider == "inspect" and args.owner and args.chat and not args.plan:
            return _inspect_conversation(args, store)

        matches = _select_plans(args, db, store)

        if args.provider == "export":
            if len(matches) != 1:
                raise ValueError("Select exactly one plan. Check owner and chat.")

            print(json.dumps(_redact(matches[0])))

    return 0


def _add_builtin_commands(
    commands: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    """Add the local database commands."""
    for command in _BUILTINS:
        child = commands.add_parser(command)
        child.add_argument("database")

        if command == "recover":
            child.add_argument("--backup", type=Path, required=True)

        if command in ("migrate", "recover"):
            child.add_argument("--to", type=Path, required=True)

        if command == "cleanup":
            child.add_argument("--apply", action="store_true", help="Remove preview views.")

        child.add_argument("--limit", type=int, default=25)
        child.add_argument("--offset", type=int, default=0)
        child.add_argument("--owner")
        child.add_argument("--chat")
        child.add_argument("--plan", required=command == "export")
        child.set_defaults(handler=_local)


def _storage_parser(
    argv: Sequence[str], providers: dict[str, Provider] | None
) -> argparse.ArgumentParser:
    """Build the parser, letting only the chosen provider add its own arguments."""
    parser = argparse.ArgumentParser(prog="clew storage")
    commands = parser.add_subparsers(dest="provider", required=True)
    _add_builtin_commands(commands)

    with span("clew.storage.providers"):
        installed = tuple(entry_points(group="clew.storage"))
        names = set(providers or {}) | {ep.name for ep in installed}

        for name in sorted(names - set(_BUILTINS)):
            child = commands.add_parser(name)

            if argv and argv[0] == name:
                options = [ep.load for ep in installed if ep.name == name]
                custom = (providers or {}).get(name)

                if len(options) + int(custom is not None) != 1:
                    parser.error("Conflicting storage providers.")

                try:
                    (custom or options[0]())(child)
                except ImportError as error:
                    parser.error(f"Missing storage provider dependency ({type(error).__name__}).")

        if argv and argv[0] in (providers or {}) and argv[0] in _BUILTINS:
            parser.error("Reserved storage command.")

    return parser


@traced("clew.storage.command")
def storage_main(argv: Sequence[str], providers: dict[str, Provider] | None = None) -> int:
    """Providers register nested parsers and set handler=callable on their selected parser."""
    parser = _storage_parser(argv, providers)

    args = parser.parse_args(argv)

    if not hasattr(args, "handler"):
        parser.error("Choose a provider command.")

    try:
        with span("clew.storage.handler", provider=args.provider):
            return int(args.handler(args))
    except Exception as error:
        if args.provider in _BUILTINS:
            if isinstance(error, (ValueError, OSError, sqlite3.Error, zlib.error)):
                parser.error(str(error))

            raise

        parser.error(f"Storage provider failed ({type(error).__name__}).")
