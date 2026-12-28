"""Experimental local interpretation of complete clauses, before any route is executed.

These English constructions use the demo's reviewed actions. They have no access to
evaluation cases, the UI, scores or expected results. All other wording defers.
"""

from __future__ import annotations

import re
from dataclasses import replace

from .routes import (
    BINDINGS,
    FRAMES,
    NOTES,
    OPEN,
    SHOT_STEP,
    TASK,
    TASK_STEP,
    Goal,
    clauses_for,
    match,
)

QUESTIONS = "questions"
FRAMING = "frames"
WRITING = "notes"
ALL = frozenset({QUESTIONS, FRAMING, WRITING})

# Terms that can modify a referent. A number is never a wildcard or a spelling guess.
SHOT_CODE = BINDINGS["shot"]
PROJECT = BINDINGS["project"].lower()
CURRENT = r"(?:(?:this|that|the|my|our) )?(?:(?:selected|current|open|active) )?"
SHOT_REF = rf"(?:{CURRENT}shot(?: (?:i'm on|i have open))?|(?:the )?(?:shot )?{SHOT_CODE})"
RECENT = r"(?:latest|newest|most recent)"
VERSION = r"(?:version|take)"
OWNER = rf"(?:{SHOT_REF}'s )?"
VERSION_REF = (
    rf"(?:{OWNER}(?:{CURRENT}|(?:the )?{RECENT} ){VERSION}"
    rf"(?: (?:i have open|i'm on|i'm looking at|that's selected|(?:of|on|for) {SHOT_REF}))?)"
)
LOOK = (
    r"(?:show(?: me)?|display|read(?: me)?|look at|take a look at|view|check|see|"
    r"tell me(?: about)?|let me (?:see|read|check)|can i (?:see|read|check)|"
    r"could i (?:see|read)|i(?:'d like| want) to see|bring up|pull up|open)"
)
NAVIGATE = (
    r"(?:open|go (?:to|into)|take me to|jump to|select|choose|pick|find"
    r"|switch to|pull up|bring up|load|show(?: me)?|let me see)"
)
READ = rf"(?:{LOOK}|what(?:'s| is| are)|which|any)"
FEEDBACK = r"(?:(?:review|version) )?(?:notes|comments|feedback|remarks)"
STATUS = r"(?:(?:review|version) )?status(?: badge)?"
ATTRIBUTE = rf"(?:{FEEDBACK}|{STATUS})"
ARTICLE = r"(?:(?:the|its|their) )?"
QUALIFIER = r"(?:on|of|for|about|from|attached to|left on)"
QUOTE = re.compile(r""""([^"]*)"|“([^”]*)”|\u2018([^\u2019]*)\u2019|(?<!\w)'([^']*)'(?!\w)""")
PREFIX = re.compile(
    r"^(?:(?:please|hey|hi|ok|okay)[, ]+)?"
    r"(?:(?:can you|could you|would you|will you|i need you to|i'd like you to|"
    r"i want to|i'd like to|i need to|let's|go ahead and) )?(?:please )?",
    re.I,
)
DENY = re.compile(
    r"\b(?:never|no|not|don't|dont|do not|cannot|can't|without|instead|except|unless|"
    r"actually|but|cancel|scratch|undo|stop|each|every|both|all|other|previous|older)\b",
    re.I,
)
SPLIT = re.compile(
    r"[.,;!?]?\s+(?:and then|and|then|also|next|followed by|after that"
    r"|(?:once|when) that's done)\s+"
    r"|[.;!?,]\s+|\r?\n\s*",
    re.I,
)


def _goal(step: str, text: str, *, body: str = "", answer: str = "") -> Goal:
    return Goal(step, 3, bool(re.search(rf"\b{RECENT}\b", text)), SHOT_CODE in text, body, answer)


