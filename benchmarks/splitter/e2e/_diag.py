import sys

from benchmarks.splitter.e2e import pipeline
from benchmarks.splitter.e2e.matchers._core import get_core, parse_intent
from benchmarks.splitter.e2e.matchers.flex import Flex

core = get_core()
m = Flex(core)
pipe = pipeline.Pipeline("rules_fuzzy", m, "fixer")

for name in sys.argv[1:]:
    for c in pipeline.load_set(name):
        sc = pipeline.score_case(c, pipe.run(c.text))

        for k, o in enumerate(sc.outcomes):
            if o not in ("step_ok", "refuse_ok"):
                i = sc.out.intents[k]
                print(
                    f"{o:15s} {i.fixed!r:55s} "
                    f"verb={parse_intent(i.fixed).verb!r} -> {sc.answers[k]}"
                    f" ask={i.ask} gold={[a.split('/')[1] for a in c.accept[k]] or 'REFUSE'}"
                )
