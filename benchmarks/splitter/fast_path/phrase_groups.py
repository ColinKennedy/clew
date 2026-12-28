"""Optional wording experiment. Match whole phrases using action-specific combinations.

Use the development vocabulary in step_gold.py, step_gold_paraphrase.py and wording.feature.
Do not read the evaluation cases, case IDs, or expected routes here.
"""

from __future__ import annotations

from itertools import product

from .routes import FRAMES, NOTES, OPEN, SHOT_STEP, TASK, normalize


def expand(entries: dict[str, dict[str, int]], *, edits: bool = False) -> dict[str, dict[str, int]]:
    """Keep existing entries unchanged. Add only combinations with a single meaning."""
    result = entries.copy()
    added: dict[str, set[str]] = {}

    def add(step: str, *groups: tuple[str, ...]) -> None:
        for words in product(*groups):
            phrase = normalize(" ".join(words))

            if phrase not in entries:
                added.setdefault(phrase, set()).add(step)

    look = (
        "read",
        "show",
        "display",
        "check",
        "view",
        "look at",
        "tell me",
        "bring up",
        "pull up",
        "let me see",
        "can I see",
    )
    navigate = (
        "open",
        "go to",
        "take me to",
        "pull up",
        "bring up",
        "jump to",
        "show",
        "let me see",
    )
    question = ("what is", "what's")
    notes = ("notes", "version notes", "comments", "feedback")
    status = ("status", "version status", "status badge", "version status badge")
    add("inspect-shot-list", look, ("shot list", "list of shots"))
    add(FRAMES, look + question, ("frame range",))
    add("read-status", look + question, status)
    add(SHOT_STEP, navigate, ("shot sh0040", "sh0040"))
    add(OPEN, navigate, ("latest version", "latest take"))
    add(NOTES, look, notes)
    add(NOTES, (*look, "any"), notes, ("on", "for"), ("version", "latest version"))
    add("read-status", look + question, status, ("of", "for"), ("version", "latest version"))
    add("play-preview", ("play", "watch", "preview", "start playing"), ("version",))
    add("play-preview", ("press play", "hit play"), ("on version",))
    add("play-preview", ("run", "start"), ("preview",))
    add("play-preview", ("start", "kick off"), ("playback", "playback of version"))

    if edits:
        # Keep the task ID and destination explicit. Do not share verbs across write actions.
        for name, state in (
            ("start-task", "in progress"),
            ("send-task-for-review", "pending review"),
        ):
            for verb, prep in (("mark", "as"), ("move", "to"), ("put", "into"), ("set", "to")):
                add(name, (verb,), (TASK, "task " + TASK), (prep,), (state,))

        add(
            "submit-review",
            ("submit", "run", "kick off", "start", "send off"),
            ("review job", "review run"),
        )
        add(
            "write-note",
            ("leave", "post", "write", "add", "jot down"),
            ("review note", "note", "comment", "feedback"),
            ("<body>",),
        )

    for phrase, names in added.items():
        if len(names) == 1:
            result[phrase] = {next(iter(names)): 2}

    return result
