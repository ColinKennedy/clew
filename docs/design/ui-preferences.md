# Ranked UI preferences

The same task can have usable routes through chat and through standalone
widgets. Keyword and meaning matches measure whether the route serves the
task. UI continuity measures how much the current screen would need to
change. Both can favor a route that asks the user to work in a surface they
want to avoid. A request-level preference lets the user choose how they
interact, including after they see a proposal or change screens during execution.

The host owns the mapping from authored widget IDs to surface names.
the host can derive it from its existing chat and panel registry. ClewKit
reads the widget ID from the existing action and look targets. An element
suffix identifies a control inside that widget. A visible widget or a
layout change alone gives no evidence that the user interacts with it.
If a target can render in either surface under the same ID, the host can
leave that ID unmapped. A newly authored step can use a distinct target when
its destination needs to be explicit.

The agent sends a ranked list of the host's names. With two choices, the
first receives 1 and the second receives 0.5. In general, the choice at
one-based position *r* in a list of *n* receives *(n − r + 1) / n*. A
target outside the list receives zero. Both action and look targets count,
so a step with one preferred target and one unlisted target scores 0.5.
Steps without targets score zero. A candidate averages the scores of the
steps it includes.

During retrieval, relevance thresholds decide which candidates qualify.
The preference score helps order qualifying candidates before the shortlist
limit. During path scoring, ClewKit recalculates it over the actual steps
in the candidate, including any curated prerequisites it inserted. It adds
`ui_preference` to the active ranking categories only when there is a
non-empty list, with a default relative weight of 0.25. Hosts can tune that
weight in their ranking config or through `configure_ranking`. Zero removes
its influence from retrieval and from the route score. It uses the same
combining method as the other categories. The ranking trace records the
ordered list and each candidate's preference score. Pins and explicit
rejections still rule out invalid steps.

A replacement list reopens unfinished route choices from the current
screen. An empty list clears the preference and restores the usual
categories. Completed work and explicit rejections carry forward.

The route score uses the installed scenario targets in memory. The host
mapping and request list require no scenario or index format changes.
The bundled index stays fixed at runtime. An alternative curated route
becomes searchable when a package build ships it with its index entries.
For intent gaps, the host can use the same list to choose a destination
for generated UI. An exclusive surface requirement would need enforcement
for both curated and generated actions. The ranked list expresses a
preference.
