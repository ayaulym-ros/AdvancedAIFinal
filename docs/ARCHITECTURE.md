# Architecture and design decisions

This document explains how the system works and why it was built this way. Each section answers a question you may get in the defence.

## 1. The five configurations

All five answer the same questions about the same images. They are defined in one table, `vra/systems.py`.

| Config | Who chooses the tools | Planner sees | Verifier |
|---|---|---|---|
| A. Standalone VLM | nobody, no tools | – | no |
| B. Fixed pipeline | the code, always in the same order | – (one VLM call gets all outputs) | no |
| C. Agent, no verifier | the VLM | everything found so far | no |
| D. Full agent | the VLM | everything found so far | yes |
| E. Agent, no memory | the VLM | only the latest tool result | yes |

Which comparison answers which question:

- **A and B:** do tools help if they are used blindly?
- **B and C:** does choosing the tools per question help?
- **C and D:** does self-verification help?
- **D and E:** does memory help?

## 2. Why the comparison is fair

- **Same model.** One `VLMBackend` object with the same weights, precision and greedy decoding.
- **Same tools.** One `ToolRegistry` with the same thresholds, read from one YAML file.
- **Same wording.** The answer rules are one text (`ANSWER_RULES` in `vra/agent/prompts.py`). A's only prompt is `FINAL_ANSWER`. B's only prompt, `FINAL_ANSWER_WITH_EVIDENCE`, is the same text with the tool results inserted and the question repeated after them; the agents use it when they run out of steps. The warning about tool mistakes is the same sentence in B, C, D and E.
- **Same scoring.** One normaliser, `vra/data/normalize.py`.
- **Same conditions.** Models are loaded and run once before the clock starts.

C, D and E are the same class with two switches (`use_memory`, `use_verifier`), so a difference between them can only come from those switches.

Two differences remain, and both are part of what is being compared: the agents have a planner prompt that A and B do not need, and B never uses `crop`, because deciding what to zoom in on is a decision and B makes none.

## 3. How the planner chooses tools

The planner is the VLM itself (`vra/agent/planner.py`). At each step it gets the image, the question, the list of tools, the memory and the number of steps left. It replies with one JSON object: either a tool call or an answer.

The tool list in the prompt is generated from the registry. To add a tool, you write one class and register it.

The prompt also gives general advice, for example "left/right: detect both objects, then spatial". This is **advice, not code**: nothing forces the model to follow it, and the tool paths in the logs show that it often does something else. An earlier prompt without this advice made the 7B model answer most questions without any tool. Say this openly if you are asked how autonomous the agent is.

Every row of the results has a `tool_path`, and the summary table has `distinct_tool_paths`. Together they show that the agent is not a fixed pipeline. B also has several distinct paths, but only because it repeats a step once per object; its order never changes.

**Bad replies.** Small models often produce imperfect JSON. The parser (`vra/agent/parsing.py`) accepts code fences, extra text, trailing commas and Python-style quotes, and two harmless slips (the tool name in `action`, the arguments outside `args`). If that fails, the model is asked once more and shown the error. If it fails again, it must answer in plain text. Every failure is logged in the trace.

## 4. How memory is stored

`WorkingMemory` (`vra/agent/memory.py`) is a plain Python dataclass. There is no database, nothing is learned, and nothing is kept between questions. It holds:

- every tool call with its arguments, output and runtime;
- **objects**: boxes from different calls that overlap by more than 70% (IoU) are merged into one object, so its label and depth end up on one line;
- relations, evidence (which tool calls support which answer), contradictions, verification results and revisions;
- a chronological trace for the analysis and the demo, which the VLM never sees.

`to_prompt_str()` turns this into a short text for the VLM.

**How config E hides memory.** For E, the same text is rebuilt from the last tool call alone, so nothing older can leak into it. The last verifier message stays visible only while it is the most recent event; otherwise E could not react to it at all, and the test would be about the verifier instead of memory. That message can mention an older result. The verifier itself still reads the full memory in E, because the experiment should change one thing only.

## 5. How the verifier finds unsupported answers

It works in two stages (`vra/agent/verifier.py`).

**Stage 1, rules.** Three checks in plain Python compare the answer with the tool outputs:

1. **Count.** For "How many red cubes are there?" the answer must equal the tool's count. For "How many cubes are left of the ball?" the count of all cubes is only an upper limit. Questions with "or" are skipped.
2. **Missing object.** If the object was searched for and nothing was found, the answer must be "no such object" (or "no" for "Is there a …?").
3. **Relations.** If the draft says that A is left of B, or in front of B, the boxes and depths must agree.

If a rule does not clearly apply, it says nothing.

**Stage 2, self-check.** Only if no rule objects, the VLM is shown the evidence and the draft, and asked for a reason and a verdict. The reason comes *before* the verdict. In the opposite order, the model often rejected an answer and then gave a reason that supported it. If the verdict cannot be read, the answer is kept.

