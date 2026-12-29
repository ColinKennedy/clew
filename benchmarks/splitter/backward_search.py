"""Measure prerequisite search with a known destination and host-resolved facts."""

from statistics import median, quantiles
from time import perf_counter_ns

from clew.config import RankingConfig
from clew.model import Fact, Scenario, Screen, Step
from clew.ranking import Library, curated_fill, missing_facts


def scaling() -> None:
    """Vary unrelated facts separately from competing producers at every level."""
    for depth in (1, 2, 3):
        for unrelated, width in ((0, 1), (1000, 1), (1000, 4), (1000, 10)):
            facts = [frozenset({Fact.of(f"level{i}")}) for i in range(depth)]
            steps = [
                Step(
                    f"make-{i}-{j}",
                    requires=facts[i - 1] if i else frozenset(),
                    results_in=facts[i],
                )
                for i in range(depth)
                for j in range(width)
            ]
            steps.extend(
                Step(f"other-{i}", results_in=frozenset({Fact.of(f"other{i}")}))
                for i in range(unrelated)
            )
            lib = Library({"scale": Scenario("Scale", tuple(steps))})
            samples = []

            for _ in range(100):
                start = perf_counter_ns()
                chain = curated_fill(
                    lib, facts[-1], frozenset(), Screen(), (), depth=depth, content_facts=()
                )
                samples.append((perf_counter_ns() - start) / 1000)

                if chain != [("scale", f"make-{i}-0") for i in range(depth)]:
                    raise RuntimeError(f"Expected a chain of {depth} steps, got {chain!r}.")

            visited = sum(width**i for i in range(1, depth + 1))
            print(
                depth,
                unrelated,
                width,
                visited,
                round(median(samples), 1),
                round(quantiles(samples, n=10)[8], 1),
            )


def main() -> None:
    """Run the backward search examples, then the scaling measurement."""
    config = RankingConfig()
    shot = Fact.of("selected", shot="sh0040")
    latest = Fact.of("selected", shot="sh0040", version="v003")
    older = Fact.of("selected", shot="sh0040", version="v002")
    other = Fact.of("selected", shot="sh0030", version="v003")
    open_shot = Step("open-shot", results_in=frozenset({shot}))
    select = Step("select-latest", requires=frozenset({shot}), results_in=frozenset({latest}))
    notes = Step("read-notes", requires=frozenset({latest}))
    library = Library({"review": Scenario("Review", (open_shot, select, notes))})
    screen = Screen()

    def search(facts: frozenset[Fact]) -> list[str]:
        needed = missing_facts(notes.requires, facts)
        chain = curated_fill(
            library,
            needed,
            facts,
            screen,
            (),
            depth=config.max_fill_depth,
            content_facts=config.pin_content_facts,
        )

        if chain is None:
            raise AssertionError("No path to the requested version")

        return [step_id for _, step_id in chain] + [notes.id]

    for label, state, expected in (
        ("nothing selected", (), ["open-shot", "select-latest", "read-notes"]),
        ("other shot", (other,), ["open-shot", "select-latest", "read-notes"]),
        ("right shot", (shot,), ["select-latest", "read-notes"]),
        ("older version", (shot, older), ["select-latest", "read-notes"]),
        ("latest selected", (shot, latest), ["read-notes"]),
    ):
        facts = frozenset(state)
        actual = search(facts)

        if actual != expected:
            raise RuntimeError(f"{label}: expected {expected!r}, got {actual!r}.")

        samples = []

        for _ in range(1000):
            start = perf_counter_ns()
            search(facts)
            samples.append((perf_counter_ns() - start) / 1000)

        p90 = quantiles(samples, n=10)[8]
        print(f"{label}: median {median(samples):.1f} us, p90 {p90:.1f} us, {actual}")

    scaling()


if __name__ == "__main__":
    main()