def _read(text: str) -> Goal | None:
    """Questions can name the thing being read before or after its owner."""
    # A read needs an attribute. A bare request to open a record is navigation.
    forms = (
        rf"{READ} {ARTICLE}(?P<attr>{ATTRIBUTE})(?: {QUALIFIER} {VERSION_REF})?",
        rf"{READ} {VERSION_REF}'s (?P<attr>{ATTRIBUTE})(?: (?:say|says|show|shows))?",
        rf"(?:what|which) (?P<attr>{ATTRIBUTE}) (?:is|are)(?: there)? {QUALIFIER} {VERSION_REF}",
        rf"(?:what|which) (?P<attr>{ATTRIBUTE}) (?:does {VERSION_REF} have|did {VERSION_REF} get)",
        rf"(?:what (?:do|does) |{LOOK} what ){ARTICLE}(?P<attr>{ATTRIBUTE})"
        rf"(?: {QUALIFIER} {VERSION_REF})? (?:say|says|show|shows)",
    )

    for pattern in forms:
        if found := re.fullmatch(pattern, text):
            name = NOTES if re.fullmatch(FEEDBACK, found["attr"]) else "read-status"

            return _goal(name, text)

    speakers = r"(?:people|others|(?:the )?reviewers|the team|they|folks)"
    speech = (
        rf"(?:what (?:are {speakers} saying|did {speakers} (?:write|say|comment)|"
        rf"have {speakers} (?:written|said)|do {speakers} think)|"
        rf"{LOOK} what {speakers} (?:wrote|said|think|are saying))"
    )

    if re.fullmatch(rf"{speech} {QUALIFIER} {VERSION_REF}", text):
        return _goal(NOTES, text)

    if re.fullmatch(
        rf"(?:{READ}|what) {ARTICLE}(?:shot list|list of shots|shots)"
        rf"(?: (?:are )?(?:in|for) {CURRENT}project)?",
        text,
    ):
        return _goal("inspect-shot-list", text)

    if re.fullmatch(
        rf"{READ} {ARTICLE}(?:shot description|description of {SHOT_REF}|{SHOT_REF}'s description)",
        text,
    ):
        return _goal(FRAMES, text)

    job = r"(?:review )?job"

    if re.fullmatch(rf"(?:{READ}|what happened (?:with|to)) {ARTICLE}failed {job}", text):
        return _goal("inspect-failed-review", text)

    if re.fullmatch(rf"{READ} {ARTICLE}{job} (?:monitor(?: showing)?|status|result)", text):
        return _goal("check-review", text)

    return None


def _navigate(text: str) -> Goal | None:
    if re.fullmatch(
        rf"(?:{NAVIGATE}|click on) (?:the )?(?:shot )?{SHOT_CODE}(?: in the shot list)?", text
    ):
        return _goal(SHOT_STEP, text)

    if re.fullmatch(rf"{NAVIGATE} {VERSION_REF}", text) and re.search(rf"\b{RECENT}\b", text):
        return _goal(OPEN, text)

    project = rf"(?:the )?(?:project {PROJECT}|{PROJECT} project)"

    if re.fullmatch(
        rf"{NAVIGATE} {project}|(?:make|set) {PROJECT} (?:as )?"
        rf"(?:my |the )?(?:current|active|selected) project|set {CURRENT}project to {PROJECT}",
        text,
    ):
        return _goal("choose-project", text)

    player = r"(?:preview|player|version preview)"
    play = (
        rf"(?:(?:play|watch|preview|start playing|play back) (?:{VERSION_REF}|it)"
        rf"(?: in {ARTICLE}{player})?|"
        rf"run (?:{VERSION_REF}|it) in {ARTICLE}{player}|"
        rf"(?:watch|see|show me|let me see) {VERSION_REF} (?:play|playing|in motion)|"
        rf"(?:start|begin|kick off) {ARTICLE}playback(?: (?:of|on|for) {VERSION_REF})?|"
        rf"(?:hit|press|click) play(?: on {VERSION_REF})?"
        rf"|(?:play|start|run|watch) {ARTICLE}{player})"
    )

    if re.fullmatch(play, text):
        return _goal("play-preview", text)

    return None


def _work(text: str) -> Goal | None:
    """Only imperative, unambiguous transitions. A job and task review are different."""
    submit = r"(?:start|kick off|submit|queue(?: up)?|run|launch|send off)"
    job = r"(?:a |the )?review (?:job|run)"

    if re.fullmatch(rf"{submit} {job}(?: (?:on|for) {SHOT_REF})?", text):
        return _goal("submit-review", text)

    if re.fullmatch(
        rf"{submit} (?:a |the )?simulated failing review job(?: (?:on|for) {SHOT_REF})?", text
    ):
        return _goal("simulate-review-failure", text)

    if re.fullmatch(r"(?:pick|select|choose) (?:the )?animation task", text):
        return _goal(TASK_STEP, text)

    named = rf"(?:the )?(?:task )?{TASK.lower()}"

    if re.fullmatch(rf"(?:pick|select|choose|go to) {named}", text):
        return _goal("pick-task", text)

    task = rf"(?:{named}|{CURRENT}task|it)"
    transition = (
        rf"(?:put|move|set|mark|change|switch) (?:{task}(?: status)?|its status) (?:as|to|into|in) "
    )
    status = r"(?:(?:the )?in[ -]progress(?: state)?|progress)"

    if re.fullmatch(transition + status, text) or re.fullmatch(
        rf"(?:start|begin|kick off)(?: work(?:ing)? on)? {task}", text
    ):
        return replace(_goal("start-task", text), needs_task=TASK.lower() not in text)

    if re.fullmatch(transition + r"pending[ -]review", text):
        return replace(_goal("send-task-for-review", text), needs_task=TASK.lower() not in text)

    return None


