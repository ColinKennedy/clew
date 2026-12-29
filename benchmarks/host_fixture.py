"""Optional integration fixture shared by the development suites, outside the wheel."""
from __future__ import annotations

import os
import tomllib
from importlib import import_module
from pathlib import Path
from types import ModuleType

_REPO = Path(__file__).resolve().parents[1]
_CONFIG = _REPO / ".clew-host"
HOST_ROOT = Path(
    os.getenv("CLEW_HOST_ROOT")
    or (_CONFIG.read_text(encoding="utf-8").strip() if _CONFIG.is_file() else _REPO.parent / "host")
).expanduser().resolve()


def package_name() -> str:
    """Return the host app's package name, preferring `CLEW_HOST_PACKAGE`."""
    if name := os.getenv("CLEW_HOST_PACKAGE"):
        return name

    with (HOST_ROOT / "pyproject.toml").open("rb") as stream:
        return str(tomllib.load(stream)["project"]["name"]).replace("-", "_")


def host_module(name: str) -> ModuleType:
    """Import a submodule of the host app's package."""
    return import_module(f"{package_name()}.{name}")
