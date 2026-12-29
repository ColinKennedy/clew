"""Search index over a scenario library: BM25 keyword index + embeddings, as one artifact.

Built once per release with ``clew index <scenario_dir> --output <artifact>`` and loaded at runtime,
never rebuilt there. The artifact is a directory::

    manifest.json     format name + version, clew version, model, tokenizer, scenario fingerprints
    docs.json         the indexed texts: one per scenario, chunk and step
    bm25/             bm25s index files (vocabulary + sparse matrix)
    embeddings.npy    float32 [docs x dim], L2-normalized (absent if built without a model)
    examples.json     example lines and refused requests (absent without an example model)
    examples.npy      float32 [examples x dim], L2-normalized, in the same order

Documents (three levels, see AGENTS.md "Runtime pipeline"):

- ``step``: step id words, action, look, tips, and the *results in* facts as words. *Requires*
  facts are left out: what a step needs says nothing about what it does.
- ``chunk``: chunk name (twice, as a title) + the actions and looks of its steps.
- ``scenario``: scenario name and feature file name (twice) + the actions and looks of its steps.

The meaning factor needs the embedding model at runtime to embed the intent steps. If it
can't load (no network on first use, missing cache), ``SearchIndex.load`` warns and the
meaning factor is disabled; keyword ranking still works. Point ``model_cache_dir`` at a copied
fastembed cache (or ``model_path`` at a model directory) on offline machines.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import warnings
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NotRequired, Protocol, TypedDict, cast

import bm25s  # type: ignore[import-untyped]
import numpy as np
from numpy.typing import NDArray
from py_rust_stemmers import SnowballStemmer  # type: ignore[import-untyped]

if TYPE_CHECKING:
    from fastembed import TextEmbedding

from clew.model import Fact, Scenario, Step
from clew.telemetry import annotate, span, traced
from clew.visibility import Feature, visible_to

__all__ = [
    "DEFAULT_MODEL",
    "EXAMPLE_MODEL",
    "FORMAT_NAME",
    "FORMAT_VERSION",
    "Doc",
    "Embedder",
    "ExampleVectors",
    "IndexFormatError",
    "Level",
    "SearchIndex",
    "build_docs",
    "scenario_fingerprint",
    "tokenize",
]

FORMAT_NAME = "clew-index"
FORMAT_VERSION = 1
DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
EXAMPLE_MODEL = "google/embeddinggemma-300m-q4"
"""The ``RankingConfig.example_model`` its cutoffs were measured with. It is a 197 MB download."""
_TOKENIZER = "words-snowball-english-v1"
_FULL_EXAMPLE_MODEL = "google/embeddinggemma-300m"
_SIMILARITY_PROMPTS = dict.fromkeys(
    (EXAMPLE_MODEL, _FULL_EXAMPLE_MODEL), "task: sentence similarity | query: "
)

Level = Literal["scenario", "chunk", "step"]

_WORD = re.compile(r"[a-z0-9]+")
_SLOT = re.compile(r"^<.*>$")
_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "could",
        "do",
        "for",
        "from",
        "has",
        "have",
        "i",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "please",
        "some",
        "so",
        "that",
        "the",
        "their",
        "them",
        "then",
        "this",
        "to",
        "was",
        "we",
        "were",
        "will",
        "with",
        "would",
        "you",
        "your",
        "user",
        "users",
    ]
)

_stemmer: _Stemmer = SnowballStemmer("english")


class _Stemmer(Protocol):
    def stem_words(self, words: list[str]) -> list[str]: ...


class _BM25(Protocol):
    vocab_dict: Mapping[str, int]

    def index(self, corpus: list[list[str]], *, show_progress: bool) -> None: ...
    def save(self, path: str) -> None: ...
    def get_scores(self, tokens: list[str]) -> NDArray[np.float32]: ...


class IndexFormatError(RuntimeError):
    """The index artifact is missing, malformed, or from an unsupported format version."""


# --------------------------------------------------------------------------- documents


class _DocData(TypedDict):
    id: str
    level: Level
    scenario: str
    chunk: NotRequired[str | None]
    step_ids: list[str]
    text: str


class _ModelData(TypedDict):
    name: str
    dim: int  # noqa: DC06 - key of a JSON schema, read by name from stored data


class _Manifest(TypedDict):
    format: str  # noqa: DC06 - key of a JSON schema, read by name from stored data
    format_version: int  # noqa: DC06 - key of a JSON schema, read by name from stored data
    clew_version: str  # noqa: DC06 - key of a JSON schema, read by name from stored data
    created: str  # noqa: DC06 - key of a JSON schema, read by name from stored data
    tokenizer: str  # noqa: DC06 - key of a JSON schema, read by name from stored data
    model: _ModelData | None
    examples: NotRequired[_ModelData | None]
    doc_count: int  # noqa: DC06 - key of a JSON schema, read by name from stored data
    scenarios: dict[str, str]


@dataclass(frozen=True)
class Doc:
    """One indexed text: a whole scenario, a chunk, or a single step."""

    id: str
    level: Level
    scenario: str
    step_ids: tuple[str, ...]
    text: str
    chunk: str | None = None

    def to_json(self) -> _DocData:
        """Return the document as JSON-compatible data."""
        return {
            "id": self.id,
            "level": self.level,
            "scenario": self.scenario,
            "chunk": self.chunk,
            "step_ids": list(self.step_ids),
            "text": self.text,
        }

    @classmethod
    def from_json(cls, data: _DocData) -> Doc:
        """Rebuild a document from ``to_json`` output."""
        return cls(
            id=data["id"],
            level=data["level"],
            scenario=data["scenario"],
            step_ids=tuple(data["step_ids"]),
            text=data["text"],
            chunk=data.get("chunk"),
        )


# --------------------------------------------------------------------------- embeddings


class Embedder:
    """Lazy wrapper around a fastembed ``TextEmbedding`` model.

    ``available`` is False (with a warning issued once) if fastembed or the model can't load.
    Only files already on this computer are used, so nothing waits for a network that may not
    exist. ``download=True`` allows fetching the model from the internet.
    """

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        *,
        cache_dir: str | Path | None = None,
        model_path: str | Path | None = None,
        download: bool = False,
    ) -> None:
        """Store the model settings. The model loads on first use."""
        self.model_name = model_name
        self.download = download
        self.cache_dir = str(cache_dir) if cache_dir else None
        self.model_path = str(model_path) if model_path else None
        self._model: TextEmbedding | None = None
        self._failed: str | None = None

    @property
    def available(self) -> bool:
        """Whether the model can be used. This tries to load it."""
        return self._ensure() is not None

    @property
    def failure(self) -> str | None:
        """Why the model failed to load, or None."""
        return self._failed

    def _ensure(self) -> TextEmbedding | None:
        if self._model is not None or self._failed is not None:
            return self._model

        try:
            # NOTE: `fastembed` loads ONNX Runtime, which is slow; only embedding with a model needs
            # it.
            from fastembed import TextEmbedding

            if self.model_name == EXAMPLE_MODEL:
                _register_example_model()

            self._model = TextEmbedding(
                self.model_name,
                cache_dir=self.cache_dir,
                specific_model_path=self.model_path,
                local_files_only=not self.download,
            )
        except Exception as exc:  # any failure (import, network, files) disables meaning
            self._failed = f"{type(exc).__name__}: {exc}"
            warnings.warn(
                f"clew: embedding model {self.model_name!r} is not available, so matching "
                f"continues without it ({self._failed}). clew does not download models by itself.",
                RuntimeWarning,
                stacklevel=3,
            )

            return None

        return self._model

    def embed_documents(self, texts: Sequence[str]) -> NDArray[np.float32]:
        """Embed document texts, one vector per text."""
        with span("clew.index.embed_documents", clew_text_count=len(texts)):
            return self._embed_documents(texts)

    def _embed_documents(self, texts: Sequence[str]) -> NDArray[np.float32]:
        model = self._ensure()

        if model is None:
            raise RuntimeError(f"embedding model unavailable: {self._failed}")

        return _normalize(np.asarray(list(model.passage_embed(list(texts))), dtype=np.float32))

    def embed_queries(self, texts: Sequence[str]) -> NDArray[np.float32] | None:
        """Unit vectors for the queries, or None if the model is unavailable."""
        model = self._ensure()

        if model is None:
            return None

        return _normalize(np.asarray(list(model.query_embed(list(texts))), dtype=np.float32))

    def embed_similar(self, texts: Sequence[str]) -> NDArray[np.float32] | None:
        """Unit vectors for comparing short texts with each other, or None without the model."""
        with span(
            "clew.index.embed_similar", clew_text_count=len(texts), clew_model=self.model_name
        ):
            model = self._ensure()

            if model is None:
                return None

            prompt = _SIMILARITY_PROMPTS.get(self.model_name, "")
            vectors = list(model.embed([prompt + text for text in texts]))

            return _normalize(np.asarray(vectors, dtype=np.float32))

    def __getstate__(self) -> dict[str, object]:
        """A copy in another process loads the model again if it needs it."""
        return {**self.__dict__, "_model": None}


class ExampleVectors:
    """Vectors of example lines and recent requests, by text. Missing ones are computed once."""

    _MAX_REQUESTS = 512

    def __init__(
        self, embedder: Embedder, saved: Mapping[str, NDArray[np.float32]] | None = None
    ) -> None:
        """Start from previously ``saved`` vectors, if any."""
        self.embedder = embedder
        self.saved = dict(saved or {})
        self._requests: dict[str, NDArray[np.float32]] = {}

    def lines(self, texts: Sequence[str]) -> NDArray[np.float32] | None:
        """One row per text, or None if the model is unavailable."""
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)

        if not self._add(texts, self.saved):
            return None

        return np.stack([self.saved[text] for text in texts])

    def requests(self, texts: Sequence[str]) -> NDArray[np.float32] | None:
        """Like ``lines``, for text a user typed. Only recent ones are kept."""
        if len(self._requests) > self._MAX_REQUESTS:
            self._requests.clear()

        if not self._add([text for text in texts if text not in self.saved], self._requests):
            return None

        return np.stack([self.saved.get(t, self._requests.get(t)) for t in texts])

    def _add(self, texts: Sequence[str], store: dict[str, NDArray[np.float32]]) -> bool:
        missing = [text for text in dict.fromkeys(texts) if text not in store]

        if missing:
            found = self.embedder.embed_similar(missing)

            if found is None:
                return False

            store.update(zip(missing, found, strict=True))

        return True


# --------------------------------------------------------------------------- the index


class SearchIndex:
    """BM25 + (optional) embeddings over a library's docs. See the module docstring."""

    def __init__(
        self,
        docs: Sequence[Doc],
        bm25: _BM25,
        embeddings: NDArray[np.float32] | None,
        manifest: _Manifest,
        embedder: Embedder | None = None,
    ) -> None:
        """Wrap already built index data."""
        self.docs = tuple(docs)
        self.bm25 = bm25
        self.embeddings = embeddings
        self.manifest = manifest.copy()
        self.embedder = embedder
        self.examples: ExampleVectors | None = None
        self._doc_tokens = [frozenset(tokenize(doc.text)) for doc in self.docs]

    @property
    def model_name(self) -> str | None:
        """The embedding model recorded in the manifest, or None."""
        model = self.manifest.get("model")

        return model["name"] if model else None

    # ------------------------------------------------------------------ build

    @classmethod
    def build(
        cls,
        library: Mapping[str, Scenario],
        *,
        embedder: Embedder | None = None,
        examples: ExampleVectors | None = None,
    ) -> SearchIndex:
        """Index a library. Without an embedder (or if it can't load), no embeddings are stored.

        ``examples`` stores the vectors of its example lines too.
        """
        with span("clew.index.build", clew_scenario_count=len(library)):
            searchable = visible_to(library, Feature.SEARCH)

            if library and not searchable:
                raise ValueError("cannot index a library with no scenarios visible to search")

            index = cls._build(searchable, embedder)
            index.examples = examples

            return index

    @classmethod
    def _build(
        cls, library: Mapping[str, Scenario], embedder: Embedder | None
    ) -> SearchIndex:
        docs = build_docs(library)
        annotate(clew_doc_count=len(docs))

        if not docs:
            raise ValueError("cannot index an empty scenario library")

        bm25: _BM25 = bm25s.BM25()
        bm25.index([tokenize(doc.text) or ["_"] for doc in docs], show_progress=False)
        embeddings = None

        if embedder and embedder.available:
            embeddings = embedder.embed_documents([doc.text for doc in docs])

        # NOTE: `clew/__init__.py` imports this module, so a top-level import would be circular.
        from clew import __version__

        manifest: _Manifest = {
            "format": FORMAT_NAME,
            "format_version": FORMAT_VERSION,
            "clew_version": __version__,
            "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "tokenizer": _TOKENIZER,
            "model": (
                {"name": embedder.model_name, "dim": int(embeddings.shape[1])}
                if embedder is not None and embeddings is not None
                else None
            ),
            "doc_count": len(docs),
            "scenarios": {key: scenario_fingerprint(library[key]) for key in sorted(library)},
        }

        return cls(docs, bm25, embeddings, manifest, embedder)

    @classmethod
    def combine(cls, indexes: Sequence[SearchIndex]) -> SearchIndex:
        """One index over several. Keyword search is rebuilt from the stored texts (cheap).

        Meaning scores are kept only if every index has embeddings from the same model;
        otherwise the result is keyword-only.
        """
        if not indexes:
            raise ValueError("nothing to combine")

        if len(indexes) == 1:
            return indexes[0]

        combined = cls._merge_documents(indexes)
        examples = [i.examples for i in indexes if i.examples is not None]

        if len({e.embedder.model_name for e in examples}) == 1:
            combined.examples = ExampleVectors(
                examples[0].embedder, {t: v for e in examples for t, v in e.saved.items()}
            )

        return combined

    @classmethod
    def _merge_documents(cls, indexes: Sequence[SearchIndex]) -> SearchIndex:
        """Join the documents, keyword search and manifests, plus embeddings if compatible."""
        docs = [doc for index in indexes for doc in index.docs]
        bm25: _BM25 = bm25s.BM25()
        bm25.index([tokenize(doc.text) or ["_"] for doc in docs], show_progress=False)
        models = {index.model_name for index in indexes}
        embeddings = None
        embedder = None
        same_model = None not in models and len(models) == 1

        if same_model and all(i.embeddings is not None for i in indexes):
            embeddings = np.vstack([i.embeddings for i in indexes if i.embeddings is not None])
            embedder = next((i.embedder for i in indexes if i.embedder is not None), None)

        manifest = indexes[0].manifest.copy()
        manifest["doc_count"] = len(docs)
        manifest["scenarios"] = {
            k: v for i in indexes for k, v in i.manifest["scenarios"].items()
        }
        manifest["model"] = indexes[0].manifest["model"] if embeddings is not None else None

        return cls(docs, bm25, embeddings, manifest, embedder)

    @staticmethod
    def is_artifact(path: Path | str) -> bool:
        """True if ``path`` is a directory holding a clew index (has ``manifest.json``)."""
        return (Path(path) / "manifest.json").is_file()

    @traced("clew.index.save")
    def save(self, path: Path | str) -> Path:
        """Write the artifact directory (replacing an existing one)."""
        path = Path(path)
        annotate(clew_path=path.as_posix(), clew_doc_count=len(self.docs))

        if path.exists():
            if not (path / "manifest.json").exists() and any(path.iterdir()):
                raise IndexFormatError(
                    f"{path} exists and is not a clew index; refusing to replace"
                )

            shutil.rmtree(path)

        path.mkdir(parents=True)
        self.bm25.save(str(path / "bm25"))
        (path / "docs.json").write_text(
            json.dumps([doc.to_json() for doc in self.docs], indent=1), encoding="utf-8"
        )

        if self.embeddings is not None:
            np.save(path / "embeddings.npy", self.embeddings)

        self._save_examples(path)

        (path / "manifest.json").write_text(json.dumps(self.manifest, indent=2), encoding="utf-8")

        return path

    def _save_examples(self, path: Path) -> None:
        """Write any computed example vectors and record their model in the manifest."""
        if self.examples is None or not (saved := self.examples.saved):
            return

        vectors = np.stack(list(saved.values()))
        np.save(path / "examples.npy", vectors)
        (path / "examples.json").write_text(
            json.dumps(list(saved), ensure_ascii=False, indent=1), encoding="utf-8"
        )
        self.manifest["examples"] = {
            "name": self.examples.embedder.model_name, "dim": int(vectors.shape[1]),
        }

    # ------------------------------------------------------------------ load

    @classmethod
    @traced("clew.index.load")
    def load(
        cls,
        path: Path | str,
        *,
        use_meaning: bool = True,
        model_cache_dir: str | Path | None = None,
        model_path: str | Path | None = None,
    ) -> SearchIndex:
        """Load an artifact. The embedding model loads lazily on the first query.

        ``use_meaning=False`` skips the model (and the stored embeddings) entirely.
        """
        path = Path(path)
        annotate(clew_path=path.as_posix(), clew_use_meaning=use_meaning)

        manifest = _read_manifest(path)

        docs = [
            Doc.from_json(d) for d in json.loads((path / "docs.json").read_text(encoding="utf-8"))
        ]
        bm25: _BM25 = bm25s.BM25.load(str(path / "bm25"))
        embeddings = None
        embedder = None
        model = manifest.get("model")

        if use_meaning and model and (path / "embeddings.npy").exists():
            embeddings = np.load(path / "embeddings.npy")
            embedder = Embedder(model["name"], cache_dir=model_cache_dir, model_path=model_path)

        index = cls(docs, bm25, embeddings, manifest, embedder)

        if examples := manifest.get("examples"):
            texts = json.loads((path / "examples.json").read_text(encoding="utf-8"))
            index.examples = ExampleVectors(
                Embedder(examples["name"], cache_dir=model_cache_dir),
                dict(zip(texts, np.load(path / "examples.npy"), strict=True)),
            )

        return index

    def verify(self, library: Mapping[str, Scenario]) -> list[str]:
        """Problems between this index and the runtime library (empty list = in sync)."""
        searchable = visible_to(library, Feature.SEARCH)

        return _sync_problems(self.manifest.get("scenarios", {}), library, searchable)

    # ------------------------------------------------------------------ queries

    def keyword_scores(self, query: str) -> NDArray[np.float32]:
        """Raw BM25 score of every doc for one query (0 where nothing matches)."""
        tokens = [t for t in tokenize(query) if t in self.bm25.vocab_dict]

        if not tokens:
            return np.zeros(len(self.docs), dtype=np.float32)

        return np.asarray(self.bm25.get_scores(tokens), dtype=np.float32)

    def keyword_coverage(self, query: str, scores: NDArray[np.float32]) -> NDArray[np.float32]:
        """Share of the query's words found in each doc (0 where ``scores`` is 0).

        Words containing digits (``sh0040``, ``v003``) are data values, not intent: they count
        when present but are left out of the denominator.
        """
        tokens = set(tokenize(query))
        words = [t for t in tokens if not any(c.isdigit() for c in t)]
        out = np.zeros(len(self.docs), dtype=np.float32)

        if not tokens:
            return out

        denominator = max(len(words), 1)

        for d in np.flatnonzero(scores > 0):
            out[d] = min(1.0, len(tokens & self._doc_tokens[d]) / denominator)

        return out

    def embed_queries(self, queries: Sequence[str]) -> NDArray[np.float32] | None:
        """Query unit vectors, or None when the meaning factor is unavailable."""
        if self.embeddings is not None and self.embedder is not None:
            return self.embedder.embed_queries(queries)

        return None

    def meaning_scores(self, query_vectors: NDArray[np.float32]) -> NDArray[np.float32]:
        """Cosine similarity, ``[queries x docs]``."""
        if self.embeddings is None:
            raise RuntimeError("The index was built without embeddings.")

        return np.asarray(query_vectors @ self.embeddings.T, dtype=np.float32)


