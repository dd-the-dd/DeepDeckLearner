from __future__ import annotations

import importlib.util
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from deepdeck_agent import Agent

from .forge_reference import build_forge_reference_agent

AGENT_SOURCE = '''"""Your local DeepDeck agent. Graph weights and patterns live in agent.json.

The app and copilot edit that policy. You can extend this Python factory if you
want custom behavior; saving policy changes never overwrites this file.
"""
from deepdeck_examples.forge_reference import build_forge_reference_agent


def build_agent(policy):
    cards = policy.get("cardPreferences", {})
    return build_forge_reference_agent(
        policy.get("profile", "balanced"),
        weights=policy.get("heuristics", {}),
        prefer_cards=cards.get("prefer", []),
        avoid_cards=cards.get("avoid", []),
        hold_for_interaction=cards.get("holdForInteraction", []),
        strategy_graph=policy.get("strategyGraph", {}),
    )
'''


def attach_playbook(agent: Agent, policy: dict[str, Any], directory: Path,
                    shared: Sequence[Path] | None = None) -> Agent:
    """Steer a strategy-graph agent with the playbooks compiled into `<agent>/playbook/` when
    `strategyGraph.playbook.enabled`; any other agent, or a missing folder, is left as it is.

    `shared` (the Play tab's "Playbook" variant of a pilot): the per-deck playbook folders to
    use, with every lever, whatever the policy says; the agent's own overlays still apply."""
    graph = policy.get("strategyGraph")
    config = graph.get("playbook") if isinstance(graph, dict) else None
    attach = getattr(agent, "attach_playbook", None)
    if not callable(attach):
        return agent
    from .playbook.runtime import LEVERS, PlaybookLibrary

    if shared is not None:
        attach(PlaybookLibrary.load(directory / "playbook", levers=sorted(LEVERS), shared=shared))
        return agent
    if not isinstance(config, dict) or not config.get("enabled"):
        return agent
    chosen = config.get("levers")
    levers = [str(item) for item in chosen] if isinstance(chosen, list) else sorted(LEVERS)
    attach(PlaybookLibrary.load(directory / "playbook", levers=levers))
    return agent


def enable_cast_equity(agent: Agent, enabled: bool) -> Agent:
    """The "Playbook v2" variant: also score priority casts in equity (`cast_scorer.py`).
    An agent without that option (a custom `agent.py`) is left as it is."""
    enable = getattr(agent, "enable_cast_equity", None)
    if enabled and callable(enable):
        enable()
    return agent


def enable_net_planner(agent: Agent, enabled: bool | str) -> Agent:
    """The "Playbook v3" variant (True or "v3"): a search in the card effect net picks the action,
    the agent as its fallback (`net_planner.py`); "v3.1": the same against an opponent who answers
    (`net_adversary.py`); "v3.2": the line with the best expected win share (`net_value.py`);
    "v4": the same search, its lines valued by who wins first; "v5-<known|discover>-<seconds>s": v3.2's
    moves followed over the next turns (`net_tree.py`)."""
    if not enabled:
        return agent
    if enabled == "v3.2":
        from .net_value import NetValueAgent

        return NetValueAgent(agent)
    if enabled == "v4":
        from .net_value import FirstToWinAgent

        return FirstToWinAgent(agent)
    if isinstance(enabled, str) and enabled.startswith("v5-"):
        from .net_tree import TurnTreeAgent

        _, knows, seconds = enabled.split("-")
        return TurnTreeAgent(agent, seconds=float(seconds.rstrip("s")), knows=knows)
    if enabled == "v3.1":
        from .net_adversary import AdversarialPlannerAgent

        return AdversarialPlannerAgent(agent)
    from .net_planner import NetPlannerAgent

    return NetPlannerAgent(agent)


def load_programmatic_agent(
    policy_path: Path,
    *,
    shared_playbooks: Sequence[Path] | None = None,
    cast_equity: bool = False,
    net_planner: bool | str = False,
) -> tuple[Agent, dict[str, Any]]:
    """`shared_playbooks`: see `attach_playbook` (None: the policy decides). `cast_equity`:
    see `enable_cast_equity` (off by default: the plain pilot and the Playbook variant).
    `net_planner`: see `enable_net_planner` (Playbook v3, v3.1 and v3.2)."""
    if policy_path.is_dir():
        policy_path = policy_path / "agent.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    if (
        not isinstance(policy, dict)
        or policy.get("schemaVersion") != "deepdeck-programmatic-agent/v1"
    ):
        raise ValueError("Unsupported programmatic agent schema.")
    source = policy_path.parent / "agent.py"
    if source.is_file():
        specification = importlib.util.spec_from_file_location(
            f"deepdeck_local_{policy.get('id', 'agent').replace('-', '_')}", source
        )
        if specification is None or specification.loader is None:
            raise ValueError("The local Python agent could not be loaded.")
        module = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(module)
        factory = getattr(module, "build_agent", None)
        if not callable(factory):
            raise ValueError("agent.py must expose build_agent(policy).")
        agent = factory(policy)
        if not callable(getattr(agent, "make_decision", None)):
            raise ValueError("The Python factory must return a DeepDeck Agent SDK agent.")
        agent = attach_playbook(cast(Agent, agent), policy, policy_path.parent, shared_playbooks)
        return enable_net_planner(enable_cast_equity(agent, cast_equity), net_planner), policy
    # Policies created before editable Python agents keep their original behavior.
    cards = policy.get("cardPreferences", {})
    agent = build_forge_reference_agent(
        str(policy.get("profile", "balanced")),
        weights=policy.get("heuristics", {}),
        prefer_cards=cards.get("prefer", []),
        avoid_cards=cards.get("avoid", []),
        hold_for_interaction=cards.get("holdForInteraction", []),
        strategy_graph=policy.get("strategyGraph", {}),
    )
    agent = attach_playbook(agent, policy, policy_path.parent, shared_playbooks)
    return enable_net_planner(enable_cast_equity(agent, cast_equity), net_planner), policy
