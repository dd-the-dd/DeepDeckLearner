"""Read current Engine target references through the Agent SDK's public views.

The Engine serializes enum references as {"permanent": {"instanceId": ...}};
older SDK convenience properties expect {"kind": "permanent", ...}. Keep the
original legal action untouched and adapt only the read-only helper view.
"""

from __future__ import annotations

from typing import Any

from deepdeck_agent import Action, Decision


def target_references(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for key, reference in value.items():
        if not isinstance(reference, dict):
            continue
        if reference.get("kind") in {"permanent", "player", "card", "stackObject"}:
            result[key] = reference
            continue
        for kind, identifier in (
            ("permanent", "instanceId"),
            ("player", "playerId"),
            ("card", "instanceId"),
            ("stackObject", "stackId"),
        ):
            nested = reference.get(kind)
            if isinstance(nested, dict) and isinstance(nested.get(identifier), str):
                result[key] = {"kind": kind, identifier: nested[identifier]}
                break
    return result


class EngineAction(Action):
    @property
    def targets(self) -> dict[str, dict[str, Any]]:
        return target_references(self.raw.get("targets"))


class EngineDecision(Decision):
    _engine_actions: tuple[Action, ...] | None = None
    _actions_by_id: dict[str, Action] | None = None

    @property
    def actions(self) -> list[Action]:
        # A decision can carry thousands of payment or exile permutations and
        # agents read this list many times per decision: build it once.
        if self._engine_actions is None:
            self._engine_actions = tuple(EngineAction(action.raw) for action in super().actions)
        return list(self._engine_actions)

    def action(self, action_id: str) -> Action | None:
        if self._actions_by_id is None:
            self._actions_by_id = {}
            for action in self.actions:
                self._actions_by_id.setdefault(action.id, action)
        return self._actions_by_id.get(action_id)


def compatible_action(action: Action) -> Action:
    return action if isinstance(action, EngineAction) else EngineAction(action.raw)


def compatible_decision(decision: Decision) -> Decision:
    return (
        decision
        if isinstance(decision, EngineDecision)
        else EngineDecision(decision.request_id, decision.player_id, decision.raw, decision.game)
    )