# wanna-split: ignore[WS201, WS202]  # reading and checking the manifest belong together
def _read_manifest(path: Path) -> _Manifest:
    """Read an artifact's manifest and refuse one this version can't load."""
    try:
        manifest = cast(
            _Manifest, json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise IndexFormatError(f"{path}: not a clew index ({exc})") from exc

    if manifest.get("format") != FORMAT_NAME:
        raise IndexFormatError(f"{path}: not a clew index (format {manifest.get('format')!r})")

    if manifest.get("format_version") != FORMAT_VERSION:
        raise IndexFormatError(
            f"{path}: index format version {manifest.get('format_version')} is not "
            f"supported (expected {FORMAT_VERSION}); rebuild it with 'clew index'"
        )

    if manifest.get("tokenizer") != _TOKENIZER:
        raise IndexFormatError(f"{path}: index tokenizer {manifest.get('tokenizer')!r} differs")

    return manifest


def _sync_problems(
    indexed: Mapping[str, str],
    library: Mapping[str, Scenario],
    searchable: Mapping[str, Scenario],
) -> list[str]:
    """Compare indexed scenario fingerprints with the library, one problem per mismatch."""
    problems = []

    for key in sorted(set(indexed) | set(searchable)):
        if key in library and key not in searchable:
            problems.append(f"scenario {key!r} is indexed but hidden from search")
        elif key not in library:
            problems.append(f"scenario {key!r} is indexed but not in the library")
        elif key not in indexed:
            problems.append(f"scenario {key!r} is not indexed")
        elif indexed[key] != scenario_fingerprint(library[key]):
            problems.append(f"scenario {key!r} changed since the index was built")

    return problems


def tokenize(text: str) -> list[str]:
    """Lowercase words, English stopwords removed, Snowball-stemmed. Used for docs and queries."""
    words = [w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS and len(w) > 1]

    return list(_stemmer.stem_words(words)) if words else []


def _words(name: str) -> str:
    return re.sub(r"[-_.]+", " ", name)


def _fact_words(fact: Fact) -> str:
    """``status(task=<task>, status=WIP)`` -> ``"status task status WIP"`` (slots dropped)."""
    parts = [_words(fact.name)]

    for key, value in fact.args:
        parts.append(_words(key))

        if value != "*" and not _SLOT.match(value):
            parts.append(value)

    return " ".join(parts)


def _step_text(step: Step) -> str:
    parts = [_words(step.id), step.action, step.look, step.action_tip, step.explanation_tip]
    parts += [_fact_words(f) for f in sorted(step.results_in)]

    return ". ".join(p for p in parts if p)


def _summary(steps: Iterable[Step]) -> str:
    return ". ".join(p for s in steps for p in (s.action, s.look) if p)


def build_docs(library: Mapping[str, Scenario]) -> list[Doc]:
    """The documents for a library, in a stable order (scenario, then its chunks, then steps)."""
    docs: list[Doc] = []

    for key in sorted(library):
        scenario = library[key]
        title = scenario.name + ". " + (_words(key.rsplit("/", 1)[-1]))
        docs.append(
            Doc(
                f"scenario:{key}",
                "scenario",
                key,
                tuple(s.id for s in scenario.steps),
                f"{title}. {title}. {_summary(scenario.steps)}",
            )
        )

        for chunk in scenario.chunks:
            title = _words(chunk.name)
            steps = [scenario.step(step_id) for step_id in chunk.step_ids]
            docs.append(
                Doc(
                    f"chunk:{key}#{chunk.name}",
                    "chunk",
                    key,
                    chunk.step_ids,
                    f"{title}. {title}. {_summary(steps)}",
                    chunk=chunk.name,
                )
            )

        for step in scenario.steps:
            docs.append(Doc(f"step:{key}/{step.id}", "step", key, (step.id,), _step_text(step)))

    return docs


def scenario_fingerprint(scenario: Scenario) -> str:
    """A stable hash of a loaded scenario's content (order-independent for sets)."""

    def fact_list(facts: Iterable[Fact]) -> list[str]:
        return sorted(str(f) for f in facts)

    data = {
        "name": scenario.name,
        "start": sorted(scenario.start),
        "chunks": [[c.name, list(c.step_ids)] for c in scenario.chunks],
        "steps": [
            {
                "id": s.id,
                "requires": fact_list(s.requires),
                "results_in": fact_list(s.results_in),
                "text": [s.action, s.look, s.action_tip, s.explanation_tip],
                "targets": [
                    str(s.action_target) if s.action_target else None,
                    str(s.explanation_target) if s.explanation_target else None,
                ],
                "changes": [[c.kind.value, c.widget, c.next_to] for c in s.changes],
            }
            for s in scenario.steps
        ],
    }
    blob = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")

    return hashlib.sha256(blob).hexdigest()


def _register_example_model() -> None:
    # NOTE: `fastembed` loads ONNX Runtime, which is slow; only embedding with a model needs it.
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    if any(model["model"] == EXAMPLE_MODEL for model in TextEmbedding.list_supported_models()):
        return

    TextEmbedding.add_custom_model(
        model=EXAMPLE_MODEL, pooling=PoolingType.DISABLED, normalization=True,
        sources=ModelSource(hf="onnx-community/embeddinggemma-300m-ONNX"), dim=768,
        model_file="onnx/model_q4.onnx", additional_files=["onnx/model_q4.onnx_data"],
        output_name="sentence_embedding", license="gemma", size_in_gb=0.2,
    )


def _normalize(matrix: NDArray[np.float32]) -> NDArray[np.float32]:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0

    return np.asarray(matrix / norms, dtype=np.float32)
