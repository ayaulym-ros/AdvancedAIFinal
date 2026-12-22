"""Qwen2.5-VL running locally through HuggingFace transformers."""
from __future__ import annotations

from functools import lru_cache

from PIL import Image

from vra.config import resolve_device
from vra.tools.base import gpu_timer
from vra.vlm.base import VLMBackend, VLMResponse


@lru_cache(maxsize=1)
def load_qwen(model_name: str, device: str, dtype: str):
    """Loaded on first use, then shared by every caller in this process."""
    import torch
    from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

    processor = AutoProcessor.from_pretrained(model_name)
    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        model_name, dtype=getattr(torch, dtype), attn_implementation="sdpa"
    )
    return processor, model.to(device).eval()


class LocalQwenBackend(VLMBackend):
    def __init__(self, cfg: dict) -> None:
        super().__init__()
        self.cfg = cfg["vlm"]
        self.device_setting = cfg["device"]

    def load(self) -> None:
        self.device = resolve_device(self.device_setting)
        self.device_setting = self.device
        self.processor, self.model = load_qwen(self.cfg["model"], self.device, self.cfg["dtype"])

    def _generate(self, system: str, prompt: str, images: list[Image.Image]) -> VLMResponse:
        import torch

        self.load()
        content = [{"type": "image", "image": im} for im in images]
        content.append({"type": "text", "text": prompt})
        messages = [
            {"role": "system", "content": [{"type": "text", "text": system}]},
            {"role": "user", "content": content},
        ]
        inputs = self.processor.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=True,
            return_dict=True, return_tensors="pt",
        ).to(self.device)
        n_input = inputs["input_ids"].shape[1]
        with torch.inference_mode(), gpu_timer(self.device) as timer:
            # Greedy decoding. The sampling parameters in the model's own generation config
            # are cleared, because they would be ignored with a warning. repetition_penalty
            # is NOT a sampling parameter: Qwen ships 1.05, which would penalise copying
            # coordinates from the prompt, so it is switched off explicitly.
            output = self.model.generate(
                **inputs, max_new_tokens=self.cfg["max_new_tokens"], do_sample=False,
                temperature=None, top_p=None, top_k=None, repetition_penalty=1.0,
            )
        new_tokens = output[0, n_input:]
        return VLMResponse(
            text=self.processor.decode(new_tokens, skip_special_tokens=True).strip(),
            input_tokens=n_input, output_tokens=len(new_tokens), gpu_time_s=timer["s"],
        )
