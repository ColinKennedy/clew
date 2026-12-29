"""Compare English and Korean requests against an English library and a Korean copy of it.

The library is ``tests/fixtures/ranking/scenarios``. ``--bigrams`` tries a prototype tokenizer
that also indexes pairs of Hangul letters. It patches this process only. ``--meaning`` ranks
steps by the meaning model alone, with and without the Korean request ending.
"""

from __future__ import annotations

import argparse
import os
import re
import tempfile
import unicodedata
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from clew.model import Scenario, Step

import clew.index
from clew import Fact, ObservedState
from clew.config import RankingConfig
from clew.evaluation import write_json
from clew.index import DEFAULT_MODEL, Embedder, SearchIndex
from clew.loader import load_library
from clew.planning import Planner

SCENARIOS = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "ranking" / "scenarios"
MULTILINGUAL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MODELS = {"none": None, "default": DEFAULT_MODEL, "multilingual": MULTILINGUAL}
HANGUL = re.compile(r"[가-힣]+")
STATE = ObservedState(
    visible=frozenset({"shot_list", "shot_detail", "chat"}),
    facts=frozenset(
        {
            Fact.of("logged_in"),
            Fact.of("selected", project="ORBIT"),
            Fact.of("selected", version="v003"),
            Fact.of("selected", task="lighting"),
            Fact.of("assigned_to_me", task="lighting"),
        }
    ),
    selection={"shot": "sh0040", "version": "v003", "task": "lighting"},
)

NAMES = {
    "add_note": "버전에 리뷰 노트 추가",
    "compare_versions": "두 버전을 나란히 비교",
    "quick_play": "최신 버전 바로 재생",
    "render_shot": "팜에서 샷 렌더",
    "update_task": "내 작업 상태 설정",
    "open_shot": "샷 목록에서 샷 열기",
    "review_version": "샷의 버전 재생",
}
VERSIONS = (
    "사용자가 샷의 버전 탭을 연다",
    None,
    "샷의 모든 퍼블리시된 버전이 여기에 나열된다.",
    None,
)
# step: (action, look, action tip, explanation tip)
STEPS = {
    "add_note/open-notes": (
        "사용자가 버전의 노트 패널을 연다",
        None,
        "노트는 팀 전체와 공유된다.",
        None,
    ),
    "add_note/write-note": (
        "사용자가 노트 편집기에 노트 내용을 입력한다",
        None,
        "다른 사람이 문제를 찾을 수 있도록 프레임 번호를 적는다.",
        None,
    ),
    "add_note/send-note": (
        "사용자가 보내기를 클릭한다",
        "노트 목록",
        None,
        "새 노트가 목록 맨 위에 표시된다.",
    ),
    "compare_versions/open-versions": VERSIONS,
    "compare_versions/pick-pair": (
        '사용자가 버전 목록에서 버전 "<first>"와 "<second>"를 ctrl 클릭한다',
        "나란히 비교 보기",
        "ctrl을 누른 채 두 버전을 한 번에 선택한다.",
        "두 버전이 동시에 재생되며 슬라이더로 비교한다.",
    ),
    "quick_play/play-latest": (
        "사용자가 플레이어에서 샷의 최신 버전을 재생한다",
        None,
        "목록에서 고르지 않고 최신 버전을 바로 플레이어에서 연다.",
        None,
    ),
    "render_shot/open-render": ("사용자가 샷의 렌더 패널을 연다", None, None, None),
    "render_shot/set-frames": (
        "사용자가 렌더할 프레임 범위를 입력한다",
        None,
        "전체 샷을 렌더하려면 비워 둔다.",
        None,
    ),
    "render_shot/submit-render": (
        "사용자가 렌더 제출을 클릭한다",
        "작업 모니터",
        None,
        "렌더 작업이 대기 상태로 맨 위에 나타난다.",
    ),
    "render_shot/wait-render": (
        None,
        "작업 모니터의 렌더 작업 행",
        None,
        "렌더링은 시간이 걸릴 수 있으니 계속 일하고 나중에 돌아온다.",
    ),
    "update_task/open-tasks": ("사용자가 샷의 작업 목록을 연다", None, None, None),
    "update_task/pick-task": (
        '사용자가 작업 목록에서 작업 "<task>"를 클릭한다',
        "작업 상세",
        None,
        None,
    ),
    "update_task/set-status": (
        '사용자가 상태 메뉴에서 작업 상태를 "<status>"로 설정한다',
        None,
        "부서에 허용된 상태만 나열된다.",
        None,
    ),
    "open_shot/pick-project": (
        '사용자가 프로젝트 선택기에서 프로젝트 "<project>"를 선택한다',
        None,
        "모든 샷은 프로젝트에 속하므로 먼저 프로젝트를 고른다.",
        None,
    ),
    "open_shot/filter-shots": (
        '사용자가 샷 목록 필터에 "<shot>"을 입력한다',
        None,
        "목록을 하나의 샷으로 좁힌다.",
        None,
    ),
    "open_shot/open-shot": (
        '사용자가 샷 목록에서 샷 "<shot>"을 더블 클릭한다',
        "샷 상세 패널",
        None,
        "샷의 프레임 범위, 설명, 담당자.",
    ),
    "review_version/open-versions": VERSIONS,
    "review_version/pick-version": (
        '사용자가 버전 목록에서 버전 "<version>"을 클릭한다',
        "버전 미리보기",
        None,
        "미리보기가 목록 옆에 열린다.",
    ),
    "review_version/read-status": (
        None,
        "버전의 리뷰 상태 배지",
        None,
        "초록은 승인됨, 주황은 수정 요청을 뜻한다.",
    ),
    "review_version/play-version": ("사용자가 버전 미리보기에서 재생을 누른다", None, None, None),
}

