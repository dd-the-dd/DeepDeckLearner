"""Matchup analysis: the effect graph of two downloaded decks, with its analyses.

Also the line analysis of one deck (`deck_lines`: its winning lines in the
first turns with their exact odds, and keep/mulligan profiles) and the
evaluation of one opening hand against those lines (`hand_analysis`).

Both decks are expanded and compiled through the same path as playtest
batches (`JobManager._cached_playtest_deck`, then the Engine's oracle
compiler through `refresh_playtest_deck`, which reuses the rule cache), so the
graph reads the IR the agents will play with.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any

from deepdeck_examples.effect_graph import analyze_effect_graph, build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.lines import (
    HORIZON,
    THRESHOLD,
    FoundLine,
    LineSearch,
    analyze_lines,
    evaluate_hand,
    run_lines,
)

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
    decks = [(version_id, *_compiled_deck(manager, version_id, game_format, engine_url)) for version_id in (deck_a, deck_b)]
    graph = build_effect_graph(decks[0][2], decks[1][2])
    return {
        "decks": [{"id": version_id, "name": name, "side": side} for (version_id, name, _), side in zip(decks, ("me", "opponent"), strict=True)],
        "graph": graph,
        "analysis": analyze_effect_graph(graph),
    }


def _compiled_deck(
    manager: JobManager, version_id: str, game_format: str, engine_url: str
) -> tuple[str, list[dict[str, Any]]]:
    name, cards = manager._cached_playtest_deck(version_id, game_format)
    compiled = manager._refresh_playtest_deck_rules(engine_url, version_id, cards)
    return name, [{k: c.get(k) for k in GRAPH_FIELDS} for c in compiled]


_CACHE_SIZE = 8
_cache_lock = threading.Lock()
_searches: OrderedDict[tuple[Any, ...], tuple[str, LineSearch, list[FoundLine], list[FoundLine]]] = OrderedDict()


def _line_params(payload: dict[str, Any]) -> tuple[str, str, str, int, float, bool]:
    version_id = str(payload.get("deck", "")).strip()
    if not version_id:
        raise JobValidationError("Choose a deck to analyse.")
    try:
        horizon = int(payload.get("horizon", HORIZON))
        threshold = float(payload.get("threshold", THRESHOLD))
    except (TypeError, ValueError) as error:
        raise JobValidationError("horizon and threshold must be numbers.") from error
    if not 1 <= horizon <= 6:
        raise JobValidationError("The horizon must be between turn 1 and turn 6.")
    if not 0.0 <= threshold < 1.0:
        raise JobValidationError("The threshold must be between 0 and 1.")
    on_the_play = bool(payload.get("onThePlay", True))
    return version_id, str(payload.get("format", "legacy")).casefold(), str(payload.get("engineUrl") or ""),         horizon, threshold, on_the_play


def _searched(manager: JobManager, payload: dict[str, Any], default_engine_url: str) -> tuple[
        str, str, LineSearch, list[FoundLine], list[FoundLine]]:
    version_id, game_format, engine_url, horizon, threshold, on_the_play = _line_params(payload)
    engine_url = engine_url or default_engine_url
    if not is_loopback_url(engine_url):
        raise JobValidationError("The line analysis requires a loopback Engine URL.")
    key = (version_id, game_format, horizon, threshold, on_the_play)
    with _cache_lock:
        if key in _searches:
            _searches.move_to_end(key)
            name, search, lines, pruned = _searches[key]
            return version_id, name, search, lines, pruned
    name, cards = _compiled_deck(manager, version_id, game_format, engine_url)
    graph = build_effect_graph(cards)
    search, lines, pruned = run_lines(graph, chains=chains(GraphIndex(graph)), horizon=horizon,
                                      threshold=threshold, on_the_play=on_the_play)
    with _cache_lock:
        _searches[key] = (name, search, lines, pruned)
        while len(_searches) > _CACHE_SIZE:
            _searches.popitem(last=False)
    return version_id, name, search, lines, pruned


def deck_lines(manager: JobManager, payload: dict[str, Any], default_engine_url: str) -> dict[str, Any]:
    """`payload`: `deck` (version id), optional `format`, `horizon`, `threshold`.

    Both sides of the coin: `onThePlay` and `onTheDraw` each hold a full line analysis.
    """
    result: dict[str, Any] = {}
    for key, play in (("onThePlay", True), ("onTheDraw", False)):
        version_id, name, search, lines, pruned = _searched(manager, {**payload, "onThePlay": play},
                                                            default_engine_url)
        result["deck"] = {"id": version_id, "name": name}
        result[key] = analyze_lines(found=(search, lines, pruned))
    return result


def hand_analysis(manager: JobManager, payload: dict[str, Any], default_engine_url: str) -> dict[str, Any]:
    """`payload`: `deck`, `hand` (seven card names), and the options of `deck_lines`."""
    hand = payload.get("hand")
    if not isinstance(hand, list) or not all(isinstance(card, str) and card.strip() for card in hand):
        raise JobValidationError("hand must be a list of card names.")
    version_id, name, search, lines, _ = _searched(manager, payload, default_engine_url)
    try:
        result = evaluate_hand([card.strip() for card in hand], found=(search, lines))
    except ValueError as error:
        raise JobValidationError(str(error)) from error
    return {"deck": {"id": version_id, "name": name}, **result}
