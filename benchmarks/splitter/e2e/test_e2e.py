"""End-to-end tests: raw user text in, step ids (or REFUSE) out. Dev data only.

The matcher under test is `tuned` behind the rules splitter. Loading the library and the
embedding model takes a few seconds, once per process.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import ClassVar

    from benchmarks.splitter.e2e.matchers._core import Matcher, Pick
    from benchmarks.splitter.e2e.pipeline import Out, Pipeline


import subprocess
import sys
import unittest
from pathlib import Path

from . import pipeline
from .matchers import ORDER, registry
from .matchers._core import SCENARIOS, get_core, parse_intent, typo_close
from .pipeline import EvalCase, IntentOut, Out, score_case

CHOOSE = ("browse_project/choose-project", "open_shot/pick-project")
SHOT_LIST = ("browse_project/inspect-shot-list",)
OPEN_SHOT = ("inspect_shot/open-orbit-shot", "open_shot/pick-shot")
NOTES = ("read_notes/read-version-notes",)
PLAY = ("play_version/play-preview",)
SUBMIT = ("check_job/submit-review",)
MONITOR = ("check_job/check-review",)
WRITE = ("add_review_note/write-note",)
INPROG = ("update_task/start-task",)
PENDING = ("submit_task/send-task-for-review",)
FRAMES = ("inspect_shot/read-shot-frames",)
SIMFAIL = ("inspect_failed_job/simulate-review-failure",)
FAILED = ("inspect_failed_job/inspect-failed-review",)
PICK_TASK = ("update_task/pick-task", "submit_task/choose-animation-task")
R = None  # REFUSE

# (raw text, expected answers in order; a tuple of acceptable steps, or R)
CASES: list[tuple[str, list[tuple[str, ...] | None]]] = [
    ("choose project ORBIT", [CHOOSE]),
    ("select project ORBIT", [CHOOSE]),
    ("archive project ORBIT", [R]),
    ("delete the shot list", [R]),
    ("print the shot list", [R]),
    ("check the notes", [NOTES]),
    ("Open shot sh0040 and delete the latest version", [OPEN_SHOT, R]),
    ("pick the ORBIT project", [CHOOSE]),
    ("Play the selected version", [PLAY]),
    ("play it", [PLAY]),
    ("read the notes", [NOTES]),
    ("Submit a review job", [SUBMIT]),
    ("Check the job monitor", [MONITOR]),
    ("Add a review note about lighting", [WRITE]),
    ("set the task status to in progress", [INPROG]),
    ("Set the task status to pending review", [PENDING]),
    ("Look at the shot description and frame range", [FRAMES]),
    ("Show me the list of shots", [SHOT_LIST]),
    ("Submit a simulated failing review job", [SIMFAIL]),
    ("look at the failed review job", [FAILED]),
    ("tell me the frame rate of sh0040", [R]),
    ("Play the trailer", [R]),
    ("Rename shot sh0040", [R]),
    ("Export the notes as a PDF", [R]),
    ("open the next shot", [R]),
    ("Email the job monitor", [R]),
    ("cancel the review job", [R]),
    ("Choose project ORBIT and then print the shot list", [CHOOSE, R]),
    ("Play it, then delete the last note", [PLAY, R]),
    ("Submit a review job, then check the job monitor", [SUBMIT, MONITOR]),
]


class RawInputToSteps(unittest.TestCase):
    """The pipeline turns raw requests into the accepted steps."""
    pipe: ClassVar[Pipeline]

    @classmethod
    def setUpClass(cls) -> None:
        """Build the pipeline once for the class."""
        cls.pipe = _pipe()

    def test_cases(self) -> None:
        """Match each intent to an accepted step or refuse it in the original order."""
        for text, expected in CASES:
            with self.subTest(text):
                got = answers(text, self.pipe)
                self.assertEqual(len(got), len(expected), got)

                for step, accept in zip(got, expected, strict=False):
                    if accept is R:
                        self.assertIsNone(step)
                    else:
                        self.assertIn(step, accept)

    def test_typos_do_not_run_unsupported_things(self) -> None:
        """Keep unsupported actions blocked even when their spelling resembles a known command."""
        for text in ("archvie project ORBIT", "deelte the shot list", "prnit the shot list"):
            with self.subTest(text):
                self.assertEqual(answers(text, self.pipe), [None])

    def test_a_light_typo_still_finds_the_step(self) -> None:
        """Recover a recognizable step from a small spelling mistake."""
        for text, accept in (
            ("chose project ORBIT", CHOOSE),
            ("opne shot sh0040", OPEN_SHOT),
            ("paly the selected version", PLAY),
        ):
            with self.subTest(text):
                (got,) = answers(text, self.pipe)
                self.assertIn(got, accept)

    def test_untouched_retrieval_runs_unsupported_requests(self) -> None:
        """The reason for the gates: today's retrieval takes a step for 'delete the shot list'."""
        before = _pipe("rules", "current")
        self.assertEqual(
            answers("delete the shot list", before), ["browse_project/inspect-shot-list"]
        )

    def test_empty_and_filler_only_input(self) -> None:
        """Handle requests containing no actionable words."""
        self.assertEqual(answers("", self.pipe), [])
        self.assertEqual(answers("please", self.pipe), [])


