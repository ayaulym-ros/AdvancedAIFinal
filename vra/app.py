"""Gradio demo: upload an image, ask a question, and follow the reasoning step by step.

    python -m vra.app            # then open http://127.0.0.1:7860
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw

from vra.agent.memory import WorkingMemory
from vra.config import DEFAULT_CONFIG, load_config, set_seed
from vra.result import RunResult, load_image
from vra.systems import CONFIG_NAMES, build_system
from vra.tools.registry import build_registry
from vra.vlm.base import build_backend

BOX_COLOR = "#f47230"


def draw_boxes(image: Image.Image, boxes: list[tuple[list[float], str]]) -> Image.Image:
    out = image.copy()
    draw = ImageDraw.Draw(out)
    for box, label in boxes:
        draw.rectangle(box, outline=BOX_COLOR, width=2)
        x, y = box[0], max(0, box[1] - 12)
        draw.rectangle(draw.textbbox((x, y), label), fill=BOX_COLOR)
        draw.text((x, y), label, fill="black")
    return out


def tool_pictures(image: Image.Image, event: dict) -> list[tuple[Image.Image, str]]:
    """Pictures illustrating one tool call: boxes, depth map or crop."""
    out, name = event["output"], f"t{event['id']} {event['tool']}"
    if "error" in out:
        return []
    if event["tool"] == "detect":
        boxes = [(d["bbox"], f"{d['label']} {d['score']:.2f}") for d in out["detections"]]
        return [(draw_boxes(image, boxes), f"{name}: {out['query']}")]
    if event["tool"] == "count":
        boxes = [(b, str(i)) for i, b in enumerate(out["boxes"], 1)]
        return [(draw_boxes(image, boxes), f"{name}: {out['query']} = {out['count']}")]
    if event["tool"] == "depth":
        boxes = [(d["bbox"], f"{d['depth']:.2f}") for d in out["depths"]]
        pictures = [(draw_boxes(image, boxes), f"{name} (higher = closer)")]
        if "map_path" in out:
            pictures.append((Image.open(out["map_path"]).convert("RGB"), f"{name}: map, bright = closer"))
        return pictures
    if event["tool"] == "spatial":
        return [(draw_boxes(image, [(out["bbox_a"], "A"), (out["bbox_b"], "B")]), name)]
    if event["tool"] == "crop":
        return [(Image.open(out["crop_path"]).convert("RGB"), name)]
    return []


def describe_event(event: dict) -> str:
    kind = event["event"]
    if kind == "thought":
        return f"**Step {event['iteration']}, planner:** {event['text']}"
    if kind == "tool_call":
        out = {k: v for k, v in event["output"].items() if not k.endswith("_path")}
        return (f"**Tool t{event['id']}:** `{event['tool']}({json.dumps(event['args'])})`\n"
                f"```json\n{json.dumps(out)}\n```")
    if kind == "draft_answer":
        return f"**Draft answer:** {event['answer']} (evidence: {event['evidence'] or 'none cited'})"
    if kind == "verification":
        verdict = "supported" if event["supported"] else "NOT supported"
        return f"**Verifier ({event['source']}):** {verdict}. {event['reason']}"
    if kind == "revision":
        return f"**Revision:** \"{event['rejected_answer']}\" goes back to the planner."
    if kind == "stuck":
        return f"**Stopped early:** {event['reason']}."
    if kind == "forced_answer":
        return "**No step left or stopped early:** the VLM must answer now."
    if kind == "parse_failure":
        return f"**Unreadable {event['who']} reply** ({event['error']}): `{event['reply'][:200]}`"
    return f"**Final answer:** {event['answer']}"


def render(image: Image.Image, result: RunResult) -> tuple[str, str, list, dict]:
    """(answer, step-by-step Markdown, pictures, memory). No Gradio code here, so it is testable."""
    memory: WorkingMemory = result.memory
    steps = "\n\n".join(describe_event(e) for e in memory.trace)
    pictures = [p for e in memory.trace if e["event"] == "tool_call" for p in tool_pictures(image, e)]
    answer = f"## {result.final_answer}"
    if result.initial_answer != result.final_answer:
        answer += f"\nFirst draft, before verification: {result.initial_answer}"
    contents = {k: v for k, v in memory.to_dict().items() if k != "trace"}
    return answer, steps, pictures, contents


def build_demo(cfg: dict):
    import gradio as gr

    cfg = {**cfg, "depth": {**cfg["depth"], "save_map": True}}
    vlm = build_backend(cfg)
    registry = build_registry(cfg, vlm)  # weights load on the first question
    choices = [(f"{letter}: {name}", letter) for letter, name in CONFIG_NAMES.items()]

    def ask(image, question, config, clevr):
        if image is None or not (question or "").strip():
            raise gr.Error("Please give an image and a question.")
        # The CLEVR word list would restrict the answers on ordinary photos.
        hint = cfg["vocabulary_hint"] if clevr else ""
        picture = load_image(image)
        system = build_system(config, {**cfg, "vocabulary_hint": hint}, vlm, registry)
        return render(picture, system.run(picture, question.strip()))

    with gr.Blocks(title="Visual Reasoning Agent") as demo:
        gr.Markdown("# Visual Reasoning Agent")
        with gr.Row():
            with gr.Column(scale=1):
                image = gr.Image(type="pil", label="Image")
                question = gr.Textbox(label="Question")
                config = gr.Dropdown(choices, value="D", label="Configuration")
                clevr = gr.Checkbox(False, label="CLEVR image (use the CLEVR answer vocabulary)")
                button = gr.Button("Ask", variant="primary")
            with gr.Column(scale=2):
                answer = gr.Markdown()
                with gr.Tab("Step by step"):
                    steps = gr.Markdown()
                with gr.Tab("Tool pictures"):
                    pictures = gr.Gallery(columns=2, object_fit="contain")
                with gr.Tab("Memory"):
                    memory = gr.JSON()
        inputs, outputs = [image, question, config, clevr], [answer, steps, pictures, memory]
        # One question at a time: there is one GPU and one copy of the models.
        button.click(ask, inputs, outputs, concurrency_limit=1, concurrency_id="gpu")
        question.submit(ask, inputs, outputs, concurrency_limit=1, concurrency_id="gpu")
    return demo


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--settings", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--port", type=int, default=7860)
    args = p.parse_args()
    cfg = load_config(args.settings)
    set_seed(cfg["seed"])
    build_demo(cfg).launch(server_name="127.0.0.1", server_port=args.port, share=True)


if __name__ == "__main__":
    main()
