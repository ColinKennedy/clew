"""Scenario discovery rules shared by ClewKit features and downstream hosts."""

from __future__ import annotations

import enum
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from clew.telemetry import annotate, span

if TYPE_CHECKING:
    from clew.model import Scenario

__all__ = ["Feature", "Visibility", "parse_visibility_tag", "visible_to"]


class Feature(enum.StrEnum):
    """Built-in consumers of scenario libraries."""

    SEARCH = "search"
    FILL = "fill"
    GUIDE = "guide"
    PICKER = "picker"
    TEST = "test"
    AGENT = "agent"


# Stays here because it needs Feature at import.
_BUILT_INS = frozenset(Feature)  # colint: ignore[STY-004]


@dataclass(frozen=True)
class Visibility:
    """An allowlist or denylist. The default includes every feature."""

    features: frozenset[str] = frozenset()
    only: bool = False

    def allows(self, feature: str) -> bool:
        """Whether this rule includes the given feature."""
        listed = "all" in self.features or feature in self.features

        return listed == self.only

    def to_tag(self) -> str | None:
        """Return the canonical Gherkin tag, if a rule was specified."""
        if not self.features:
            return None

        return f"@{'only' if self.only else 'hide'}:{','.join(sorted(self.features))}"


def _known_feature(name: str) -> bool:
    return name in _BUILT_INS or bool(re.fullmatch(r"x-[a-z0-9][a-z0-9-]*", name))


def _check_feature_name(name: str, tag: str, example: bool) -> None:
    """Refuse an empty, unknown or, on Examples, disallowed feature name in ``tag``."""
    if not name:
        raise ValueError(f"{tag!r} needs a non-empty list of feature names")

    if example and name not in (Feature.TEST, Feature.AGENT):
        raise ValueError(f"Examples visibility accepts only test and agent, got {name!r}")

    if name != "all" and not _known_feature(name):
        raise ValueError(f"unknown visibility feature {name!r} in {tag!r}")


def parse_visibility_tag(tag: str, *, example: bool = False) -> Visibility:
    """Parse an ``@only:`` or ``@hide:`` tag into a ``Visibility``."""
    prefix, _, values = tag.partition(":")
    features = frozenset(values.split(","))

    for name in sorted(features):
        _check_feature_name(name, tag, example)

    return Visibility(features, only=prefix == "@only")


def visible_to(library: Mapping[str, Scenario], feature: str) -> dict[str, Scenario]:
    """Select scenarios discoverable by a built-in or extension feature, keeping keys and order."""
    if not _known_feature(feature):
        raise ValueError(f"unknown visibility feature {feature!r}")

    with span("clew.visibility.filter", clew_feature=feature):
        kept = {
            key: scenario
            for key, scenario in library.items()
            if scenario.visibility.allows(feature)
        }
        annotate(clew_kept_count=len(kept), clew_hidden_count=len(library) - len(kept))

        return kept
