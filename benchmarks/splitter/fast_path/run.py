"""Compare the local fast-path routers on a saved snapshot."""

from __future__ import annotations

import argparse
from pathlib import Path
from time import perf_counter
from typing import cast

from benchmarks.splitter.splitters import rules_fuzzy

from clew.evaluation import load_cases, write_json

from .authored_router import AuthoredRouter, CapabilityStep, covers_request, tokens
from .hybrid_lib import make_router, route
from .prototype_router import Router, approved, mask

SCOPE = {"all", "each", "every", "both", "only", "except", "not", "never", "without"}


def main() -> None:
    """Route the feature cases locally and write one row per case."""
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("features", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    snapshot = args.snapshot
    gates = make_router(snapshot / "scenarios", snapshot / "index")
    authored = AuthoredRouter(snapshot / "scenarios")
    model = Router(snapshot / "scenarios")
    shape = {x.key: x for x in gates.steps}
    capabilities = {
        cap
        for s in gates.library.values()
        for step in s.steps
        if (cap := cast(CapabilityStep, step).capability)
    }
    rows = []
    cases = [case for feature in args.features for case in load_cases(feature)]

    if len({case.name for case in cases}) != len(cases):
        parser.error("case names must be unique")

    for case in cases:
        begin = perf_counter()
        request = case.request
        spans = rules_fuzzy.split(request)
        spans = spans or []
        supports = covers_request(request, spans) and spans
        first = None
        second = None

        if supports:
            pick, confidence = route(gates, spans)

            if (
                pick == "pass"
                and confidence >= 0.78
                and all(
                    gates._own_verb(
                        shape[cast(tuple[str, str], gates.pick(text).key)],
                        str(gates.parser.parse(text)["verb"]),
                    )
                    and not ({w.casefold() for w in tokens(text)} & SCOPE)
                    for text in spans
                )
            ):
                first = spans

            mapped = authored.route(request, spans)

            if mapped is None:
                guess = []

                for span, scores in zip(spans, model.ranks([mask(t) for t in spans]), strict=True):
                    literal = authored.intent(span)
                    label = approved(scores[0.25], 0.90, 0.05)

                    if literal or label:
                        guess.append(literal or f"{label} {span}")
                    else:
                        break

                if len(guess) == len(spans):
                    mapped = guess

            second = mapped

        if first and second:
            first_caps = [
                cast(
                    CapabilityStep,
                    gates.library[cast(tuple[str, str], gates.pick(i).key)[0]].step(
                        cast(tuple[str, str], gates.pick(i).key)[1]
                    ),
                ).capability
                for i in first
            ]
            agrees = len(first) == len(second) and all(
                c is not None and c.phrase in {m.phrase for m in capabilities if m.matches(i)}
                for c, i in zip(first_caps, second, strict=True)
            )

            if not agrees:
                first = second = None

        intents = second or first

        if not intents and supports:
            additional = []

            for span, scores in zip(spans, model.ranks([mask(t) for t in spans]), strict=True):
                label = approved(scores[0.25], 0.70, 0.02)
                candidate = gates.pick(span)

                if (
                    not label
                    or candidate.ask
                    or candidate.key is None
                    or {w.casefold() for w in tokens(span)} & SCOPE
                ):
                    break

                cap = cast(
                    CapabilityStep, gates.library[candidate.key[0]].step(candidate.key[1])
                ).capability

                if cap is None or cap.phrase != label:
                    break

                additional.append(f"{label} {span}")

            if len(additional) == len(spans):
                intents = additional

        rows.append(
            dict(
                case=case.name,
                request=request,
                path="fast" if intents else "abstain",
                matcher="flex" if first and not second else "plain",
                intents=intents or ["unresolved request " + request],
                elapsed_ms=(perf_counter() - begin) * 1000,
            )
        )

    write_json(
        args.output,
        dict(
            model="local consensus",
            failed=0,
            rows=rows,
            wall_seconds=0,
            modes={r["case"]: r["matcher"] for r in rows},
            splits={r["case"]: r["intents"] for r in rows},
        ),
    )
    print("local candidates", sum(r["path"] == "fast" for r in rows), "/", len(rows))


if __name__ == "__main__":
    main()
