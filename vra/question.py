"""Very small question parser (regex and word lists, no model).

Used by the fixed pipeline (what should be detected?) and by the verifier (which object is
the question about?). It targets CLEVR-style English, but degrades gracefully on others.
"""
from __future__ import annotations

import re
from typing import Literal

from vra.data.normalize import canonical_word

QuestionType = Literal["count", "yesno", "query"]

# Words that cannot be part of an object description. Everything between two of them is
# treated as one object phrase: "What color is the [large metal cylinder]?"
_STOPWORDS = set("""
a an the this that these those it its they them their there here what which who whose whom where when
why how is are was were be been being do does did has have had having can could will would should may
of in on at to from by with as than for into onto near next and or both either neither but not no nor
if so also same different other another else any anything some something all each every many much
more less fewer greater most least number amount equal color colour size shape material made make
left right front behind back side above below under over between top bottom middle closer closest
farther farthest nearest visible present image picture photo scene show shown see seen tell me
please you i we describe name type kind color's out about only just
""".split())

GENERIC_NOUNS = {"object", "objects", "thing", "things", "item", "items"}

# Words that make a counting question more than "count every X", so that the raw number of
# detections is only an upper bound on the answer.
_RESTRICTING_WORDS = re.compile(
    r"\b(left|right|front|behind|same|other|another|above|below|between|next|near|closer|than)\b"
)


def question_type(question: str) -> QuestionType:
    q = question.lower()
    if re.search(r"\bhow many\b|\b(?:what|which) (?:is the )?number\b|\bcount\b", q):
        # "Are there fewer cubes than ...?" style questions never contain "how many".
        return "count"
    last_clause = re.split(r"[;,]", q)[-1].strip()  # "There is a cube; is it red?"
    if re.match(r"(is|are|was|were|do|does|did|has|have|can|could)\b", last_clause):
        return "yesno"
    return "query"


def object_phrases(question: str) -> list[str]:
    """Object descriptions in order of appearance, without duplicates."""
    phrases: list[str] = []
    current: list[str] = []
    for token in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*|[^\w\s]", question.lower()) + ["."]:
        if token in _STOPWORDS or not token[0].isalnum():
            if current and " ".join(current) not in phrases:
                phrases.append(" ".join(current))
            current = []
        else:
            current.append(token)
    return phrases


def content_tokens(phrase: str) -> frozenset[str]:
    """Canonical, order-free form used to compare descriptions.

    'big shiny blocks' -> {large, metal, cube}. Generic nouns carry no information and are
    dropped, so 'red thing' -> {red}.
    """
    words = re.findall(r"[a-z0-9]+", phrase.lower())
    return frozenset(
        canonical_word(w) for w in words if w not in GENERIC_NOUNS and w not in _STOPWORDS
    )


def is_plain_count(question: str) -> bool:
    """True for "How many red cubes are there?", where answer = number of detections."""
    return (
        question_type(question) == "count"
        and not _RESTRICTING_WORDS.search(question.lower())
        and len(object_phrases(question)) == 1
    )
