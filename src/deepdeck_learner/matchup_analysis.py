"""Matchup analysis: the effect graph of two downloaded decks, with its analyses.

Both decks are expanded and compiled through the same path as playtest
batches (`JobManager._cached_playtest_deck`, then the Engine's oracle
compiler through `refresh_playtest_deck`, which reuses the rule cache), so the
graph reads the IR the agents will play with.
"""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph import analyze_effect_graph, build_effect_graph

from .jobs import JobManager, JobValidationError, is_loopback_url

GRAPH_FIELDS = ("name", "typeLine", "manaCost", "power", "toughness", "rules", "isSideboard")


def matchup_effect_graph(
    manager: JobManager, payload: dict[str, Any], default_engine_url: str
) -> dict[str, Any]:
    """`payload`: `deckA`, `deckB` (deck version ids), optional `format` and `engineUrl`."""
    deck_a = str(payload.get("deckA", "")).strip()
    deck_b = str(payload.get("deckB", "")).strip()
    if not deck_a or not deck_b:
        raise JobValidationError("Choose two decks to analyse.")
    game_format = str(payload.get("format", "legacy")).casefold()
    engine_url = str(payload.get("engineUrl") or default_engine_url)
    if not is_loopback_url(engine_url):
        raise JobValidationError("The matchup analysis requires a loopback Engine URL.")
    decks = []
    for version_id in (deck_a, deck_b):
        name, cards = manager._cached_playtest_deck(version_id, game_format)
        compiled = manager._refresh_playtest_deck_rules(engine_url, version_id, cards)
        decks.append((version_id, name, [{k: c.get(k) for k in GRAPH_FIELDS} for c in compiled]))
    graph = build_effect_graph(decks[0][2], decks[1][2])
    return {
        "decks": [{"id": version_id, "name": name, "side": side} for (version_id, name, _), side in zip(decks, ("me", "opponent"), strict=True)],
        "graph": graph,
        "analysis": analyze_effect_graph(graph),
    }
