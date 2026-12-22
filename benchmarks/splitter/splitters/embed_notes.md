# embed splitter notes

Model: BAAI/bge-small-en-v1.5 (fastembed, the model clewkit's index uses), threads=1, one text per call,
anchor vectors cached at import, per-text memoized. Loaded offline from the temp-dir cache; if it can't load,
`SKIP_REASON` is set.

Rules propose cuts: `, ; . ! ?`, newlines, list markers, then/next/also/after that/once that's done,
retraction words. Embeddings decide: (1) a bare "and" is a cut only if the right side (or its first two
words) is closer to action anchors than to object anchors; (2) vague pieces (nearest vague anchor,
margin 0.05) make the result None; (3) verbless-correction check (secondary to an id/status rule).

Dev (168 cases): embeddings on 100.0% exact; `split_rules_only` (cut on every "and") 93.5%
(t0 96.2, t1 94.6, t2 90.0, t3 92.7, t4 95.0). All 10 rules-only misses are "and" joining objects
("description and frame range", "lighting and framing", "notes and status") plus "Fix it".
Speed: p50 0.25 ms warm, ~30-50 ms for an unseen text (one model call per "and" candidate).
Risk: anchors cover this app's vocabulary; an unknown verb on the right of "and" may be judged an object.
