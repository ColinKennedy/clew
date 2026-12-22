# How to read the reserved labels

This study uses the archived splitter outputs themselves as requests. ClewKit
did not call a model. The source is an old mixed evaluation cache, including
typos, unsupported instructions, paraphrases and some deliberately broken text.
This is a check on different strings, not an independent sample of customers.

The extraction in `reserved.py` was fixed in `1a62e73`. The same study author
then labelled the 201 outputs without running the candidate on them. The
third column is an exact copy for review. The second column gives accepted
step references or `stop`. A vertical bar separates equally valid steps.
No output was dropped. Do not use the labels, file or cache in the matcher.

- Treat a clear instruction to read or play as referring to the current
  selection unless another one is specified. Task status commands refer to
  the current task when unnamed. Accept recognizable errors in ordinary
  words if the remaining meaning is clear.
- Keep exact records scoped to the reference ORBIT project and its current
  shot sh0040. Accept an exact shot in that project. Stop on an absent
  project, unknown ID, task in another shot, conflicting targets, unsupported
  controls and requests for a position or version the scenario cannot address.
- A single requested outcome can require a prerequisite. As in the archive
  text score, grade the requested step, not the prerequisite. The text test
  does not establish that the steps could run or the data is correct.
- Stop on conflicting or unreadable extra instructions, nonsensical or
  unresolvable targets, retractions and missing note bodies. Preserve
  misspellings inside an explicitly supplied note topic.
- An exact ID can still be a user's typo. No implementation can infer that
  reliably from the ID alone. Report the results with and without the
  records experiment, and check whether gains come from genuinely new verbs.
  These labels reflect the visible strings, not a reconstruction of the
  intent before an earlier model or typo generator changed it.