**After a rejection**, the reason is written to memory as a contradiction, and the planner gets another step. The first draft (`initial_answer`) and the final answer are stored separately. This gives the error recovery rate (wrong, then right) and its opposite, the harm rate (right, then wrong). Report both: a verifier can also do damage.

## 6. What prevents infinite loops

The loop is `for iteration in range(1, max_iter + 1)`, so it ends after 5 steps whatever the model says. Tool calls, answers and revisions all use up steps. After the last step one plain-text answer is forced.

It can also stop earlier, because repeating a step with greedy decoding wastes time:

- A tool call whose result the planner can already see is refused. A second refusal ends the loop.
- If the planner repeats a rejected answer without new evidence, the loop ends.
- If the planner gives two unreadable replies in a row, the loop ends.

Worst case for D and E: 5 steps × (2 planner calls + 2 verifier calls) + 1 forced answer = 21 VLM calls. The second call of each pair only happens after unreadable JSON.

## 7. Tools

| Tool | Method | Output |
|---|---|---|
| `detect(query)` | Grounding DINO tiny proposes boxes (for the query and for "object"), then the VLM confirms each one against the query (full image with the box drawn in red + enlarged close-up, yes/no). Switch: `detection.verify_with_vlm` | label, box, score |
| `count(query)` | number of `detect` results | count, boxes |
| `depth(bboxes)` | Depth Anything V2 Small, median inside each box | 0 to 1 per box, **higher = closer** |
| `crop(bbox)` | cut-out with padding, small regions enlarged to 224 px | an extra image for the VLM |
| `spatial(a, b)` | comparison of box centres, no model | left_of / right_of, above / below |

Depth values are relative. They can be compared within one image, but not between images, and they are not metres.

If the planner passes bad arguments, the tool returns an error message and the planner can correct itself. Real failures, such as running out of GPU memory, stop the question. The runner logs them and continues with the next one.

## 8. Data

- A question gets its category from its CLEVR program, with the first matching rule: ends in `count` → counting; front/behind → depth; left/right → spatial; ends in a `query_*` step → attribute. A counting question that contains "behind" is therefore *counting*.
- There is at most one question per image, because the bootstrap and McNemar's test assume independent questions.
- **False-premise questions** take a real object and change one attribute until no object in the scene matches. These near misses are harder than random descriptions.
- The **dev set** uses other images. Prompts and thresholds were only tried on the dev set. Do the same if you change them, or the test results will be too optimistic.

## 9. Metrics

- **Accuracy** with a 95% percentile bootstrap interval (10,000 resamples). "None" is accepted when the true count is 0.
- **Hallucination rate:** false-premise questions where the system describes the missing object. A bare "yes" or "no" is wrong, but it is not counted as a hallucination.
- **False abstention rate:** real questions answered with "no such object". Without it, a system that always abstains would look perfect on hallucination.
- **McNemar's test** is the right test here because all configs answer the same questions. Use `p_holm`, which corrects for making 10 comparisons.
- **GPU time** is the time spent in model calls, not a utilisation measurement.

With 50 questions per category, the interval is roughly ±10 to 14 points, so small differences within one category are not reliable.

## 10. Known limitations

1. **Grounding DINO alone ignores attributes; the VLM check fixes most of it.** Measured on CLEVR images outside the test set:
   - The query "object" gave the exact number of objects in 23 of 24 images.
   - A shape query ("cube") gave the exact count in only 10 of 72 cases, and queries for an absent shape or colour never returned an empty result (0 of 32). Higher thresholds, requiring every word to match, and `grounding-dino-base` did not help.
   - **Fix (`detection.verify_with_vlm: true`):** Grounding DINO only proposes candidates and the VLM confirms each box. On 160 queries over 20 dev images, exact counts rose from 39 to 134, and all 28 queries for absent objects returned zero. Size words (small/large) remain the weakest.
   - Cost: one short VLM call per candidate box (CLEVR scenes have 3 to 10 objects); results are cached per image and query. These calls are counted in the VLM usage of the question.
   - The first full run on the test set used the raw detector (`verify_with_vlm: false`); keep those results as the "raw tools" version.
2. **Verifier and answerer are the same model,** so they share blind spots. On 30 dev questions (run during development, before the last parser fix), the first verdict rejected 7 drafts, and 5 of those were correct. This sample is too small for a conclusion, but look at it in your own results.
3. **Left/right is measured in the image, while CLEVR defines it in 3D.** They agree for 99.4% of the object pairs in the val set. For front/behind, the estimated depth agreed with the scene graph for 96% of the pairs in the 24 images, using approximate boxes.
4. **The question parser is a word list.** It classified the question type correctly for all of the roughly 50,000 CLEVR questions tested. Other kinds of questions are less certain.
5. **Attributes in memory are what the detector was asked for,** confirmed by the same VLM that answers. The check is therefore not independent of the answerer.
6. **Greedy decoding is not a guarantee of identical results** on other GPUs or library versions. The runner stores the versions next to the results.
7. **Only CLEVR is evaluated.** The images are synthetic and the answers come from a small list. The demo accepts any image, but its quality on photos was not measured.
