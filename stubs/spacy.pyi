"""Batch tagging interface used by the optional part-of-speech splitter."""

from collections.abc import Iterable, Iterator, Sequence

class Token:
    tag_: str

class Language:
    def pipe(self, texts: Iterable[str]) -> Iterator[Sequence[Token]]: ...

def load(name: str, *, disable: Iterable[str]) -> Language: ...
