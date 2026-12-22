# spacy_pos notes

Tagger decides (one question, `_starts_verb_clause`): after a weak joiner (and, next, also) does a new
imperative clause start? The tail (up to the next joiner) is parsed with three prefixes ("Please ", "Now ",
"You must "); the first word must be tagged VB/VBP in at least 2 of 3 and the tail needs 2+ words. The prefixes
work around the small model calling a bare sentence-initial "Open"/"Play" an adjective/noun. The same test marks
a correction as verbless (swap the identifier/status into the previous intent).

Rules decide: list markers, `, ; . ! ?` cuts, strong joiners (then, after that, once/when that's done) always
split, edge filler/joiner trimming, retraction words (actually, no wait, I mean, sorry, scratch/forget/never mind,
don't X ... Y), hedge words and contrast ("or", "but", "maybe", "something", "that one") giving None, 3+ retraction
markers giving None.

Known weak spots: "and archive project X" (model tags "archive" as adjective), "and review status" (ambiguous
verb/noun), a one-word clause after "and" ("play it and stop").
