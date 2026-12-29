"""Unit tests for the spelling fixer: raw input -> raw output, plus flags. No AI, no network."""

from __future__ import annotations

import unittest
from typing import ClassVar

try:
    import wordfreq  # noqa: F401
except ImportError as exc:  # pragma: no cover
    raise unittest.SkipTest("needs wordfreq: uv run --with wordfreq ...") from exc

from .fixer import get_fixer
from .lang_en import ENGLISH


class Corrections(unittest.TestCase):
    """Common typos are corrected."""
    CASES: ClassVar[list[tuple[str, str]]] = [
        ("paly the selected version", "play the selected version"),
        ("opne shot sh0040", "open shot sh0040"),
        ("Opne shot sh0040", "Open shot sh0040"),
        ("OPNE SHOT sh0040", "OPEN SHOT sh0040"),
        ("check the job monitr", "check the job monitor"),
        ("read the notees", "read the notes"),
        ("show me the verison", "show me the version"),
        ("select the lastest version", "select the latest version"),
        ("set the task statsu to pending review", "set the task status to pending review"),
        ("add a review note abuot lighting", "add a review note about lighting"),
        ("submit a reveiw job", "submit a review job"),
        ("look at the shot descrpition", "look at the shot description"),
        ("open the latest versoin and play it", "open the latest version and play it"),
        ("play it adn then open shot sh0040", "play it and then open shot sh0040"),
        ("open teh latest version", "open the latest version"),
        ("playy the version", "play the version"),
        ("stauts of the task", "status of the task"),
        ("sumbit the job", "submit the job"),
        ("plz open shot sh0040", "please open shot sh0040"),
        ("open shot sh0040 b4 sh0050", "open shot sh0040 before sh0050"),
        ("dont open shot sh0040", "don't open shot sh0040"),
        ("compare shot sh0040 w/ sh0050", "compare shot sh0040 with sh0050"),
    ]

    def test_corrections(self) -> None:
        """Correct common spelling mistakes to the intended command text."""
        for raw, want in self.CASES:
            with self.subTest(raw):
                self.assertEqual(fixed(raw), want)

    def test_changes_have_offsets(self) -> None:
        """Locate every correction in the original request."""
        text = "paly the selected version"
        result = get_fixer().fix(text)
        self.assertEqual(result.changes, ((0, 4, "paly", "play"),))
        self.assertEqual(text[0:4], "paly")
        self.assertEqual(result.flags, ())

    def test_case_is_kept(self) -> None:
        """Preserve capitalization when replacing a misspelled word."""
        self.assertEqual(fixed("Paly it"), "Play it")
        self.assertEqual(fixed("PALY IT"), "PLAY IT")


class LeftAlone(unittest.TestCase):
    """Correct or unknown text stays as it is."""
    CASES: ClassVar[list[str]] = [
        "delete the shot list",
        "archive project ORBIT",
        "orbit",
        "xyzzy the version",
        "print the shot list",
        "open shot sh0040",
        "open shot ORBIT_sh0040",
        "select task ORBIT_sh0040_anim",
        "show the PDF",
        "play it",
        "OPEN SHOT sh0040",
        "open oPen",
        "I'd like you to go ahead and open the latest version",
        "don't open shot sh0040, open sh0050 instead",
        'open shot "sh0050"',
        "open v002",
        "a contact sheet",
        "play it in the preview",
        "hello",
        "ok",
        "",
    ]

    def test_unchanged(self) -> None:
        """Leave clean text alone."""
        for raw in self.CASES:
            with self.subTest(raw):
                self.assertEqual(fixed(raw), raw)
                self.assertEqual(get_fixer().fix(raw).changes, ())

    def test_known_name_in_any_case(self) -> None:
        """Recognize known names regardless of capitalization."""
        for raw in ("open project orbit", "open project Orbit", "show halcyon"):
            with self.subTest(raw):
                self.assertEqual(fixed(raw), raw)


