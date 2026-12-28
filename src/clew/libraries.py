"""Load several scenario sources at once: developer scenarios, a user's own, prebuilt indexes.

``load_libraries`` takes plain paths and works out what each one is:

- a **scenario folder** (holds ``*.feature`` files): its scenarios are loaded;
- a **search index** (a folder with ``manifest.json``): used instead of building one, so search is
  faster and better. It must match a scenario folder given in the same call.

A folder with no index is indexed in memory when loaded (nothing is written), so users can add
scenarios with no build or deploy step. A prebuilt index is still recommended for the developer's
scenarios: it gives better results and loads faster.

The first path is the primary source. If a later folder has a scenario key the primary already
uses, the later one is kept under ``<folder name>/<key>`` and both stay playable.
``Libraries.sources`` says which folder each key came from, so a host can badge them.

Pass the user's own folder as ``user_folder``. Its scenarios are listed in
``Libraries.user_scenarios`` and get a fixed priority over shipped ones (see ``clew.priority``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from clew.index import Embedder, IndexFormatError, SearchIndex, scenario_fingerprint
from clew.loader import find_scenarios, load_library
from clew.model import Scenario
from clew.visibility import Feature, visible_to
from clew.vocabulary import Vocabulary

__all__ = ["Libraries", "load_libraries"]


@dataclass(frozen=True)
class Libraries:
    """Everything the planner and the Scenarios box need, from any number of sources."""

    scenarios: Mapping[str, Scenario]
    sources: Mapping[str, str]
    """Scenario key -> the folder it was loaded from (as given, resolved)."""
    index: SearchIndex | None
    notes: tuple[str, ...] = field(default=(), compare=False)
    """Things worth telling the user: an index that didn't match, a renamed key, ..."""
    user_scenarios: frozenset[str] = frozenset()
    """Keys of the scenarios that came from ``user_folder``."""


def _rename(key: str, folder: Path, taken: set[str]) -> str:
    candidate, n = f"{folder.name}/{key}", 2

    while candidate in taken:
        candidate, n = f"{folder.name}{n}/{key}", n + 1

    return candidate


def load_libraries(
    *paths: Path | str,
    user_folder: Path | str | None = None,
    vocabulary: Vocabulary | None = None,
    use_meaning: bool = True,
    embedder: Embedder | None = None,
    model_cache_dir: Path | str | None = None,
    model_path: Path | str | None = None,
) -> Libraries:
    """Load every scenario folder and index in ``paths``. Raises ``ScenarioError`` on bad files.

    Raises ``ValueError`` for a path that is neither, or an index with no matching folder.
    ``user_folder`` holds the user's own scenarios. It may be missing or empty.
    """
    folders: list[Path] = []
    artifacts: list[Path] = []

    for raw in paths:
        path = Path(raw)

        if SearchIndex.is_artifact(path):
            artifacts.append(path)
        elif path.is_dir() and find_scenarios(path)[0]:
            folders.append(path)
        else:
            raise ValueError(f"{path} is neither a scenario folder nor a search index")

    own_folder = Path(user_folder) if user_folder is not None else None

    if own_folder is not None:
        if any(own_folder.resolve() == folder.resolve() for folder in folders):
            raise ValueError(f"{own_folder} is the user's folder, so pass it only as user_folder")

        if own_folder.is_dir() and find_scenarios(own_folder)[0]:
            folders.append(own_folder)  # last, so shipped scenarios keep their names

    notes: list[str] = []
    scenarios: dict[str, Scenario] = {}
    sources: dict[str, str] = {}
    local: list[tuple[Path, dict[str, Scenario]]] = []  # as keyed inside each folder

    for folder in folders:
        library = load_library(folder, vocabulary=vocabulary)
        local.append((folder, library))

        for key, scenario in library.items():
            final = key

            if final in scenarios:
                final = _rename(key, folder, set(scenarios))
                notes.append(f"{key!r} from {folder} was kept as {final!r}")

            scenarios[final] = scenario
            sources[final] = str(folder.resolve())

    loaded = [
        SearchIndex.load(
            path, use_meaning=use_meaning, model_cache_dir=model_cache_dir, model_path=model_path
        )
        for path in artifacts
    ]
    indexes: list[SearchIndex] = []
    reusable = embedder

    for folder, library in local:
        searchable = visible_to(library, Feature.SEARCH)
        mine = next((index for index in loaded if not index.verify(searchable)), None)

        if mine is not None:
            loaded.remove(mine)
            reusable = reusable or mine.embedder

            if all(sources.get(key) == str(folder.resolve()) for key in searchable):
                indexes.append(mine)

                continue

            notes.append(f"the index for {folder} was ignored: some scenario keys were renamed")
        else:
            for artifact in loaded[:]:
                indexed = artifact.manifest["scenarios"]

                if searchable.keys() < indexed.keys() <= library.keys() and all(
                    fingerprint == scenario_fingerprint(library[key])
                    for key, fingerprint in indexed.items()
                ):
                    loaded.remove(artifact)
                    reusable = reusable or artifact.embedder
                    notes.append(f"the index for {folder} was ignored: search visibility changed")

        own = {k: scenarios[k] for k in scenarios if sources[k] == str(folder.resolve())}
        own = visible_to(own, Feature.SEARCH)

        if not own:
            notes.append(f"no scenario in {folder} is visible to search")

            continue

        borrowed = reusable or next((i.embedder for i in loaded if i.embedder), None)
        indexes.append(SearchIndex.build(own, embedder=borrowed))

    for orphan in loaded:
        raise IndexFormatError(
            f"a search index was given with no scenario folder that matches it "
            f"({len(orphan.docs)} documents). If the scenarios changed, "
            "rebuild it with 'clew index'"
        )

    index = SearchIndex.combine(indexes) if indexes else None
    user = str(own_folder.resolve()) if own_folder is not None else None
    owned = frozenset(key for key, source in sources.items() if source == user)

    return Libraries(scenarios, sources, index, tuple(notes), owned)