FRAME_NOUN = r"(?:frame range|range of frames|frames|frame numbers)"
ENDPOINTS = r"(?:(?:first|start|starting) (?:frame )?and (?:last|end|ending) frames?)"
SHOW = r"(?:show(?: me)?|pull (?:it|that) up|bring (?:it|that) up|let me see (?:it|that))"


def _frame(text: str) -> Goal | None:
    """Recognize a whole frame question before splitting an endpoint pair on 'and'."""
    owner = rf"(?:(?:for|on) {SHOT_REF},? )?"
    suffix = rf"(?: (?:of|on|for|in) {SHOT_REF})?"
    first = r"(?:first|start|starting) frame(?: number)?"
    last = r"(?:last|end|ending|final) frame(?: number)?"
    kinds = (
        ("count", r"(?:frame count|number of frames)"),
        ("range", rf"(?:{FRAME_NOUN}|{ENDPOINTS})"),
        ("first", first),
        ("last", last),
    )
    # A trailing "show it" is a presentation instruction, never a second arbitrary action.
    text = re.sub(rf"[?.!,] (?:{SHOW}|show (?:it|that)(?: to me)?)$", "", text)

    for kind, noun in kinds:
        if (
            re.fullmatch(rf"{owner}{READ} {ARTICLE}{noun}{suffix}", text)
            or re.fullmatch(rf"{owner}{READ} {SHOT_REF}'s {noun}", text)
            or re.fullmatch(
                rf"{owner}(?:which|what) {noun} (?:does {SHOT_REF} "
                rf"(?:have|cover|use|span)|is {SHOT_REF})",
                text,
            )
        ):
            return _goal(FRAMES, text, answer=kind)

    if re.fullmatch(
        rf"{owner}how many frames (?:are (?:there )?in {SHOT_REF}"
        rf"|does {SHOT_REF} (?:have|cover|span|contain)|is {SHOT_REF}(?: long)?|in {SHOT_REF})",
        text,
    ):
        return _goal(FRAMES, text, answer="count")

    if found := re.fullmatch(
        rf"{owner}(?:which|what) frame does (?:{SHOT_REF}|it) (start|begin|end|finish) (?:at|on)"
        r"( and (?:which|what) frame does it (?:end|finish) (?:at|on))?",
        text,
    ):
        start = found[1] in ("start", "begin")

        if found[2] and not start:
            return None

        return _goal(FRAMES, text, answer="range" if found[2] else "first" if start else "last")

    return None


def frame_answer(kind: str, first: int, last: int) -> list[int] | int:
    """Return the requested value in the host's frame numbering, both endpoints inclusive."""
    if type(first) is not int or type(last) is not int or last < first:
        raise ValueError("Invalid frame endpoints")

    answers: dict[str, int | list[int]] = {
        "first": first,
        "last": last,
        "count": last - first + 1,
        "range": [first, last],
    }

    return answers[kind]


WRITE = r"(?:post|add|leave|write|make|put(?: in)?|record|enter|create|jot down)"
MESSAGE = r"(?:a |an |some |the )?(?:review )?(?:note|comment|feedback)"
DEST = rf"(?:(?:on|for|to|in) {VERSION_REF})"


