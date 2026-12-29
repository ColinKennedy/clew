"""English language pack: every language-specific fact the fixer uses, kept apart from the logic.

Another language replaces this object (same fields). Nothing here is a domain word: only grammar
(joiners, filler, take-backs, negations, short function words), chat shorthand and the keyboard.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LanguagePack:
    """The word lists and edit limits of one language."""
    code: str  # wordfreq language code
    joiners: frozenset[str]
    filler: frozenset[str]
    takebacks: frozenset[str]
    negations: frozenset[str]
    function_words: frozenset[str]  # short words allowed as halves of a merged word
    shorthand: dict[str, str]  # chat shorthand -> word (checked before any "is it a word?" test)
    contractions: dict[str, str]  # apostrophe-less form -> contraction
    keyboard_rows: tuple[str, ...]
    real_word_zipf: float  # at or above: "already a real word" (wordfreq Zipf scale)
    candidate_zipf: float  # at or above: eligible as a replacement from common English
    short_word_max: int = 5  # words up to this long may differ by 1 edit, longer by 2
    min_fix_length: int = 3  # never rewrite words shorter than this
    margin: float = 0.5  # the best candidate must beat the next by more than this cost
    cost_neighbor: float = 0.6  # substituting a key next to the right one
    cost_swap: float = 0.3  # swapping two adjacent letters
    library_boost: float = (
        2.0  # added to the frequency of a library word (so it beats common English)
    )
    freq_weight: float = 0.2  # how much one Zipf point of frequency is worth in edit cost
    split_cost: float = 0.9  # a missing space beats any spelling fix that costs more than this
    split_slack: float = 0.25  # split words must be about as common as the spelling fix they beat
    phrase_slip_zipf: float = (
        5.0  # a typed word rarer than this may be a slip of a word of a grammar phrase ("fro me")
    )
    fragment_zipf: float = (
        4.0  # a piece rarer than this may be half of a word split by a stray space
    )
    swap_only_length: int = 3  # words this short are fixed only by a letter swap
    split_rival_cost: float = (
        1.5  # spelling fixes costing more than this do not compete with a split
    )
    split_half_zipf: float = 4.5  # both pieces of a merged word must be at least this common
    short_margin: float = 0.8  # the same margin for very short words
    rare_merge_zipf: float = (
        4.0  # a dictionary word rarer than this may still be two common words run together
    )
    rare_merge_gap: float = 2.5  # ... when both pieces are this much more common than it
    cost_double: float = 0.6  # a doubled key typed once or twice (sh040 for sh0040)
    # candidates within this edit cost of the best (and the same plain edit count) are tied
    tie_cost: float = 0.35
    tie_zipf_gap: float = (
        1.0  # a tie is broken by frequency only when one candidate is this much more common
    )
    id_margin: float = 0.3  # same, for the identifier near-match
    # an English verb counts only if its "-ing" form is at least this common (wordfreq Zipf)
    verb_form_zipf: float = 2.5
    verb_gap_strong: float = (
        1.0  # base form at most this much more common than its "-ing" form: clearly a verb
    )
    verb_gap_weak: float = (
        1.9  # ... noun-leaning verb: counts only before a determiner, pronoun or identifier
    )
    verb_prefixes: tuple[str, ...] = ("un", "re")
    # Closed-class grammar for the splitter (rules_fuzzy). Phrases are lowercase, space separated.
    determiners: frozenset[str] = frozenset()
    pronouns: frozenset[str] = frozenset()
    object_pronouns: frozenset[str] = frozenset()  # "play it read the notes": a finished command
    prepositions: frozenset[str] = (
        frozenset()
    )  # determiners, prepositions, conjunctions (not pronouns or auxiliaries)
    subjects: frozenset[str] = frozenset()
    function_all: frozenset[str] = (
        frozenset()
    )  # determiners, prepositions, conjunctions, pronouns, auxiliaries
    filler_phrases: tuple[str, ...] = ()  # trimmed from the edges of an intent
    joiner_phrases: tuple[str, ...] = ()  # separate intents, trimmed from the edges
    tail_phrases: tuple[str, ...] = ()  # also trimmed from the end of an intent
    replace_markers: tuple[str, ...] = ()  # "no wait X": X replaces the previous intent
    drop_markers: tuple[str, ...] = ()  # "scratch that": drops the previous intent
    negation_phrases: tuple[str, ...] = ()  # "don't X" retracts instead of adding an intent
    hedge_words: frozenset[str] = frozenset()  # "or", "maybe": the request is unclear
    hedge_phrases: tuple[str, ...] = ()
    vague_verbs: frozenset[str] = frozenset()  # "make it better": too vague to act on
    vague_rest: frozenset[str] = frozenset()
    particles: frozenset[str] = (
        frozenset()
    )  # "bring UP", "kick OFF", "look AT": a verb's particle (phrasal verbs)
    light_verbs: frozenset[str] = (
        frozenset()
    )  # "take a look at": the noun after the article carries the meaning
    question_words: frozenset[str] = (
        frozenset()
    )  # a request that starts with one is a question: it only looks
    request_prefixes: tuple[
        str, ...
    ] = ()  # "can I see ...", "let me read ...": polite frames before the verb
    demonstratives: frozenset[str] = (
        frozenset()
    )  # "for this shot": a trailing scope phrase, not part of the object
    grammar: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        """Derive `grammar` from the other word sets."""
        object.__setattr__(
            self,
            "grammar",
            self.joiners | self.filler | self.takebacks | self.negations | self.function_words,
        )

    def max_edits(self, length: int) -> int:
        """Allowed edit distance for a word of this length."""
        return 1 if length <= self.short_word_max else 2


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Stays here because it needs LanguagePack and _words at import.
ENGLISH = LanguagePack(  # colint: ignore[STY-004]
    code="en",
    joiners=_words("and then next also after that once done when that's thats"),
    filler=_words(
        "please can you could would um uh ok okay so i i'd "
        "i'll want like go ahead let's lets real quick for me"
    ),
    takebacks=_words("actually scratch forget never mind no wait sorry mean instead"),
    negations=_words("not don't dont doesn't never no"),
    function_words=_words(
        "a i an the to of in on at it is as be do go so no we he me my or up if by us"
    ),
    shorthand={
        "plz": "please",
        "pls": "please",
        "u": "you",
        "ur": "your",
        "b4": "before",
        "w/": "with",
        "cud": "could",
        "wud": "would",
        "thx": "thanks",
        "nxt": "next",
    },
    contractions={
        "dont": "don't",
        "doesnt": "doesn't",
        "didnt": "didn't",
        "isnt": "isn't",
        "thats": "that's",
        "whats": "what's",
        "cant": "can't",
        "wasnt": "wasn't",
        "couldnt": "couldn't",
        "wouldnt": "wouldn't",
        "shouldnt": "shouldn't",
        "arent": "aren't",
        "hasnt": "hasn't",
        "havent": "haven't",
    },
    keyboard_rows=("qwertyuiop", "asdfghjkl", "zxcvbnm"),
    real_word_zipf=3.3,
    candidate_zipf=3.5,
    determiners=_words("the a an this that these those my its his her their our your"),
    pronouns=_words("it them him her me us this that these those"),
    object_pronouns=_words("it them"),
    prepositions=_words(
        "the a an its his her their my our your this that these "
        "those with for to of in on at from by as which who "
        "whose where when while because since if unless "
        "until after before about into onto over under per via"
    ),
    subjects=_words("i we they he she it which who that you"),
    function_all=_words(
        "the a an its his her their my our your this that these "
        "those with for to of in on at from by as which who "
        "whose where when while because since if unless until "
        "after before about into onto over under per via "
        "is are was were be been am it them they we you he she "
        "me him us what why how there here than then so but "
        "or nor not no yes can could would should will shall "
        "may might must do does did has have had i and also "
        "just never let lets let's want like don't dont"
    ),
    filler_phrases=(
        "i want you to",
        "i'd like you to",
        "i'd like to",
        "i would like you to",
        "i would like to",
        "go ahead and",
        "could you please",
        "can you please",
        "would you please",
        "can you",
        "could you",
        "would you",
        "will you",
        "please",
        "um",
        "uh",
        "umm",
        "uhh",
        "er",
        "ok",
        "okay",
        "so",
        "let's",
        "lets",
        "real quick",
        "quickly",
        "for me",
        "hey",
        "well",
        "thanks",
        "thank you",
    ),
    joiner_phrases=(
        "and then",
        "and also",
        "then",
        "after that",
        "afterwards",
        "afterward",
        "next",
        "also",
        "and",
        "once that's done",
        "when that's done",
        "once that is done",
        "when that is done",
        "once done",
        "but",
    ),
    tail_phrases=(
        "please",
        "for me",
        "real quick",
        "um",
        "uh",
        "instead",
        "then",
        "and",
        "also",
        "next",
        "quickly",
        "ok",
        "okay",
        "thanks",
        "thank you",
    ),
    replace_markers=(
        "no wait",
        "sorry",
        "i mean",
        "or rather",
        "actually",
        "wait",
        "oops",
        "rather",
    ),
    drop_markers=(
        "scratch that",
        "forget that",
        "never mind that",
        "never mind",
        "disregard that",
        "ignore that",
        "forget it",
    ),
    negation_phrases=("don't", "dont", "do not", "never", "stop"),
    hedge_words=_words(
        "or either maybe perhaps whichever whatever whenever "
        "something anything somehow somewhere unsure random "
        "randomly usual decide different better best"
    ),
    hedge_phrases=(
        "you know",
        "not sure",
        "no idea",
        "i guess",
        "i think",
        "probably",
        "the thing",
        "that one",
        "last time",
        "from before",
        "as before",
        "same as",
        "kind of",
        "sort of",
    ),
    vague_verbs=_words("make fix do improve change update handle adjust tweak"),
    vague_rest=_words("it that this them again better more up out stuff things"),
    particles=_words("up down off on out in over back away at to into onto through"),
    light_verbs=_words("take have give get"),
    question_words=_words("what what's whats which how who whom where when whose"),
    request_prefixes=("can i", "could i", "may i", "let me", "let us", "how do i", "how can i"),
    demonstratives=_words("this that these those"),
)
