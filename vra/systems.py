"""The five configurations. This table is the complete list of differences between them."""
from __future__ import annotations

from vra.agent.agent import Agent
from vra.agent.prompts import answer_rules
from vra.baselines.fixed_pipeline import FixedPipeline
from vra.baselines.standalone import StandaloneVLM
from vra.tools.registry import ToolRegistry
from vra.vlm.base import VLMBackend

CONFIG_NAMES = {
    "A": "Standalone VLM",
    "B": "Fixed pipeline",
    "C": "Agent, no verifier",
    "D": "Full agent",
    "E": "Agent, no memory",
}
AGENT_SWITCHES = {
    "C": {"use_memory": True, "use_verifier": False},
    "D": {"use_memory": True, "use_verifier": True},
    "E": {"use_memory": False, "use_verifier": True},
}
NEEDS_TOOLS = ("B", "C", "D", "E")
HAS_VERIFIER = tuple(k for k, v in AGENT_SWITCHES.items() if v["use_verifier"])


def build_system(
    config: str, cfg: dict, vlm: VLMBackend, registry: ToolRegistry
) -> StandaloneVLM | FixedPipeline | Agent:
    """Every configuration receives the same VLM, the same tools and the same answer rules."""
    rules = answer_rules(cfg.get("vocabulary_hint", ""))
    if config == "A":
        return StandaloneVLM(vlm, rules)
    if config == "B":
        return FixedPipeline(vlm, registry, rules, **cfg["fixed_pipeline"])
    if config in AGENT_SWITCHES:
        return Agent(vlm, registry, rules, max_iter=cfg["agent"]["max_iter"],
                     verifier_rules=cfg["verifier"]["rules"], **AGENT_SWITCHES[config])
    raise ValueError(f"Unknown config '{config}', expected one of {sorted(CONFIG_NAMES)}")
