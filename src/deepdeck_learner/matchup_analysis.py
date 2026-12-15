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

import hashlib
import json
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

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
from deepdeck_examples.effect_graph.matchup_report import (
    build_side,
    detail_groups,
    graph_view,
    matchup_report,
)

from .catalogs import CatalogError, local_deck_presentation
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
    graph, analysis = _matchup_graph(decks[0][2], decks[1][2])
    return {
        "decks": [{"id": version_id, "name": name, "side": side} for (version_id, name, _), side in zip(decks, ("me", "opponent"), strict=True)],
        "graph": graph,
        "analysis": analysis,
        "view": {
            "graph": graph_view(graph),
            "details": detail_groups(graph),
            "images": {**card_images(manager.root, deck_a), **card_images(manager.root, deck_b)},
        },
    }


def card_images(root: Path, version_id: str) -> dict[str, str]:
    """Card name -> the Learner's cached Scryfall image path, from the downloaded deck snapshot."""
    try:
        cards = local_deck_presentation(root, version_id).get("cards", [])
    except CatalogError:
        return {}
    images: dict[str, str] = {}
    for card in cards:
        url = urlparse(str(card.get("imageUrl") or ""))
        if url.netloc.endswith("scryfall.io") and url.path:
            images.setdefault(str(card.get("name")), "/api/scryfall-images" + url.path + (f"?{url.query}" if url.query else ""))
    return images


def _source_digest() -> str:
    """The code version of the report: the effect-graph sources and this module."""
    digest = hashlib.sha256()
    package = Path(build_effect_graph.__code__.co_filename).parent
    paths = sorted([*package.glob("*.py"), Path(__file__)])
    if not all(path.is_file() for path in paths):
        # A frozen desktop build ships bytecode only: the package version
        # identifies its code instead.
        from . import __version__

        digest.update(f"frozen-{__version__}".encode())
        return digest.hexdigest()[:16]
    for path in paths:
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


CODE_VERSION = _source_digest()
_graphs: OrderedDict[str, tuple[dict[str, Any], dict[str, Any]]] = OrderedDict()
_reports: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()


def _rules_digest(*decks: list[dict[str, Any]]) -> str:
    """The compiled rules of both decks: a new Engine build or rule fix changes it."""
    text = json.dumps(decks, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _remember(cache: OrderedDict[Any, Any], key: Any, value: Any) -> None:
    with _cache_lock:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > _CACHE_SIZE:
            cache.popitem(last=False)


_computing: dict[Any, threading.Lock] = {}


def _cached(cache: OrderedDict[Any, Any], key: Any) -> Any:
    with _cache_lock:
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
    return None


def _computing_lock(key: Any) -> threading.Lock:
    """One computation per key: a second identical request waits for the first and reads its result."""
    with _cache_lock:
        return _computing.setdefault(key, threading.Lock())


def _matchup_graph(cards_a: list[dict[str, Any]], cards_b: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    key = _rules_digest(cards_a, cards_b)
    with _computing_lock(("graph", key)):
        found: tuple[dict[str, Any], dict[str, Any]] | None = _cached(_graphs, key)
        if found is None:
            graph = build_effect_graph(cards_a, cards_b)
            found = (graph, analyze_effect_graph(graph))
            _remember(_graphs, key, found)
    return found


def matchup_lines_report(manager: JobManager, payload: dict[str, Any], default_engine_url: str) -> dict[str, Any]:
    """`payload`: `deckA` (me), `deckB` (opponent), optional `format`, `onThePlay` (mine; the opponent is
    then on the draw) and `engineUrl`. Verdict, plans, card values, slots and cuts of both decks' lines.

    Cached in memory (LRU) by both deck versions, play or draw, the compiled rules digest (Engine build
    and rule fixes) and the code version; nothing is written to disk.
    """
    deck_a = str(payload.get("deckA", "")).strip()
    deck_b = str(payload.get("deckB", "")).strip()
    if not deck_a or not deck_b:
        raise JobValidationError("Choose two decks to analyse.")
    game_format = str(payload.get("format", "legacy")).casefold()
    engine_url = str(payload.get("engineUrl") or default_engine_url)
    if not is_loopback_url(engine_url):
        raise JobValidationError("The matchup analysis requires a loopback Engine URL.")
    on_the_play = bool(payload.get("onThePlay", True))
    (name_a, cards_a), (name_b, cards_b) = (_compiled_deck(manager, d, game_format, engine_url) for d in (deck_a, deck_b))
    key = (deck_a, deck_b, game_format, on_the_play, _rules_digest(cards_a, cards_b), CODE_VERSION)
    with _computing_lock(("report", key)):
        done = _cached(_reports, key)
        if done is not None:
            return {**done, "cached": True}
        report = _build_report(manager, payload, default_engine_url, key, (name_a, cards_a), (name_b, cards_b))
        _remember(_reports, key, report)
    return {**report, "cached": False}


def matchup_digest(manager: JobManager, payload: dict[str, Any], default_engine_url: str) -> str:
    """What `matchup_lines_report` depends on besides the deck ids: both decks' compiled rules (Engine build
    and rule fixes) and the code version. Compiling reuses the rule cache, so this is cheap once warm."""
    deck_a = str(payload.get("deckA", "")).strip()
    deck_b = str(payload.get("deckB", "")).strip()
    if not deck_a or not deck_b:
        raise JobValidationError("Choose two decks to analyse.")
    game_format = str(payload.get("format", "legacy")).casefold()
    engine_url = str(payload.get("engineUrl") or default_engine_url)
    if not is_loopback_url(engine_url):
        raise JobValidationError("The matchup analysis requires a loopback Engine URL.")
    cards = [_compiled_deck(manager, deck, game_format, engine_url)[1] for deck in (deck_a, deck_b)]
    return f"{_rules_digest(*cards)}-{CODE_VERSION}"


def _build_report(
    manager: JobManager,
    payload: dict[str, Any],
    default_engine_url: str,
    key: tuple[Any, ...],
    a: tuple[str, list[dict[str, Any]]],
    b: tuple[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    deck_a, deck_b, _, on_the_play = key[:4]
    (name_a, cards_a), (name_b, cards_b) = a, b
    _, analysis = _matchup_graph(cards_a, cards_b)
    sides = {}
    for side, deck, cards, play in (("me", deck_a, cards_a, on_the_play), ("opponent", deck_b, cards_b, not on_the_play)):
        _, _, search, lines, _ = _searched(manager, {**payload, "deck": deck, "onThePlay": play}, default_engine_url)
        sides[side] = build_side(side, search, lines, cards)
    report = {
        "decks": {"me": {"id": deck_a, "name": name_a}, "opponent": {"id": deck_b, "name": name_b}},
        **matchup_report(sides, analysis),
        "key": {"rules": key[4], "code": CODE_VERSION},
    }
    return report


def _compiled_deck(
    manager: JobManager, version_id: str, game_format: str, engine_url: str
) -> tuple[str, list[dict[str, Any]]]:
    name, cards = manager._cached_playtest_deck(version_id, game_format)
    compiled = manager._refresh_playtest_deck_rules(engine_url, version_id, cards)
    # The commander is marked only where there is one, so a Legacy deck's fields stay the same.
    return name, [{**{k: c.get(k) for k in GRAPH_FIELDS}, **({"isCommander": True} if c.get("isCommander") else {})}
                  for c in compiled]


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
                                      threshold=threshold, on_the_play=on_the_play, definitions=cards)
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