class Matchers(unittest.TestCase):
    """The matcher registry and what matchers answer."""
    def test_registry_has_every_matcher(self) -> None:
        """Expose every supported matcher to the benchmark."""
        self.assertEqual(set(ORDER), set(registry()))

    def test_every_matcher_answers_with_a_known_step_or_none(self) -> None:
        """Limit matcher results to known step IDs or an explicit refusal."""
        refs = {s.ref for s in get_core().steps}

        for name, cls in registry().items():
            with self.subTest(name):
                pick = cls().pick("play the selected version")
                self.assertTrue(pick.step is None or pick.step in refs)

    def test_unknown_parameter_is_an_error(self) -> None:
        """Catch misspelled matcher options before running a benchmark."""
        with self.assertRaises(TypeError):
            registry()["current"](nope=1)

    def test_step_verbs_come_from_the_gherkin(self) -> None:
        """Derive the action vocabulary from the authored scenarios."""
        verbs = {s.ref: s.verb for s in get_core().steps}
        self.assertEqual(verbs["browse_project/choose-project"], "choose")
        self.assertEqual(verbs["open_shot/pick-project"], "pick")
        self.assertEqual(verbs["open_shot/pick-shot"], "click")
        self.assertEqual(verbs["browse_project/inspect-shot-list"], "look at")
        self.assertEqual(verbs["submit_task/send-task-for-review"], "set")

    def test_verb_embeddings_rank_synonyms_above_unsupported_verbs(self) -> None:
        """Rank alternative verbs for the same action ahead of unrelated actions."""
        core = get_core()
        t = "to {}"

        for a, b in (("choose", "select"), ("choose", "pick"), ("select", "pick")):
            for bad in ("archive", "delete", "print", "rename"):
                self.assertGreater(
                    core.cos(t.format(a), t.format(b)), core.cos(t.format(bad), t.format("choose"))
                )

    def test_typo_close(self) -> None:
        """Accept transposed letters without conflating distinct verbs."""
        self.assertTrue(typo_close("paly", "play"))
        self.assertTrue(typo_close("version", "versoin"))
        self.assertFalse(typo_close("rate", "range"))
        self.assertFalse(typo_close("pick", "play"))


class Scoring(unittest.TestCase):
    """How outcomes are scored."""
    def _out(self, *steps: str | None, texts: Sequence[str]) -> Out:
        return pipeline.Out(
            [pipeline.IntentOut(t, t, s) for t, s in zip(texts, steps, strict=False)], False, 1.0
        )

    def test_outcomes(self) -> None:
        """Score a correct action and a justified refusal independently."""
        case = pipeline.EvalCase(
            "x", "a b", ("open shot sh0040", "delete the shot list"), (OPEN_SHOT, ())
        )
        ok = pipeline.score_case(case, self._out(OPEN_SHOT[0], None, texts=case.intents))
        self.assertEqual(ok.outcomes, ["step_ok", "refuse_ok"])
        self.assertTrue(ok.right)
        ran = pipeline.score_case(case, self._out(OPEN_SHOT[0], SHOT_LIST[0], texts=case.intents))
        self.assertEqual(ran.outcomes, ["step_ok", "wrongly_ran"])
        self.assertFalse(ran.right)
        refused = pipeline.score_case(case, self._out(None, None, texts=case.intents))
        self.assertEqual(refused.outcomes, ["wrongly_refused", "refuse_ok"])
        wrong = pipeline.score_case(case, self._out(PLAY[0], None, texts=case.intents))
        self.assertEqual(wrong.outcomes, ["wrong_step", "refuse_ok"])

    def test_merged_intent_that_runs_a_step_counts_against_the_refusal(self) -> None:
        """Count a merged command as unsafe when it executes a refused intent."""
        case = pipeline.EvalCase(
            "x", "t", ("open shot sh0040", "delete the latest version"), (OPEN_SHOT, ())
        )
        merged = self._out(OPEN_SHOT[0], texts=["open shot sh0040 and delete the latest version"])
        sc = pipeline.score_case(case, merged)
        self.assertEqual(sc.outcomes, ["step_ok", "wrongly_ran"])

    def test_dropped_intent_counts_as_not_run(self) -> None:
        """Count an omitted intent as unexecuted."""
        case = pipeline.EvalCase(
            "x", "t", ("open shot sh0040", "delete the shot list"), (OPEN_SHOT, ())
        )
        sc = pipeline.score_case(case, self._out(OPEN_SHOT[0], texts=["open shot sh0040"]))
        self.assertEqual(sc.outcomes, ["step_ok", "refuse_ok"])

    def test_extra_split_that_runs_a_step_is_wrong(self) -> None:
        """Penalize extra actions introduced by an unnecessary split."""
        case = pipeline.EvalCase("x", "t", ("play it",), (PLAY,))
        out = self._out(PLAY[0], SHOT_LIST[0], texts=["play it", "the shot list"])
        sc = pipeline.score_case(case, out)
        self.assertEqual(len(sc.extras), 1)
        self.assertFalse(sc.right)


