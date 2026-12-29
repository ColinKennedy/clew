"""Test rules_fuzzy against its hand-list ancestor.

rules_fuzzy uses the library vocabulary, wordfreq, a verb lexicon and the grammar pack.
"""

from __future__ import annotations

import unittest
from typing import ClassVar

try:
    import wordfreq  # noqa: F401

    from clew.loader import load_library  # noqa: F401
except ImportError as exc:  # pragma: no cover
    raise unittest.SkipTest("needs wordfreq and clew: uv run --with wordfreq ...") from exc

from .spelling.lexicon import HAVE_LEXICON
from .splitters import rules_fuzzy as new
from .splitters import rules_fuzzy_v1 as old


class Grammar(unittest.TestCase):
    """Slips in grammar words are matched against the language pack, alone and as phrases."""

    CASES: ClassVar[list[tuple[str, list[str]]]] = [
        ("open shot sh0040 snd play it", ["open shot sh0040", "play it"]),
        ("open shot sh0040 thne play it", ["open shot sh0040", "play it"]),
        ("play it fro me real qick", ["play it"]),
        ("open shot sh0040, no wat, sh0050", ["open shot sh0050"]),
        ("open shot sh0040 once thats dne play it", ["open shot sh0040", "play it"]),
        ("Id like to open shot sh0040", ["open shot sh0040"]),
        ("play it, scratch taht", []),
        ("open shot sh0040 afetr that play it", ["open shot sh0040", "play it"]),
    ]

    def test_slips(self) -> None:
        """Recover command boundaries despite common typing slips."""
        for text, want in self.CASES:
            with self.subTest(text):
                self.assertEqual(new.split(text), want)


class Verbs(unittest.TestCase):
    """A new action starts at a library verb or any common English verb.

    Nouns of the library do not start one.
    """

    def test_library_nouns_do_not_split(self) -> None:
        """Avoid treating a known noun as the start of another action."""
        for text in (
            "Look at the shot description and frame range",
            "Open shot sh0010 and sh0100 and sh0200",
            "pick shots and versions",
            "Read the notes and status of the selected version",
        ):
            with self.subTest(text):
                parts = new.split(text)
                self.assertIsNotNone(parts)
                assert parts is not None
                self.assertEqual(len(parts), 1)

    def test_library_verbs_split(self) -> None:
        """Recognize a new clause beginning with an authored verb."""
        self.assertEqual(
            new.split("open shot sh0040 and play it and check the job monitor"),
            ["open shot sh0040", "play it", "check the job monitor"],
        )

    @unittest.skipUnless(HAVE_LEXICON, "needs lemminflect for verbs the library does not use")
    def test_unsupported_verbs_split(self) -> None:
        """Separate unsupported actions so they can be refused independently."""
        self.assertEqual(
            new.split("print the shot list and approve the take then export the notes"),
            ["print the shot list", "approve the take", "export the notes"],
        )

    def test_real_noun_after_next_is_not_a_clause(self) -> None:
        """Keep a noun following next within its original clause."""
        self.assertEqual(
            new.split("open the next shot then play it"), ["open the next shot", "play it"]
        )


class AgainstVersionOne(unittest.TestCase):
    """`rules_fuzzy` against its hand-list ancestor."""
    TEXTS: ClassVar[list[str]] = [
        "open shot sh0040 and then play it, actually don't play it, read the notes instead",
        "could you please open the latest version for me and then read its notes",
        "Choose project ORBIT, then open shot sh0040; after that open the latest version",
        "open shot sh0040, actually sh0050",
        "Open the shot or maybe the version, not sure",
        "Make it better",
    ]

    def test_same_answers_on_clean_text(self) -> None:
        """Preserve the clean-input behavior of the original splitter."""
        for text in self.TEXTS:
            with self.subTest(text):
                self.assertEqual(new.split(text), old.split(text))

    def test_pieces_are_cut_from_the_input(self) -> None:
        """Return spans from the user's text without inventing wording."""
        for text in (
            "umway openway otshay sh0040",
            "Openshot sh0040 and print it",
            "chooseproject ORBIT",
        ):
            with self.subTest(text):
                for piece in new.split(text) or []:
                    self.assertIn(piece, text)
                    self.assertTrue(set(piece.split()) <= set(text.replace(",", " ").split()))


if __name__ == "__main__":
    unittest.main()


class RealWordSlips(unittest.TestCase):
    """Repair a typo that makes another real word only where context shows it."""

    def test_pronoun_slot(self) -> None:  # "I men" -> "I mean"; "Cold you" -> "Could you"
        """Recognize misspelled conversational corrections and polite requests."""
        self.assertEqual(
            new.split("Read the notes, I men, add a review note about lighting"),
            ["add a review note about lighting"],
        )
        self.assertEqual(
            new.split("Cold you please open the latest versin for me and then Read its nootes"),
            ["open the latest versin", "Read its nootes"],
        )

    def test_preposition_slip_is_not_a_new_command(self) -> None:  # "sh0040 form the" -> "from"
        """Avoid splitting a clause at a misspelled preposition."""
        self.assertEqual(
            new.split(
                "Dont print the shot list, bring up the details for sh0040 form the "
                "shot list inswtead"
            ),
            ["bring up the details for sh0040 form the shot list"],
        )
        self.assertEqual(
            new.split(
                "Dont print the shot list , brinng UP the detailsw forr sh0040 form "
                "the shoty list inswtead!!"
            ),
            ["brinng UP the detailsw forr sh0040 form the shoty list"],
        )

    # "next shoot" -> "next shot"
    def test_bare_slip_of_a_library_noun_is_not_a_clause(self) -> None:
        """Keep a misspelled library noun within the current action."""
        self.assertEqual(
            new.split("open thee neext shoot, then check the jov monitro"),
            ["open thee neext shoot", "check the jov monitro"],
        )

    def test_clean_text_is_untouched(self) -> None:
        """Pass correctly spelled requests through without edits."""
        for text, want in (
            ("Read the notes, I mean, add a review note", ["add a review note"]),
            ("Could you open shot sh0040", ["open shot sh0040"]),
            ("The men from the cold shot", ["The men from the cold shot"]),
            ("open the next shot", ["open the next shot"]),
        ):
            with self.subTest(text):
                self.assertEqual(new.split(text), want)

    def test_take_back_survives_a_slip_in_instead(self) -> None:
        """Honor a replacement command even when instead is misspelled."""
        self.assertEqual(
            new.split("Dont print the shot list, bring up the details inswtead"),
            ["bring up the details"],
        )
