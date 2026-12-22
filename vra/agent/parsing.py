"""Get a valid JSON object out of a VLM reply, with one retry."""
from __future__ import annotations

import ast
import json
import logging
import re
from typing import Any, Callable, TypeVar

from PIL import Image

from vra.agent.prompts import RETRY_SUFFIX, SYSTEM
from vra.vlm.base import VLMBackend

log = logging.getLogger(__name__)
T = TypeVar("T")


class ParseError(ValueError):
    pass


def extract_json(text: str, required_key: str) -> dict[str, Any]:
    """First JSON object in `text` that has `required_key`. Accepts code fences, surrounding text,
    trailing commas and Python-style dicts (single quotes, True/None).

    Requiring a key stops us from returning a nested object, e.g. the "args" of a broken action.
    """
    decoder = json.JSONDecoder()
    without_trailing_commas = re.sub(r",\s*([}\]])", r"\1", text)
    for candidate in (text, without_trailing_commas):
        for match in re.finditer(r"\{", candidate):
            try:
                value, _ = decoder.raw_decode(candidate, match.start())
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict) and required_key in value:
                return value
    outermost = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if outermost:
        try:
            value = ast.literal_eval(outermost.group())  # literals only: cannot run code
            if isinstance(value, dict) and required_key in value:
                return value
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            pass
    raise ParseError(f'no valid JSON object with the key "{required_key}" found')


def ask_json(
    vlm: VLMBackend, prompt: str, images: list[Image.Image], required_key: str,
    validate: Callable[[dict], T], on_failure: Callable[[str, str], None],
) -> T | None:
    """Ask, parse and validate; retry once with the error message; then give up with None.
    `on_failure(reply, error)` is called for every bad reply, so that nothing is lost."""
    error = ""
    for attempt in range(2):
        full_prompt = prompt + (RETRY_SUFFIX.format(error=error) if attempt else "")
        reply = vlm.generate(SYSTEM, full_prompt, images).text
        try:
            return validate(extract_json(reply, required_key))
        except ParseError as e:
            error = str(e)
            log.warning("Bad JSON reply (attempt %d): %s | reply: %.300r", attempt + 1, error, reply)
            on_failure(reply, error)
    return None
