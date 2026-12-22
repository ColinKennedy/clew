"""Qt Quick plan controls. Add ``QML_IMPORT_DIR`` to the engine's import paths."""

from pathlib import Path

__all__ = ["QML_IMPORT_DIR"]

QML_IMPORT_DIR = Path(__file__).parent / "qml"