def _write(part: str, quote: str) -> Goal | None:
    """Validate the destination outside the body, retaining the original text verbatim."""
    head = re.match(rf"^{WRITE} {MESSAGE}\b", part, re.I)

    if not head:
        return None

    rest = part[head.end() :].strip()

    if quote:
        if rest.count("<body>") != 1:
            return None

        before, _, after = rest.partition("<body>")
        before = re.sub(
            r"(?:^| )(?:saying|that says|which says|reading"
            r"|with (?:the )?text|with (?:the )?message)$",
            "",
            before.strip().removesuffix(":").strip(),
            flags=re.I,
        )
        body = quote
    else:
        about = re.fullmatch(
            rf"(?:(?P<before>{DEST}) )?(?:about|regarding) (?P<body>.+?)(?: (?P<after>{DEST}))?",
            rest,
            re.I,
        )

        if not about:
            return None

        before, after = about["before"] or "", about["after"] or ""
        body = about["body"]

        # An unquoted topic must not absorb another action, receiver, ID or abandoned edit.
        if not re.fullmatch(r"[\w-]+(?: [\w-]+){0,5}", body) or re.search(
            r"\b(?:on|to|for|in|from|with|about|then|also|and|except|or|delete|remove|"
            r"edit|send|publish|email|cancel|sh\d+|v\d+)\b|_",
            body,
            re.I,
        ):
            return None

    before, after = before.strip(), after.strip()

    if before and after:
        return None

    owner = (before or after).lower()

    if owner and not re.fullmatch(DEST, owner):
        return None

    if not body.strip() or body != body.strip() or re.search(r"[\[\]<>\r\n]", body):
        return None

    return _goal("write-note", owner, body=body)


def _clean(part: str) -> str:
    """Remove polite wrappers, never identifiers, changes of mind or new commands."""
    part = PREFIX.sub("", part.strip())
    part = re.sub(r",? please$", "", part, flags=re.I)
    part = re.sub(r",? for me$", "", part, flags=re.I)

    return part


def _clause(
    part: str, quote: str, entries: dict[str, dict[str, int]], features: frozenset[str]
) -> list[Goal]:
    text = " ".join(part.lower().split())

    if DENY.search(text):
        return []

    if WRITING in features and re.match(rf"{WRITE} {MESSAGE}\b", text):
        goal = _write(part, quote)

        return [goal] if goal else []

    if FRAMING in features and "frame" in text and (goal := _frame(text)):
        return [goal]

    if QUESTIONS in features and "<body>" not in text:
        goal = _read(text) or _navigate(text) or _work(text)

        if goal:
            return [goal]

    options = match(part, quote, entries, strict_notes=True)

    if WRITING in features and any(g.name == "write-note" for g in options):
        return []

    return options


def interpret(
    request: str, entries: dict[str, dict[str, int]], features: frozenset[str] = ALL
) -> tuple[list[list[Goal]], str]:
    """Return one complete list of goals or no plan. Resolve state separately."""
    if not features:
        return clauses_for(request, entries, strict_notes=True)

    if "<" in request or ">" in request or len(request) > 1000:
        return [], "split"

    quotes = list(QUOTE.finditer(request))

    if len(quotes) > 1:
        return [], "split"

    body = ""

    if quotes:
        found = quotes[0]
        body = next(g for g in found.groups() if g is not None)

        if not body.strip():
            return [], "match"

        request = request[: found.start()] + "<body>" + request[found.end() :]

    raw = request.strip().rstrip(".?!")

    if any(c in raw for c in '"“”'):
        return [], "split"

    if QUESTIONS in features:
        raw = _clean(raw)
    else:
        raw = re.sub(r"^(?:please |could you )| please$", "", raw, flags=re.I)

    if FRAMING in features and re.match(rf"{LOOK} ", raw, re.I):
        raw = re.sub(
            rf"^({LOOK} {ARTICLE})shot description and (?:the )?frame range\b",
            r"\1frame range",
            raw,
            flags=re.I,
        )

    if FRAMING in features and "frame" in raw.casefold() and not DENY.search(raw):
        frame = _frame(raw.lower())

        if frame:
            return [[frame]], "matched"

    parts = SPLIT.split(raw)

    if len(parts) > 6:
        return [], "split"

    goals: list[list[Goal]] = []

    for part in parts:
        if QUESTIONS in features:
            part = _clean(part)

        choices = _clause(part, body if "<body>" in part else "", entries, features)

        if len(choices) != 1:
            return [], "match"

        # A version or job must never become a task just because a task is also selected.
        if (
            choices[0].name in ("start-task", "send-task-for-review")
            and re.search(r"\bits?\b", part, re.I)
            and goals
            and goals[-1][0].name not in (TASK_STEP, "pick-task")
        ):
            return [], "match"

        goals.append(choices)

    flat = [g[0] for g in goals]

    if body and not any(g.body for g in flat):
        return [], "match"

    if sum(bool(g.body) for g in flat) > 1 or sum(g.name == FRAMES for g in flat) > 1:
        return [], "planning"

    return goals, "matched"