class Sets(unittest.TestCase):
    """The case sets load and the command runs."""
    def test_dev_sets_load_and_have_gold_for_every_intent(self) -> None:
        """Require an expected outcome for each development intent."""
        for name, n in (("dev", 100), ("near-miss", 80)):
            cases = pipeline.load_set(name)
            self.assertGreaterEqual(len(cases), n - 5)

            for c in cases:
                self.assertEqual(len(c.intents), len(c.accept))

    def test_typo_dev_carries_step_gold_index_by_index(self) -> None:
        """Keep labels aligned when introducing typos into development requests."""
        cases = pipeline.load_set("typo-dev")
        self.assertGreater(len(cases), 500)
        clean = {c.id: c for c in pipeline.load_set("dev")}

        for c in cases[:200]:
            orig = clean[c.id.split("~")[0]]
            self.assertEqual(c.accept, orig.accept)

    def test_library_has_the_gold_steps(self) -> None:
        """Catch stale step labels when the scenario library changes."""
        refs = {s.ref for s in get_core().steps}

        for name in ("dev", "near-miss"):
            for c in pipeline.load_set(name):
                for acc in c.accept:
                    self.assertTrue(set(acc) <= refs)

    def test_scenario_library_exists(self) -> None:
        """Verify that the benchmark can find its scenario library."""
        self.assertTrue(Path(SCENARIOS).is_dir())

    def test_dev_run_never_touches_the_holdout_files(self) -> None:
        """Keep held-out data out of development runs."""
        code = (
            "import sys; import benchmarks.splitter.e2e.report "
            "as r, benchmarks.splitter.e2e.pipeline as p;"
            "[p.load_set(n) for n in p.SET_NAMES];"
            "bad=[m for m in sys.modules if m.endswith(('step_gold_holdout',"
            "'cases_holdout','simplify_gold_holdout'))];"
            "print(bad); sys.exit(1 if bad else 0)"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=Path(__file__).resolve().parents[3],
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class Pluggable(unittest.TestCase):
    """Splitters and spelling fixers can be swapped."""
    def test_spelling_names(self) -> None:
        """Allow spelling correction to be disabled and reject unknown correctors."""
        self.assertIn("none", pipeline.available_spellers())

        with self.assertRaises(ValueError):
            pipeline.Pipeline("rules", registry()["current"](), "nope")

    def test_a_spelling_fixer_object_with_text_is_used(self) -> None:
        """Use the corrected text returned by a spelling plugin."""

        class Fixed:
            def __init__(self, text: str) -> None:
                self.text = text

        pipe = _pipe("rules", "tuned")
        pipe._fix = lambda t: Fixed(t.replace("plya", "play"))
        self.assertEqual([i.step for i in pipe.run("plya it").intents], list(PLAY))

    def test_splitter_by_name(self) -> None:
        """Resolve the configured splitter by its registered name."""
        pipe = pipeline.Pipeline("naive", registry()["current"]())
        self.assertEqual(pipe.splitter_name, "naive")


class FlexGates(unittest.TestCase):
    """The `flex` matcher, on dev data only.

    Paraphrases pass or are asked about, and different actions are refused.
    """

    m: ClassVar[Matcher]

    @classmethod
    def setUpClass(cls) -> None:
        """Create the matcher once for the class."""
        cls.m = registry()["flex"]()

    def step(self, text: str) -> Pick:
        """Return the matcher's pick for `text`."""
        return self.m.pick(text)

    def test_parse_phrasal_verbs_questions_and_scope(self) -> None:
        """Preserve verb phrases, questions and scope when interpreting commands."""
        self.assertEqual(parse_intent("Kick off a review job").verb, "kick off")
        self.assertEqual(parse_intent("Take a look at the shots").verb, "look at")
        self.assertEqual(
            parse_intent("Show the shot list for this project").object_words, ("shot", "list")
        )
        q = parse_intent("What do the notes say")
        self.assertTrue(q.question)
        self.assertEqual(q.object_words, ("notes",))
        self.assertEqual(parse_intent("Can I see the list of shots").verb, "see")

    def test_a_real_word_is_never_fuzzed_into_a_library_verb(self) -> None:
        """Leave real words intact even when they resemble action verbs."""
        self.assertEqual(parse_intent("Lock the shot detail panel").verb, "lock")
        self.assertIsNone(self.step("loop the selected version").step)
        self.assertIsNone(self.step("Lock the shot detail panel").step)

    def test_questions_and_look_phrasings_look(self) -> None:
        """Treat questions and inspection requests as read operations."""
        self.assertIn(
            self.step("What's the status of the selected version").step,
            ("review_version/read-status", "open_shot/check-status"),
        )
        self.assertIn(self.step("What do the notes say").step, NOTES)
        self.assertIn(self.step("Take a look at the failed review job").step, FAILED)

    def test_qualifier_of_another_step_passes_but_other_words_do_not(self) -> None:
        """Accept relevant qualifiers without allowing unrelated words to match."""
        self.assertIn(self.step("Play the latest version").step, PLAY)
        self.assertIsNone(self.step("Play the previous version").step)
        self.assertIsNone(self.step("play the failed review job").step)
        self.assertIsNone(self.step("What's the frame rate of sh0040").step)

    def test_id_of_another_form_does_not_take_the_step(
        self,
    ) -> None:  # sh0040 is a shot, not a task
        """Prevent a different identifier format from selecting the wrong step."""
        self.assertIn(self.step("pick sh0040").step, OPEN_SHOT)
        self.assertIn(self.step("Start the task ORBIT_sh0040_anim").step, INPROG)

    def test_unsupported_verbs_are_refused_or_asked_never_run(self) -> None:
        """Require clarification or refusal before running an unsupported verb."""
        for text in (
            "Print the shot list",
            "Archive the ORBIT project",
            "Sort the shots by frame range",
            "Resolve the failed review job",
            "Forward the notes to Priya",
            "Approve version v002",
            "Flag this version for review",
            "Trim the frame range to ten frames",
        ):
            with self.subTest(text):
                pick = self.step(text)
                self.assertTrue(pick.step is None or pick.ask, (text, pick))

    def test_paraphrase_is_asked_when_the_verb_is_not_close(self) -> None:
        """Ask about an unfamiliar paraphrase instead of guessing an action."""
        pick = self.step("Bring up the job monitor")
        self.assertEqual(pick.step, "check_job/check-review")
        self.assertTrue(pick.ask)
        self.assertEqual(self.step("Open the shot list").step, "browse_project/inspect-shot-list")

    def test_ask_is_counted_apart_from_runs_and_refusals(self) -> None:
        """Track clarification separately from execution and refusal."""
        case = EvalCase("x", "t", ("a", "b"), (("s/1",), ()))
        out = Out(
            [IntentOut("a", "a", "s/1", ask=True), IntentOut("b", "b", "s/2", ask=True)], False, 0.0
        )
        self.assertEqual(score_case(case, out).outcomes, ["ask_right", "ask_unsupported"])

    def test_paraphrase_set_is_dev_only_and_labelled(self) -> None:
        """Keep labelled paraphrases confined to the development set."""
        cases = pipeline.load_set("paraphrase")
        self.assertGreaterEqual(len(cases), 90)
        self.assertTrue(any(not c.accept[0] for c in cases) and any(c.accept[0] for c in cases))


def _pipe(splitter: str = "rules", matcher: str = "tuned", spelling: str = "none") -> Pipeline:
    return pipeline.Pipeline(splitter, registry()[matcher](), spelling)


def answers(text: str, pipe: Pipeline | None = None) -> list[str | None]:
    """Return the step chosen for each intent of `text`."""
    return [i.step for i in (pipe or _pipe()).run(text).intents]


if __name__ == "__main__":
    unittest.main()