# (English, Korean, step the plan must contain)
SUPPORTED = (
    ("open the versions tab", "버전 탭 열어줘", "open-versions"),
    ("check the review status", "리뷰 상태 확인해줘", "read-status"),
    ("play the latest version", "최신 버전 재생해줘", "play-latest"),
    ("open the task list", "작업 목록 열어줘", "open-tasks"),
    ("open the render panel", "렌더 패널 열어줘", "open-render"),
    ("submit the render", "렌더 제출해줘", "submit-render"),
    ("open the notes panel", "노트 패널 열어줘", "open-notes"),
    ("compare two versions side by side", "두 버전을 나란히 비교해줘", "pick-pair"),
    ("set the task status to WIP", "작업 상태를 WIP로 바꿔줘", "set-status"),
    ("enter the frame range", "프레임 범위 입력해줘", "set-frames"),
    ("pick project ORBIT", "ORBIT 프로젝트 선택해줘", "pick-project"),
    ("open shot sh0040", "sh0040 샷 열어줘", "open-shot"),
)
# Nothing in the library does these, so the plan should be one gap.
UNSUPPORTED = (
    ("order a pizza", "피자 주문해줘"),
    ("what's the weather tomorrow", "내일 날씨 어때?"),
    ("email my manager", "팀장님께 이메일 보내줘"),
    ("switch to the dark theme", "어두운 테마로 바꿔줘"),
    ("export a PDF", "PDF로 내보내줘"),
    ("book a meeting room", "회의실 예약해줘"),
    ("delete the note", "note 삭제해줘"),
    ("cancel the render", "render 취소해줘"),
    ("delete the version", "version 삭제해줘"),
    ("lower the volume", "볼륨 줄여줘"),
)

# The same intent in words the steps do not use. Any listed step counts.
DIFFERENT_WORDS = (
    ("see if it was approved", "승인됐는지 봐줘", "read-status"),
    ("watch the newest take", "제일 새로운 거 틀어줘", "play-latest"),
    ("leave some feedback", "피드백 남겨줘", "open-notes write-note send-note"),
    ("send it to the farm", "팜으로 보내줘", "submit-render open-render"),
    ("mark it as finished", "완료로 표시해줘", "set-status"),
    ("what do I have to do", "내가 할 일 보여줘", "open-tasks"),
    ("see what changed between the two", "둘이 뭐가 다른지 보여줘", "pick-pair"),
    ("find a shot", "샷 찾아줘", "filter-shots open-shot"),
)
ENDING = re.compile(r"\s*(주세요|줘요|줘)$")

_original = clew.index.tokenize


def bigrams(text: str) -> list[str]:
    """Tokenize as usual, plus the character pairs of each Hangul word."""
    text = unicodedata.normalize("NFC", text)
    pairs = [w[i : i + 2] for w in HANGUL.findall(text) for i in range(max(len(w) - 1, 1))]

    return _original(text) + pairs


def translated(scenarios: Iterable[tuple[str, Scenario]]) -> dict[str, Scenario]:
    """Return the library with its names and step texts replaced by the Korean ones."""
    def step(key: str, old: Step) -> Step:
        action, look, action_tip, explanation_tip = STEPS[f"{key}/{old.id}"]

        return replace(
            old, action=action, look=look, action_tip=action_tip, explanation_tip=explanation_tip
        )

    return {
        key: replace(s, name=NAMES[key], steps=tuple(step(key, old) for old in s.steps))
        for key, s in scenarios
    }