class Identifiers(unittest.TestCase):
    """Identifiers are flagged, not rewritten."""
    def test_suspect_id_is_flagged_not_changed(self) -> None:
        """Flag suspicious identifiers without silently editing them."""
        self.assertEqual(fixed("sh040"), "sh040")
        self.assertEqual(flags("sh040"), [("sh040", "suspect_id", ("sh0040",))])

    def test_suspect_id_with_other_typos(self) -> None:
        """Protect identifiers while correcting surrounding typos."""
        self.assertEqual(fixed("opne shot sh040"), "open shot sh040")
        self.assertEqual(flags("opne shot sh040"), [("sh040", "suspect_id", ("sh0040",))])

    def test_swapped_capitals(self) -> None:
        """Handle transposed capital letters without losing case."""
        self.assertEqual(fixed("archive project ORBTI"), "archive project ORBTI")
        self.assertEqual(flags("archive project ORBTI"), [("ORBTI", "suspect_id", ("ORBIT",))])

    def test_composite_id(self) -> None:
        """Keep compound identifiers intact during spelling correction."""
        self.assertEqual(fixed("select task ORBIT_sh040_anim"), "select task ORBIT_sh040_anim")
        self.assertEqual(flags("select task ORBIT_sh040_anim")[0][1], "suspect_id")

    def test_version_id(self) -> None:
        """Protect version identifiers from automatic spelling changes."""
        self.assertEqual(flags("play v02"), [("v02", "suspect_id", ("v002",))])

    def test_far_id_is_left_alone_and_unflagged(self) -> None:
        """Leave distant identifier candidates alone without raising a false alarm."""
        self.assertEqual(fixed("open sh9999"), "open sh9999")
        self.assertEqual(flags("open sh9999"), [])

    def test_known_id_not_flagged(self) -> None:
        """Avoid flagging identifiers already known to the host."""
        self.assertEqual(flags("open sh0040"), [])

    def test_typo_next_to_a_good_id(self) -> None:
        """Correct an adjacent typo without modifying a valid identifier."""
        self.assertEqual(fixed("opne shot sh0040 adn sh0050"), "open shot sh0040 and sh0050")


class Ambiguous(unittest.TestCase):
    """Ambiguous typos are flagged."""
    def test_coose_is_flagged(self) -> None:
        """Ask whether an ambiguous typo means choose or close."""
        self.assertEqual(fixed("coose project ORBIT"), "coose project ORBIT")
        found = flags("coose project ORBIT")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][:2], ("coose", "ambiguous"))
        self.assertIn("choose", found[0][2])
        self.assertIn("close", found[0][2])

    def test_two_equally_good_fixes_are_flagged(self) -> None:
        """Report equally plausible corrections instead of picking one."""
        for raw, typed, options in (
            ("open shot sh0040 thne play it", "thne", ("the", "then")),
            ("check the job montor", "montor", ("monitor", "motor")),
            ("delte the shot", "delte", ("delete", "delta")),
        ):
            with self.subTest(raw):
                self.assertEqual(fixed(raw), raw)
                (found,) = flags(raw)
                self.assertEqual(found[:2], (typed, "ambiguous"))

                for option in options:
                    self.assertIn(option, found[2])

    def test_flag_offsets(self) -> None:
        """Point spelling warnings at the affected text."""
        result = get_fixer().fix("please coose it")
        ((start, end, original, kind, _),) = result.flags
        self.assertEqual("please coose it"[start:end], original)
        self.assertEqual(kind, "ambiguous")


class Merged(unittest.TestCase):
    """Run-together and split words are repaired."""
    CASES: ClassVar[list[tuple[str, str]]] = [
        ("openshot sh0040", "open shot sh0040"),
        ("play it inthe preview", "play it in the preview"),
        ("set the status ofthe newest take", "set the status of the newest take"),
        ("make acontact sheet", "make a contact sheet"),
        ("show me the shotlist", "show me the shot list"),
    ]

    def test_merged_words(self) -> None:
        """Separate accidentally joined words when both parts are recognized."""
        for raw, want in self.CASES:
            with self.subTest(raw):
                self.assertEqual(fixed(raw), want)

    def test_unknown_halves_are_not_split(self) -> None:
        """Keep a word intact when splitting it would invent unknown tokens."""
        self.assertEqual(fixed("xyzzyplugh"), "xyzzyplugh")

    def test_extra_space_is_joined(self) -> None:
        """Join a word split by an accidental space."""
        self.assertEqual(fixed("open the lat est version"), "open the latest version")


