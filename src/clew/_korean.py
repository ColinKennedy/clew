"""Match a Korean request against authored ``# example(ko):`` lines, without a model.

Korean attaches particles to nouns, spaces words freely and changes a verb's ending to be polite
or to join two commands. Those differences are allowed here. Every other word of the request must
come from an example, so an unfamiliar condition or action leaves the request unmatched.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

__all__ = [
    "KoreanIndex",
    "KoreanMatch",
    "changes",
    "commands",
    "is_korean",
    "only_looks",
    "scope",
    "topic",
    "without",
    "wording",
]

_HANGUL = re.compile(r"[가-힣]")
_SLOT = re.compile(r"<([^<>\s]+)>")
_PARTICLE = "을|를|이|가|은|는|의|에|도"
_TRAILING = re.compile(rf"(?<=.)(?:{_PARTICLE})$")
_POLITE = (
    r"(?:\s*(?:주시겠어요|주실래요?|주십시오|주세요|줄래요?|줄\s*수\s*(?:있어요?|있을까요?|있나요?)"
    r"|주면\s*(?:돼요?|안\s*돼요?)|줘\s*봐|줘요?|주라|봐\s*줘요?|봐\s*주세요|봐요?))"
)
_ENDING = re.compile(_POLITE + "$")
# Verbs that ask for the same thing. A reading verb never stands in for one that changes data.
_READ = ("보여", "알려", "확인해", "체크해", "읽어", "말해")
_OPEN = ("열어", "띄워", "불러와")
_SELECT = ("선택해", "골라")
_PLAY = ("재생해", "틀어", "플레이해")
_CHANGE = ("바꿔", "변경해", "전환해")
_READ_QUESTION = (
    r"뭐야|뭐예요|뭐지|어때요?|어떻게\s*(?:돼요?|되나요?|되지)|볼\s*수\s*있어요?|보고\s*싶어요?"
)
# "Open it and" cannot be derived from "open it, please" for irregular verbs.
_JOINED = {
    "열어": r"열고|연", "보여": "보여주고", "골라": "고르고|고른", "바꿔": "바꾸고|바꾼",
    "틀어": "틀고|튼", "찾아": "찾고|찾은", "남겨": "남기고|남긴", "보내": "보내고|보낸",
    "돌려": "돌리고|돌린", "걸어": "걸고|건", "읽어": "읽고|읽은", "띄워": "띄우고|띄운",
    "눌러": "누르고|누른", "달아": "달고|단", "올려": "올리고|올린", "불러와": "불러오고|불러온",
}
_AFTER = r"(?:\s*(?:다음|뒤|후)에?)?"
_OPENER = r"(?:(?:혹시|저기|그럼|이제|일단|먼저|우선|미안한데|바쁘겠지만)[,\s]+)*"
_CLOSER = (
    r"(?:\s*(?:부탁해요?|부탁드려요|고마워요?|감사합니다|땡큐|ㅎ+|ㅋ+"
    r"|[~!?.\u3002\uff01\uff1f]+))*\s*"
)
_NEXT = r"\s*(?:,\s*)?(?:(?:그리고|그\s*다음에?|그러고\s*나서|그런\s*다음에?|그\s*후에?)\s*)?"
_GAP = r"\s*(?:(?:좀|하나|한\s*번)\s*)?"
_MAX_PARTS = 6
_ABOUT = {"대한": "대(?:한|해서?)", "관련": "관련(?:해서?|된)?"}
# Unquoted free text must not hide another command, as in "delete it and leave a note about ...".
_COMMAND = re.compile(r"(?:고|서|면|줘|지만|니까|는데)\s")
_OPEN_QUOTE, _CLOSE_QUOTE = "[\"'\u201c\u2018]?", "[\"'\u201d\u2019]?"
_UNQUOTED = "[^\"'\u201c\u201d\u2018\u2019]+?"

# ------------------------------------------------------- reading a request by similar wording

_QUOTED = re.compile("[\"'\u201c\u2018](.+?)[\"'\u201d\u2019]")
_TOPIC = re.compile(
    r"^(?:(?:이|현재|선택한|지금)\s+\S+에?\s+)?(.+?)"
    r"(?:에\s*대(?:한|해서?)|\s*관련(?:해서|된)?|이?라고)(?=\s)"
)
# "열고" and "선택해서" end a command. "보고 싶어", "보고 있는" and "관련해서" do not.
_CUT = re.compile(
    r"(?<=[가-힣])(?:(?<![다라말려])(?<!그리)고|(?<=[해어여아려])(?<!관련해)(?<!대해)서"
    r"|(?<=[한은운긴튼연]) (?:다음|뒤|후)에?)(?!\s*(?:싶|있|나서)),?\s+"
    r"(?:그리고\s+|그\s*다음에?\s+|나서\s+)?|,\s+"
)
_CLOSED = "[가-힣\"'\u201d\u2019]"
_SENTENCE = re.compile(rf"(?<={_CLOSED}[.!?])\s+|(?<={_CLOSED}[.!?][.!?])\s+")
_JOINER = re.compile(r"^(?:그리고|그 다음에?|그다음에?|그리고 나서)\s+")
_ASKS = re.compile(r"(?:줘|요|봐|자|해|까|니|야|돼|래|어|탁)[\s.!?~]*$")
_ALONE = {form: verb for verb, forms in _JOINED.items() for form in forms.split("|")}
_COURTESY = re.compile(
    r"(?:가능하(?:시)?면|괜찮으(?:시)?면|(?:시간|여유)(?:이|가)?\s*(?:되|나|있으)(?:시)?면)\s*"
)
# Words that change what a command covers or whether it applies. "Mute it" and
# "don't mute it" have almost the same letters.
_SCOPE = re.compile(
    r"지\s*(?:마|말|않|못)|(?:^|\s)(?:안|못)\s|아님|아니|말고|없이"
    r"|(?<![화장측전정표])면(?=[\s,])|거나(?=\s)|(?:이나|로나|(?<=[가-힣]{2})(?<!하)(?<!구)(?<!제)"
    r"(?<!무)나)(?=\s)|때(?=\s)|전에|(?<!언제)(?<!어디)까지(?=\s)|했다가|랑(?=\s)|(?:이|하)고\s*나면"
    r"|모든|모두|전부|전체|다른|나머지|(?:둘|셋|채)\s*다(?=\s)|빼(?=고|\s|$)|제외|마다|각각"
    r"|(?:^|\s)(?:두|세|여러)\s|들(?=[\s을은이도만]|$)"
    r"|내일|모레|나중에|이따|[월화수목금토일]요일|(?:다음|이번)\s*(?:주|달)"
    r"|해제|풀어|취소|되돌|불가|(?:^|\s)(?:꺼|켜)(?=\s|$)"
)
# The closing verb says whether a command only looks or also changes something.
_LOOKS = re.compile(rf"(?:{'|'.join(_READ)})$")
_CHANGES = re.compile(
    r"(?:바꿔|변경해|전환해|설정해|수정해|고쳐|삭제해|지워|옮겨|보내|추가해|만들어|올려|내려|닫아"
    r"|저장해|복제해|복사해|배정해|등록해)$"
)
_LEADING = re.compile(r"^(?:이거|이건|이|지금|현재|선택한)\s+")
_FILLER = re.compile(r"(?:^|\s)좀(?=\s)")
_SUGGESTS = re.compile(r"[가-힣](?:까|래)요?$")
_PARTICLES = r"(?:으로|에서|부터|까지|에게|한테|이랑|을|를|의|은|는|이|가|로|에|랑|도|만)?"


@dataclass(frozen=True)
class KoreanMatch:
    ref: str
    text: str
    phrase: str
    values: Mapping[str, str]


@dataclass(frozen=True)
class _Pattern:
    ref: str
    phrase: str
    last: re.Pattern[str]
    """The request ends here."""
    joined: re.Pattern[str] | None
    """Another command follows. None for a question."""
    weight: int
    """How many authored characters a match explains."""


class KoreanIndex:
    """Compiled Korean examples: ``(step reference, phrase, read only, makes a selection)``."""

    def __init__(
        self, examples: Iterable[tuple[str, str, bool, bool]], free: Collection[str]
    ) -> None:
        rows = tuple(examples)
        verbs = _verb_stems(rows)

        self._free = frozenset(free)
        self._patterns = tuple(
            _compile(ref, phrase, free, read_only, selects, verbs[ref])
            for ref, phrase, read_only, selects in rows
        )

    def match(self, request: str) -> tuple[KoreanMatch, ...] | None:
        """None when no reading explains every word. Empty when two readings fit equally well."""
        text = unicodedata.normalize("NFC", request).strip()
        opener = re.match(_OPENER, text)
        found: list[tuple[int, tuple[KoreanMatch, ...]]] = []
        self._read(text, opener.end() if opener else 0, 0, (), found)

        if not found:
            return None

        best = max(weight for weight, _ in found)
        readings = {
            tuple((m.ref, tuple(sorted(m.values.items()))) for m in matches): matches
            for weight, matches in reversed(found) if weight == best
        }

        return next(iter(readings.values())) if len(readings) == 1 else ()

    def _read(
        self, text: str, pos: int, weight: int, before: tuple[KoreanMatch, ...],
        found: list[tuple[int, tuple[KoreanMatch, ...]]],
    ) -> None:
        for p in self._patterns:
            hit = p.last.fullmatch(text, pos)

            if hit and self._clear(hit):
                match = KoreanMatch(p.ref, text[pos:].strip(), p.phrase, hit.groupdict())
                found.append((weight + p.weight, (*before, match)))

            hit = p.joined.match(text, pos) if p.joined and len(before) < _MAX_PARTS - 1 else None

            if hit and pos < hit.end() < len(text) and self._clear(hit):
                match = KoreanMatch(p.ref, hit[0].strip(), p.phrase, hit.groupdict())
                self._read(text, hit.end(), weight + p.weight, (*before, match), found)

    def _clear(self, hit: re.Match[str]) -> bool:
        """Free text is a short topic or quoted, never a second command."""
        for name in self._free & hit.groupdict().keys():
            quoted = hit.start(name) and hit.string[hit.start(name) - 1] in "\"'\u201c\u2018"

            if not quoted and _COMMAND.search(hit[name]):
                return False

        return True


def _verb_stems(
    rows: Iterable[tuple[str, str, bool, bool]],
) -> defaultdict[str, set[str]]:
    """Collect, per scenario ref, the verb stems that its example phrases end with."""
    verbs: defaultdict[str, set[str]] = defaultdict(set)

    for ref, phrase, _, _ in rows:
        last = unicodedata.normalize("NFC", phrase).rstrip(".!").rsplit(maxsplit=1)[-1]

        if stem := _ENDING.sub("", last):
            verbs[ref].update({stem} - {last})

    return verbs


def is_korean(text: str) -> bool:
    return _HANGUL.search(unicodedata.normalize("NFC", text)) is not None


def _word(word: str) -> str:
    """One authored word, with its particle optional."""
    if word in _ABOUT:
        return _ABOUT[word]

    if not _HANGUL.search(word):
        return re.escape(word) + rf"(?:{_PARTICLE})?"

    for ending in ("으로", "로"):
        if word.endswith(ending) and len(word) > len(ending):
            return re.escape(word.removesuffix(ending)) + "(?:으?로)?"

    return re.escape(_TRAILING.sub("", word)) + rf"(?:{_PARTICLE})?"


def _verb(
    word: str, read_only: bool, selects: bool, named: bool, verbs: Collection[str]
) -> tuple[str, str] | None:
    """Regular expressions for the closing verb and for the same verb before another command."""
    stem = _ENDING.sub("", word)

    if stem == word:
        return None

    family: tuple[str, ...] = (stem,)

    if not named:
        pass  # "<task> 선택해줘" alone does not say what kind of record the ID is.
    elif stem in _READ and read_only:
        family = _READ
    elif stem in _OPEN + _SELECT and selects:
        family = _OPEN + _SELECT
    else:
        family = next((f for f in (_OPEN, _SELECT, _PLAY, _CHANGE) if stem in f), family)

    if named:
        # Verbs the author already uses for this step ask for the same effect.
        family = tuple(dict.fromkeys((*family, *sorted(verbs))))

    final, joined = [], []

    for verb in family:
        final.append(rf"{verb}{_POLITE}?")
        forms = [rf"{verb}\s*주고", rf"{verb}\s*준{_AFTER}", rf"{verb}서"]

        if verb.endswith("해"):
            noun = verb.removesuffix("해")
            final.append(rf"{noun}\s*(?:해{_POLITE}?|하기|하자|할게|할래요?|하고\s*싶어요?)?")
            forms += [rf"{noun}\s*하고", rf"{noun}\s*해서", rf"{noun}\s*한{_AFTER}"]
        elif verb in _JOINED:
            forms.append(rf"(?:{_JOINED[verb]}){_AFTER}")
            final.append(rf"{_JOINED[verb].partition('|')[0]}\s*싶어요?")

        joined += [*forms, rf"{verb}{_POLITE}"]

    if read_only and stem in _READ:
        final += [_READ_QUESTION, ""]

    return f"(?:{'|'.join(final)})", f"(?:{'|'.join(joined)})"


def _question(word: str) -> str:
    """'됐어?' can also be '됐나요?' or '됐는지 확인해줘'."""
    check = rf"\s*(?:{'|'.join(_READ)}|봐){_POLITE}"

    if word.endswith("이야"):
        noun = re.escape(word.removesuffix("이야"))

        return rf"{noun}(?:이야|야|이에요|예요|이지|인가요?|임|인지{check})"

    if word.endswith("돼"):
        return re.escape(word.removesuffix("돼")) + rf"(?:돼요?|되나요?|되지|되는지{check})"

    if word.endswith("어"):
        stem = re.escape(word.removesuffix("어"))

        return rf"{stem}(?:어요?|나요?|니|지|죠|냐|을까요?|는지{check})"

    return re.escape(word) + "요?"


def _literals_and_slots(word: str, free: Collection[str]) -> tuple[list[str], int]:
    """Return patterns up to the last slot in ``word``, and where the rest of the word starts."""
    out, pos = [], 0

    for slot in _SLOT.finditer(word):
        out.append(re.escape(word[pos : slot.start()]))
        name = slot.group(1)

        if name in free:
            out.append(rf"{_OPEN_QUOTE}(?P<{name}>{_UNQUOTED}){_CLOSE_QUOTE}")
        else:
            out.append(
                rf"{_OPEN_QUOTE}(?P<{name}>[A-Za-z0-9][A-Za-z0-9_.-]*){_CLOSE_QUOTE}"
            )

        pos = slot.end()

    return out, pos


def _word_pattern(word: str, free: Collection[str]) -> str:
    """Return the pattern for one example word, with its slots and particle."""
    out, pos = _literals_and_slots(word, free)
    rest = word[pos:]

    if not pos:
        out.append(_word(rest))
    elif rest == "라고":
        out.append(r"\s*(?:이?라고|(?<=[다라])고)")
    elif rest and re.fullmatch(_PARTICLE, rest) is None:
        out.append(r"\s*" + (_word(rest) if rest not in {"로", "으로"} else "(?:으?로)?"))
    else:
        out.append(rf"(?:{_PARTICLE})?")

    return "".join(out)


def _compile(
    ref: str, phrase: str, free: Collection[str], read_only: bool, selects: bool,
    verbs: Collection[str],
) -> _Pattern:
    text = unicodedata.normalize("NFC", phrase).strip()
    asks = text.endswith(("?", "\uff1f"))
    words = text.rstrip("?\uff1f.!").split()
    named = len(words) == 1 or any(_HANGUL.search(_SLOT.sub("", w)) for w in words[:-1])
    verb = None if asks else _verb(words[-1], read_only, selects, named, verbs)
    pieces = []

    for i, word in enumerate(words):
        if i == len(words) - 1 and (verb or asks):
            continue

        pieces.append(_word_pattern(word, free))

    body = _GAP.join(pieces)
    lead = body + _GAP if pieces else ""

    if asks:
        last, joined = lead + _question(words[-1]), None
    elif verb:
        last, joined = lead + verb[0], lead + verb[1]
    else:
        last, joined = body, None

    weight = len(re.sub(r"\s", "", _SLOT.sub("", text)))
    flags = re.IGNORECASE

    return _Pattern(
        ref, " ".join(w if "<" in w else w.casefold() for w in words),
        re.compile(last + _CLOSER, flags),
        re.compile(joined + _NEXT, flags) if joined else None, weight,
    )


def commands(request: str) -> list[str]:
    """Split sentences and joined commands, and give each the ending it would have alone."""
    text = unicodedata.normalize("NFC", request).strip()
    masked = _QUOTED.sub(lambda m: m[0][0] + "x" * (len(m[0]) - 2) + m[0][-1], text)
    parts: list[str] = []
    start = 0

    for end in [*(m.span() for m in _SENTENCE.finditer(masked)), (len(text), len(text))]:
        parts += _joined(text[start : end[0]], masked[start : end[0]])
        start = end[1]

    return [part for part in (_JOINER.sub("", part.strip()).strip() for part in parts) if part]


def _split_at_commands(text: str, masked: str) -> tuple[list[str], int]:
    """Cut off each command that another follows. Also return where the last one starts."""
    parts, start = [], 0

    for cut in _CUT.finditer(masked):
        before, after = masked[start : cut.start() + 1].rstrip(", "), masked[cut.end() :].strip()

        # A comma joins two commands only when both sides ask for something.
        if cut[0].startswith(",") and not (_ASKS.search(before) and _ASKS.search(after)):
            continue

        # "확인해서 알려줘" asks once.
        if cut[0].startswith("서") and " " not in after:
            continue

        parts.append(_alone(text[start : cut.end()].strip().rstrip(",")))
        start = cut.end()

    return parts, start


def _joined(text: str, masked: str) -> list[str]:
    parts, start = _split_at_commands(text, masked)

    return [*parts, text[start:]]


def _alone(text: str) -> str:
    if text.endswith("주시고"):
        return text[:-3] + "줘"

    for form in sorted(_ALONE, key=len, reverse=True):
        if text.endswith(form):
            return text.removesuffix(form) + _ALONE[form] + "줘"

    changed = re.sub(r"(?:하고|해서|한 (?:다음|뒤|후)에?)$", "해줘", text)

    if changed != text:
        return changed

    if text.endswith("서"):
        return text[:-1] + "줘"

    return text[:-1] + "기" if text.endswith("고") else text


def topic(command: str) -> tuple[str, bool] | None:
    """The free text in a command, and whether quotes mark where it starts and ends."""
    if found := _QUOTED.search(command):
        return found[1], True

    found = _TOPIC.match(command)

    return (found[1], False) if found else None


def wording(command: str) -> str:
    """The command without polite endings and fillers, and with one verb for each family."""
    text = _LEADING.sub("", _ENDING.sub("", unicodedata.normalize("NFC", command).strip(" ?!.~")))
    text = _FILLER.sub("", text)

    for family in (_READ, _OPEN, _PLAY, _CHANGE, _SELECT):
        for verb in family:
            if text.endswith(verb):
                return text.removesuffix(verb) + family[0]

    return text


def _stem(command: str) -> str:
    return _ENDING.sub("", _QUOTED.sub("", command).rstrip(" ?\uff1f!.~"))


def scope(command: str) -> frozenset[str]:
    """Words such as "not", "all", "if", "undo" and "tomorrow" that an example must share."""
    return frozenset(w.strip() for w in _SCOPE.findall(_COURTESY.sub("", _stem(command)) + " "))


def only_looks(command: str) -> bool:
    """Tell whether it is "Show me ..." or a current-state question, not "Could you ...?"."""
    text = command.rstrip(" .!~")

    if _LOOKS.search(_stem(command)):
        return True

    if not text.endswith(("?", "\uff1f")):
        return False

    text = text.rstrip(" ?\uff1f")

    return _ENDING.search(text) is None and _SUGGESTS.search(text) is None


def changes(command: str) -> bool:
    """Tell whether it is "Set ...", "move ..." or similar, which a show-only step cannot do."""
    return _CHANGES.search(_stem(command)) is not None


def without(command: str, name: str) -> str:
    """The command with a record name and its particle removed."""
    return re.sub(rf"{re.escape(name)}{_PARTICLES}(?=\s|$)\s*", "", command, count=1).strip()
