"""The set of available tools. The planner prompt is generated from it, so adding a tool here
is enough for the planner to know about it."""
from __future__ import annotations

import logging
from typing import Any

from PIL import Image

from vra.tools.base import Tool, ToolError

log = logging.getLogger(__name__)


class ToolRegistry:
    def __init__(self, tools: list[Tool]) -> None:
        self.tools = {t.name: t for t in tools}

    def describe(self) -> str:
        """Tool list for the planner prompt."""
        lines = []
        for tool in self.tools.values():
            lines.append(f"- {tool.name}: {tool.description}")
            for name, spec in tool.args_schema.items():
                optional = "" if spec.get("required") else ", optional"
                lines.append(f"    {name} ({spec['type']}{optional}): {spec['description']}")
        return "\n".join(lines)

    def call(self, name: str, image: Image.Image, args: dict[str, Any]) -> dict[str, Any]:
        """Run a tool. Mistakes made by the planner come back as {"error": ...} so that it can
        react to them. Real failures (e.g. out of GPU memory) are raised."""
        tool = self.tools.get(name)
        if tool is None:
            return {"error": f"unknown tool '{name}', available: {sorted(self.tools)}", "runtime_s": 0.0}
        missing = [a for a, s in tool.args_schema.items() if s.get("required") and a not in args]
        unknown = [a for a in args if a not in tool.args_schema]
        if missing or unknown:
            return {"error": f"bad arguments for '{name}': missing {missing}, unknown {unknown}",
                    "runtime_s": 0.0}
        try:
            return tool(image, **args)
        except ToolError as e:
            log.warning("Tool %s rejected its arguments: %s", name, e)
            return {"error": str(e), "runtime_s": 0.0}

    def load(self) -> None:
        for tool in self.tools.values():
            tool.load()


def build_registry(cfg: dict, vlm: Any = None) -> ToolRegistry:
    """`vlm` is used by detect for its attribute check (see vra/tools/detect.py)."""
    from vra.tools.count import CountTool
    from vra.tools.crop import CropTool
    from vra.tools.depth import DepthTool
    from vra.tools.detect import DetectTool
    from vra.tools.spatial import SpatialTool

    detector = DetectTool(cfg, vlm)
    return ToolRegistry(
        [detector, CountTool(detector), DepthTool(cfg), CropTool(cfg), SpatialTool()]
    )