class RealWordsAndTies(unittest.TestCase):
    """Real words and equal-cost candidates are not guessed."""
    def test_a_real_compound_is_never_split(self) -> None:
        """Protect valid compound words from speculative splitting."""
        for raw in ("play the playback", "open playback", "slow down the playback"):
            with self.subTest(raw):
                self.assertEqual(fixed(raw), raw)

    def test_equal_edit_cost_is_flagged_not_guessed(self) -> None:
        """Flag competing corrections with equal edit cost."""
        # "hwo" is one swap from "how" and one neighbor-key slip from "who"; neither is the
        # app's own word
        text = "tell me hwo it went"
        self.assertEqual(fixed(text), text)
        self.assertEqual(flags(text), [("hwo", "ambiguous", ("who", "how"))])

    def test_the_apps_own_word_wins_a_tie(self) -> None:
        """Prefer host vocabulary when two corrections tie."""
        self.assertEqual(fixed("opne shot sh0040"), "open shot sh0040")

    def test_a_clear_slip_is_still_fixed(self) -> None:
        """Apply an unambiguous correction without requiring confirmation."""
        self.assertEqual(fixed("whta is it"), "what is it")


class Punctuation(unittest.TestCase):
    """Doubled punctuation is cleaned up."""
    CASES: ClassVar[list[tuple[str, str]]] = [
        ("open shot sh0040,, play it", "open shot sh0040, play it"),
        ("open shot sh0040.. then play it", "open shot sh0040. then play it"),
        ("play it...", "play it."),
        ("play it?!", "play it?"),
        ("play it!!", "play it!"),
        ("open shot sh0040;; play it", "open shot sh0040; play it"),
    ]

    def test_repeated_marks_collapse(self) -> None:
        """Normalize repeated punctuation without adding commands."""
        for raw, want in self.CASES:
            with self.subTest(raw):
                self.assertEqual(fixed(raw), want)

    def test_single_marks_untouched(self) -> None:
        """Preserve intentional separators and numbered instructions."""
        for raw in (
            "open shot sh0040, play it.",
            "open sh0040 ; play it",
            "1. open it\n2. play it",
        ):
            with self.subTest(raw):
                self.assertEqual(fixed(raw), raw)


class Behaviour(unittest.TestCase):
    """Results are deterministic and consistent with the reported changes."""
    def test_deterministic(self) -> None:
        """Produce identical spelling decisions for identical input."""
        text = "opne shot sh040 adn paly it,, coose it"
        self.assertEqual(get_fixer().fix(text), get_fixer().fix(text))

    def test_changes_rebuild_the_text(self) -> None:
        """Reconstruct the corrected request from the reported edits."""
        text = "opne shot sh0040 adn paly it.."
        result = get_fixer().fix(text)
        out, pos = [], 0

        for start, end, original, replacement in result.changes:
            self.assertEqual(text[start:end], original)
            out += [text[pos:start], replacement]
            pos = end

        out.append(text[pos:])
        self.assertEqual("".join(out), result.text)

    def test_language_pack_holds_no_domain_words(self) -> None:
        """Keep application terminology out of the general language pack."""
        for word in ("shot", "version", "play", "open", "project", "task", "notes"):
            self.assertNotIn(word, ENGLISH.grammar)

    def test_library_and_names_come_from_the_sources(self) -> None:
        """Build the command and name dictionaries from their source data."""
        fixer = get_fixer()
        self.assertIn("sh0040", fixer.ids)
        self.assertIn("orbit", fixer.ids)
        self.assertIn("version", fixer.library)


def fixed(text: str) -> str:
    """Return the fixer's corrected text."""
    return get_fixer().fix(text).text


def flags(text: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """Return the flags the fixer raised."""
    return [(orig, kind, cands) for _, _, orig, kind, cands in get_fixer().fix(text).flags]


if __name__ == "__main__":
    unittest.main()
