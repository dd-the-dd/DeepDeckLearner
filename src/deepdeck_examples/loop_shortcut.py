"""Answers to the Engine's loop-shortcut decisions for every example agent.

The Engine detects the loop, negotiates it and replays it (see
``external/deepdeck-engine/docs/loop-shortcut-protocol.md``). Agents stay
simple: the looping player proposes the shortcut with the maximum count
(unless its shortcut already ran to completion this turn without winning);
a defender accepts the full count and keeps every breakpoint.
"""

from __future__ import annotations

from deepdeck_agent import Decision, DecisionResponse

from oracle_ai.decision_choices import loop_shortcut_policy_action


def loop_shortcut_response(decision: Decision) -> DecisionResponse | None:
    """Return the fixed loop-shortcut answer for ``decision``, or ``None``."""
    action = loop_shortcut_policy_action(decision.raw, decision.game.raw)
    if action is None:
        return None
    number_value = action.get("_numberValue")
    return DecisionResponse(
        action_id=str(action.get("_engineActionId", action.get("id", ""))),
        number_value=int(number_value) if number_value is not None else None,
    )