def measure(planner: Planner, column: int) -> tuple[dict[str, int], dict[str, list[str]]]:
    """Plan each supported request in one column and count how the answers came out."""
    counts = {"right": 0, "no_match": 0, "wrong": 0, "unsupported_matched": 0}
    paths: dict[str, list[str]] = {}

    for row in SUPPORTED:
        path = paths[row[column]] = planner.plan([row[column]], STATE).path

        if row[2] in {ref.rpartition("/")[2] for ref in path}:
            counts["right"] += 1
        else:
            counts["no_match" if "GAP" in path else "wrong"] += 1

    for unsupported in UNSUPPORTED:
        path = paths[unsupported[column]] = planner.plan([unsupported[column]], STATE).path
        counts["unsupported_matched"] += path != ["GAP"]

    return counts, paths


def meaning(index: SearchIndex, column: int, strip_ending: bool) -> dict[str, int]:
    """How often the wanted step scores best, and how often it beats every unsupported request."""
    steps = [i for i, doc in enumerate(index.docs) if doc.level == "step"]

    def best(rows: Sequence[tuple[str, ...]]) -> list[tuple[tuple[str, ...], str, float]]:
        texts = [ENDING.sub("", row[column]) if strip_ending else row[column] for row in rows]
        vectors = index.embed_queries(texts)

        if vectors is None:
            raise RuntimeError("The search index returned no vectors for the Korean texts.")

        scores = index.meaning_scores(vectors)[:, steps]
        found = [index.docs[steps[i]].step_ids[0] for i in scores.argmax(axis=1)]

        return [
            (row, step, float(score))
            for row, step, score in zip(rows, found, scores.max(axis=1), strict=True)
        ]

    ceiling = max(score for _, _, score in best(UNSUPPORTED))
    same, different = (
        [score for row, step, score in best(rows) if step in row[2].split()]
        for rows in (SUPPORTED, DIFFERENT_WORDS)
    )
    clear = sum(bool(score > ceiling) for score in same + different)

    return {"same_words": len(same), "different_words": len(different), "clear": clear}


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, action="append", help="default: all")
    parser.add_argument("--bigrams", action="store_true")
    parser.add_argument("--meaning", action="store_true")
    parser.add_argument("--output", type=Path)

    return parser.parse_args()


def _measure_model(
    name: str, args: argparse.Namespace, cache: str, english: dict[str, Scenario]
) -> list[dict[str, object]]:
    """Run one model on both libraries, printing and returning each row."""
    rows: list[dict[str, object]] = []
    model = MODELS[name]
    embedder = Embedder(model, cache_dir=cache) if model else None

    if embedder and not embedder.available:
        raise SystemExit(f"{name}: {embedder.failure}")

    for language, library in (("en", english), ("ko", translated(english.items()))):
        index = SearchIndex.build(library, embedder=embedder)

        if args.meaning:
            for column, asked, strip in ((0, "en", False), (1, "ko", False), (1, "ko", True)):
                if embedder:
                    row: dict[str, object] = {
                        "model": name,
                        "library": language,
                        "request": asked,
                    }
                    row |= {"ending_removed": strip, **meaning(index, column, strip)}
                    print(row, flush=True)
                    rows.append(row)

            continue

        planner = Planner(library, index, RankingConfig(use_meaning=embedder is not None))

        for column, asked in enumerate(("en", "ko")):
            counts, paths = measure(planner, column)
            row = {"model": name, "library": language, "request": asked, **counts}
            print(row, flush=True)
            rows.append({**row, "paths": paths})

    return rows


def _measure_models(args: argparse.Namespace) -> list[dict[str, object]]:
    """Run each requested model on the English and Korean libraries, printing each row."""
    cache = os.environ.get("CLEW_TEST_MODEL_CACHE") or f"{tempfile.gettempdir()}/fastembed_cache"
    english = load_library(SCENARIOS)

    return [
        row for name in args.model or MODELS for row in _measure_model(name, args, cache, english)
    ]


def main() -> None:
    """Measure Korean request matching and optionally save the rows."""
    args = _parse_args()

    if args.bigrams:
        clew.index.tokenize = bigrams

    rows = _measure_models(args)

    if args.output:
        write_json(args.output, {"bigrams": args.bigrams, "rows": rows})


if __name__ == "__main__":
    main()
