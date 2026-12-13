"""Which opponent threatens me most, in a multiplayer (Commander) game.

A Commander playbook is generic: there is no per-opponent matchup to steer by, so wherever the
playbook picks a player or a permanent to hit, or decides to counter, it leans toward the
opponent whose position is strongest. That position is read from the Engine state and the
card IR only (never card names or rules text):

- **clock**: the power of their creatures on the battlefield (`Card.power`, counters included);
- **development**: the mana value of their non-land permanents, and their lands;
- **revealed plan**: what their objects on the stack do on resolution (`stack_threat.stack_impact`,
  read from the IR), urgent ones (a win this turn, a large threat into play) counting double;
- **life**: a player at high life stays in the game longer than one about to die.

The scores are relative: `opponent_threats` divides by the largest, so the most threatening
opponent has 1.0 and the others their share of it. With one opponent there is nothing to rank
and every caller keeps its two-player behaviour.
"""

from __future__ import annotations

from deepdeck_agent import Game

from ..stack_threat import stack_impact
from ..strategic_graph import mana_value

CLOCK_POINTS = 3.0
"""Per point of power on their battlefield."""
DEVELOPMENT_POINTS = 1.0
"""Per mana value of a non-land permanent."""
LAND_POINTS = 0.5
STACK_SHARE = 0.5
"""Share of a stack object's impact value (`StackImpact.value`) added to its controller."""
URGENT_POINTS = 30.0
LIFE_POINTS = 0.5
"""Per life point."""


def threat_score(game: Game, player_id: str) -> float:
    """The raw threat of one opponent (see the module doc for the terms)."""
    player = game.player(player_id)
    if player is None:
        return 0.0
    score = LIFE_POINTS * max(0, player.life)
    for card in player.battlefield:
        if card.is_type("Land"):
            score += LAND_POINTS
            continue
        score += DEVELOPMENT_POINTS * mana_value(card)
        if card.is_type("Creature"):
            score += CLOCK_POINTS * max(0, card.power)
    for item in game.stack:
        raw = item.get("card")
        controller = str(item.get("controller") or (raw.get("controller") if isinstance(raw, dict) else "") or "")
        if controller != player_id:
            continue
        impact = stack_impact(game, game.player_id, item)
        if impact is not None and not impact.minor:
            score += STACK_SHARE * impact.value + (URGENT_POINTS if impact.urgent else 0.0)
    return score


def opponent_threats(game: Game) -> dict[str, float]:
    """Each living opponent's threat relative to the most threatening one (1.0); empty with fewer
    than two opponents (a two-player game has nobody to choose between)."""
    opponents = game.opponents
    if len(opponents) < 2:
        return {}
    scores = {player.id: threat_score(game, player.id) for player in opponents}
    top = max(scores.values())
    if top <= 0:
        return {player_id: 1.0 for player_id in scores}
    return {player_id: round(score / top, 4) for player_id, score in scores.items()}
