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


def fixed(text: str) -> str:
    return get_fixer().fix(text).text


def flags(text: str) -> list[tuple[str, str, tuple[str, ...]]]:
    return [(orig, kind, cands) for _, _, orig, kind, cands in get_fixer().fix(text).flags]


class Corrections(unittest.TestCase):
    CASES: ClassVar[list] = [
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

    def test_corrections(self):
        for raw, want in self.CASES:
            with self.subTest(raw):
                self.assertEqual(fixed(raw), want)

    def test_changes_have_offsets(self):
        text = "paly the selected version"
        result = get_fixer().fix(text)
        self.assertEqual(result.changes, ((0, 4, "paly", "play"),))
        self.assertEqual(text[0:4], "paly")
        self.assertEqual(result.flags, ())

    def test_case_is_kept(self):
        self.assertEqual(fixed("Paly it"), "Play it")
        self.assertEqual(fixed("PALY IT"), "PLAY IT")


class LeftAlone(unittest.TestCase):
    CASES: ClassVar[list] = [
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

    def test_unchanged(self):
        for raw in self.CASES:
            with self.subTest(raw):
                self.assertEqual(fixed(raw), raw)
                self.assertEqual(get_fixer().fix(raw).changes, ())

    def test_known_name_in_any_case(self):
        for raw in ("open project orbit", "open project Orbit", "show halcyon"):
            with self.subTest(raw):
                self.assertEqual(fixed(raw), raw)


class Identifiers(unittest.TestCase):
    def test_suspect_id_is_flagged_not_changed(self):
        self.assertEqual(fixed("sh040"), "sh040")
        self.assertEqual(flags("sh040"), [("sh040", "suspect_id", ("sh0040",))])

    def test_suspect_id_with_other_typos(self):
        self.assertEqual(fixed("opne shot sh040"), "open shot sh040")
        self.assertEqual(flags("opne shot sh040"), [("sh040", "suspect_id", ("sh0040",))])

    def test_swapped_capitals(self):
        self.assertEqual(fixed("archive project ORBTI"), "archive project ORBTI")
        self.assertEqual(flags("archive project ORBTI"), [("ORBTI", "suspect_id", ("ORBIT",))])

    def test_composite_id(self):
        self.assertEqual(fixed("select task ORBIT_sh040_anim"), "select task ORBIT_sh040_anim")
        self.assertEqual(flags("select task ORBIT_sh040_anim")[0][1], "suspect_id")

    def test_version_id(self):
        self.assertEqual(flags("play v02"), [("v02", "suspect_id", ("v002",))])

    def test_far_id_is_left_alone_and_unflagged(self):
        self.assertEqual(fixed("open sh9999"), "open sh9999")
        self.assertEqual(flags("open sh9999"), [])

    def test_known_id_not_flagged(self):
        self.assertEqual(flags("open sh0040"), [])

    def test_typo_next_to_a_good_id(self):
        self.assertEqual(fixed("opne shot sh0040 adn sh0050"), "open shot sh0040 and sh0050")


class Ambiguous(unittest.TestCase):
    def test_coose_is_flagged(self):
        self.assertEqual(fixed("coose project ORBIT"), "coose project ORBIT")
        found = flags("coose project ORBIT")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][:2], ("coose", "ambiguous"))
        self.assertIn("choose", found[0][2])
        self.assertIn("close", found[0][2])

    def test_two_equally_good_fixes_are_flagged(self):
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

    def test_flag_offsets(self):
        result = get_fixer().fix("please coose it")
        ((start, end, original, kind, _),) = result.flags
        self.assertEqual("please coose it"[start:end], original)
        self.assertEqual(kind, "ambiguous")


class Merged(unittest.TestCase):
    CASES: ClassVar[list] = [
        ("openshot sh0040", "open shot sh0040"),
        ("play it inthe preview", "play it in the preview"),
        ("set the status ofthe newest take", "set the status of the newest take"),
        ("make acontact sheet", "make a contact sheet"),
        ("show me the shotlist", "show me the shot list"),
    ]

    def test_merged_words(self):
        for raw, want in self.CASES:
            with self.subTest(raw):
                self.assertEqual(fixed(raw), want)

    def test_unknown_halves_are_not_split(self):
        self.assertEqual(fixed("xyzzyplugh"), "xyzzyplugh")

    def test_extra_space_is_joined(self):
        self.assertEqual(fixed("open the lat est version"), "open the latest version")


class RealWordsAndTies(unittest.TestCase):
    def test_a_real_compound_is_never_split(self):
        for raw in ("play the playback", "open playback", "slow down the playback"):
            with self.subTest(raw):
                self.assertEqual(fixed(raw), raw)

    def test_equal_edit_cost_is_flagged_not_guessed(self):
        # "hwo" is one swap from "how" and one neighbor-key slip from "who"; neither is the
        # app's own word
        text = "tell me hwo it went"
        self.assertEqual(fixed(text), text)
        self.assertEqual(flags(text), [("hwo", "ambiguous", ("who", "how"))])

    def test_the_apps_own_word_wins_a_tie(self):
        self.assertEqual(fixed("opne shot sh0040"), "open shot sh0040")

    def test_a_clear_slip_is_still_fixed(self):
        self.assertEqual(fixed("whta is it"), "what is it")


class Punctuation(unittest.TestCase):
    CASES: ClassVar[list] = [
        ("open shot sh0040,, play it", "open shot sh0040, play it"),
        ("open shot sh0040.. then play it", "open shot sh0040. then play it"),
        ("play it...", "play it."),
        ("play it?!", "play it?"),
        ("play it!!", "play it!"),
        ("open shot sh0040;; play it", "open shot sh0040; play it"),
    ]

    def test_repeated_marks_collapse(self):
        for raw, want in self.CASES:
            with self.subTest(raw):
                self.assertEqual(fixed(raw), want)

    def test_single_marks_untouched(self):
        for raw in (
            "open shot sh0040, play it.",
            "open sh0040 ; play it",
            "1. open it\n2. play it",
        ):
            with self.subTest(raw):
                self.assertEqual(fixed(raw), raw)


class Behaviour(unittest.TestCase):
    def test_deterministic(self):
        text = "opne shot sh040 adn paly it,, coose it"
        self.assertEqual(get_fixer().fix(text), get_fixer().fix(text))

    def test_changes_rebuild_the_text(self):
        text = "opne shot sh0040 adn paly it.."
        result = get_fixer().fix(text)
        out, pos = [], 0
        for start, end, original, replacement in result.changes:
            self.assertEqual(text[start:end], original)
            out += [text[pos:start], replacement]
            pos = end
        out.append(text[pos:])
        self.assertEqual("".join(out), result.text)

    def test_language_pack_holds_no_domain_words(self):
        for word in ("shot", "version", "play", "open", "project", "task", "notes"):
            self.assertNotIn(word, ENGLISH.grammar)

    def test_library_and_names_come_from_the_sources(self):
        fixer = get_fixer()
        self.assertIn("sh0040", fixer.ids)
        self.assertIn("orbit", fixer.ids)
        self.assertIn("version", fixer.library)


if __name__ == "__main__":
    unittest.main()
