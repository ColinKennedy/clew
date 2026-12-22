# rules_fuzzy notes

Same engine as `rules.py`; a normalisation layer gives each word a canonical form used only for decisions.
Output is always cut from the original text (typos kept, and never cut inside a word).
`rules_fuzzy_v1.py` is the earlier stdlib-only version with hand-written guard and verb lists; it is kept so both
can be compared (`report --set typo-dev`, `compare`).

Needs `wordfreq` and the clew package (it reads the scenario library). `lemminflect` is optional: without it only the
library's own verbs start an action (so "print ... and approve ..." does not split).
Run with `uv run --with wordfreq --with lemminflect ...`.

## Where each kind of word comes from (no hand-written domain words)
- Grammar (joiners, filler, take-backs, negations, hedges, prepositions, pronouns): the closed pack
  `spelling/lang_en.ENGLISH`. Slips in them are matched with the keyboard-aware edit distance of the spelling
  fixer, as single words ("snd", "thne") and as phrases ("no wat", "fro me", "real qick", "once thats dne", "id like").
- Domain words: the scenario library, read at run time (`spelling.fixer`). Spelling fixes go toward library words.
- "Already real English": wordfreq (Zipf), plus rare valid verbs from the lexicon ("rename"). A real word is never
  rewritten; only rarer-than-`phrase_slip_zipf` words may be a slip inside a grammar phrase.
- Identifiers: by shape (digits, underscore, capitals) and the app's data.
- "Does an action start here?": `spelling/lexicon.VerbLexicon`. A word is a verb if it is a library action verb (first
  verb of each step), else a lemminflect base verb whose "-ing" form is nearly as common as the word ("check", "print",
  "approve": strong). Noun-leaning verbs ("flag", "contact") and any verb the library uses as a noun ("note", "list",
  "monitor") are weak: they start an action only before a determiner, pronoun or (non-library) identifier.
  So "description and frame range" does not split, "and review it" does.

## Repairs that need a neighbour
- A joiner slip between an object and a verb ("sh0040 ten read", "list amd open"): a word that is one edit from
  and/then/also/next, right before a verb and right after something that is not a verb or preposition.
- A rare real word where a verb must start a clause ("and rad the notes" -> read): nearest verb, unless a library
  word is as near ("frae range" stays a noun phrase).
- Ambiguous spellings are decided by the role: verb at a clause start, joiner before a verb, filler at an edge,
  "not" before an identifier.
- A damaged joiner must be followed by a clause, else it is left alone ("then" vs "the").
- Run-together words: "openshot" (fixer) and "chooseproject" (verb + real word) are split for decisions only.
- Ambiguity guards return None: gibberish (many unknown words), a finished command followed by a verb with no
  separator, take-back markers in the middle of a run-on, hedges.

## Real-word slips (a typo that is another real word)
A real word is never rewritten on its own; it is repaired only where its context shows it does not fit:
- Next to a pronoun that needs a verb or a verb-taker, a word with no verb reading that is one slip from the phrase's word
  ("I men" -> "I mean", "Cold you please" -> "Could you please"; lemminflect says "men" and "cold" are not verbs).
- Where a "new command" reading would make the request ambiguous: a swap or neighbour-key slip of a preposition that is
  rarer than the preposition ("sh0040 form the shot list" -> "from"), so a command is not invented.
- A bare word that would be a clause on its own, is not a library verb and is a cheap slip of a library noun
  ("open the next shoot" -> "shot"): it stays part of the previous intent.

## Known limits
- A real-word typo outside those three contexts ("shoot" before an object, "form" with no id before it) is not repaired.
- Three damaged words in one joint ("znd read ... addx a ...") can still lose a split.
- Slower than v1 (about 3 ms clean, 10 ms heavy typos per request): the spelling candidates are computed per unknown word.
