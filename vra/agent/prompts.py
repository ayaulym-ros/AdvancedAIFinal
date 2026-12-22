"""Every prompt in the project.

SYSTEM and the answer rules are used by all configurations. FINAL_ANSWER is the only prompt of
A and B, and the one the agents (C, D, E) use when they run out of steps. This sharing is what
makes the comparison fair: the configurations differ in control flow, not in wording.
"""
from __future__ import annotations

SYSTEM = "You are a careful assistant that answers questions about images."

ANSWER_RULES = """Rules for the final answer:
- Yes/no question: answer "yes" or "no".
- Counting question: answer with a number in digits, e.g. "3" or "0".
- Any other question: answer with one or two words.
- If the question asks about an object that is not in the image, answer "no such object"."""

# Config A: no tool results.
FINAL_ANSWER = """Question: {question}

{answer_rules}

Reply with the final answer only, without any explanation."""

# B, C, D, E. The question is repeated AFTER the tool results: with only a long evidence block
# after it, the 7B model often answered the tool output instead of the question (e.g. "2" to
# "What shape is ...?"). Apart from the evidence, the wording is the same as FINAL_ANSWER.
FINAL_ANSWER_WITH_EVIDENCE = """Question: {question}

{evidence}Question: {question}

{answer_rules}

Reply with the final answer only, without any explanation."""

# Shown to every configuration that uses tools (B, C, D, E). The weakness it describes was measured:
# see "Known limitations" in docs/ARCHITECTURE.md.
TOOL_CAUTION = (
    "Tool results can contain mistakes. Each detected box was checked against the query, but size "
    "words (small, large) are the least reliable; if the image clearly disagrees, trust the image."
)

# Used by detect to confirm one candidate box (see vra/tools/detect.py). It shows two images: the
# full image with the box drawn in red, and an enlarged close-up of the box.
ATTRIBUTE_CHECK = (
    "The second image is a close-up of the object in the red box of the first image. "
    "Is that object a {query}? Answer yes or no."
)

EVIDENCE_SECTION = f"""Tool results:
{{memory}}

{TOOL_CAUTION}
If the tool results show that no object matches the description in the question, the answer is
"no such object".

"""

PLANNER = """You answer a question about the first image step by step, using tools.

Question: {question}

Available tools:
{tools}

What you know so far:
{memory}

Steps left, including this one: {steps_left}

Decide the single next step.
- Do not answer from a first impression. First collect tool evidence about the objects in the question.
- Choose the tools THIS question needs, and no others. An attribute of one object: detect it, then
  crop it to look closely. A number of objects: count. Left/right: detect both objects, then spatial.
  Front/behind: detect both objects, then depth. Combine them if the question has several parts.
- Take bboxes from earlier tool results. Never invent them.
- Do not repeat a call whose result you already have.
- {caution}
- If the verifier found a problem, collect NEW evidence or change the answer.
- When the evidence is sufficient, use "answer".

{answer_rules}

Reply with ONE JSON object and nothing else, in one of these two forms:
{{"thought": "<short reasoning>", "action": "call_tool", "tool": "<tool name>", "args": {{...}}}}
{{"thought": "<short reasoning>", "action": "answer", "answer": "<final answer>", "evidence": [<numbers of the supporting tool calls>]}}"""

VERIFIER = """Check whether a draft answer to a question about the first image is supported.

Question: {question}
Draft answer: {answer}

Evidence collected with tools:
{memory}

{caution}

{answer_rules}

Given this evidence and the image, is the draft answer supported?
- It is supported if the image and the evidence agree with it, even if the evidence is incomplete.
- "no such object" is supported if no object in the image matches the description in the question.
- It is not supported if you can name a concrete mistake in it.
Reply with ONE JSON object and nothing else. Give the reason first, then the verdict that follows from it:
{{"reason": "<short reason>", "supported": true or false, "suggested_tool": "<one of: {tool_names}, or null>"}}"""

RETRY_SUFFIX = """

Your previous reply could not be used: {error}
Reply again with ONE valid JSON object and nothing else."""


def answer_rules(vocabulary_hint: str = "") -> str:
    """`vocabulary_hint` comes from the config. For CLEVR it lists the allowed attribute words, so
    that we measure reasoning and not whether the model says "plastic" instead of "rubber"."""
    return ANSWER_RULES + (f"\n- {vocabulary_hint}" if vocabulary_hint else "")


def final_answer_prompt(question: str, rules: str, memory: str | None = None) -> str:
    """Without `memory` this is the prompt of the standalone VLM (config A)."""
    if memory is None:
        return FINAL_ANSWER.format(question=question, answer_rules=rules)
    return FINAL_ANSWER_WITH_EVIDENCE.format(
        question=question, evidence=EVIDENCE_SECTION.format(memory=memory), answer_rules=rules)
