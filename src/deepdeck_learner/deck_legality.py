"""Make a deck playable under the Engine's construction rules, and say how.

A match plays a repaired *copy* of the deck; the saved list is never edited.
The report is ``ok``, ``adjusted`` (cards were left out) or ``illegal`` (no
removal can make the deck legal). The size and copy rules mirror the Engine's
``game_rules.rs``; the banned list comes from Scryfall and is cached locally.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import httpx

from .card_kinds import auxiliary_flags

MINIMUM_MAIN = 60
MAXIMUM_SIDEBOARD = 15
COPY_LIMIT = 4
COMMANDER_SIZE = 100
ILLEGAL_STATUSES = frozenset({"banned", "not_legal"})
CACHE_SECONDS = 7 * 24 * 3600
_SCRYFALL_COLLECTION = "https://api.scryfall.com/cards/collection"


def _key(name: Any) -> str:
    """Scryfall resolves split and double-faced cards by their front face."""
    return str(name or "").split(" // ")[0].strip().casefold()


def _request_collection(names: list[str]) -> list[dict[str, Any]]:
    response = httpx.post(
        _SCRYFALL_COLLECTION,
        json={"identifiers": [{"name": name} for name in names]},
        timeout=12.0,
        headers={"User-Agent": "DeepDeckLearner/0.2 deck-legality", "Accept": "application/json"},
    )
    response.raise_for_status()
    data = response.json().get("data", [])
    return [card for card in data if isinstance(card, dict)]


def card_legalities(root: Path, names: Iterable[str]) -> dict[str, dict[str, str]]:
    """Known legalities by card key. Unreachable or unknown cards are omitted."""
    path = root / ".deepdeck" / "card-legalities.json"
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    wanted = sorted({_key(name) for name in names if _key(name)})
    now = time.time()
    stale = [key for key in wanted if now - cache.get(key, {}).get("fetchedAt", 0) > CACHE_SECONDS]
    changed = False
    for start in range(0, len(stale), 75):
        batch = stale[start : start + 75]
        try:
            found = _request_collection(batch)
        except (httpx.HTTPError, ValueError):
            break  # Offline: keep whatever the cache already knows.
        for card in found:
            legalities = card.get("legalities")
            if isinstance(legalities, dict):
                cache[_key(card.get("name"))] = {
                    "fetchedAt": now,
                    "legacy": legalities.get("legacy"),
                    "commander": legalities.get("commander"),
                }
                changed = True
    if changed:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            pending = path.with_suffix(".pending")
            pending.write_text(json.dumps(cache, sort_keys=True), encoding="utf-8")
            pending.replace(path)
        except OSError:
            pass  # A missed cache write only means fetching again later.
    return {key: cache[key] for key in wanted if key in cache}


def _section(card: Mapping[str, Any]) -> str:
    if card.get("section"):
        return str(card["section"])
    if card.get("isCommander"):
        return "commander"
    return "sideboard" if card.get("isSideboard") else "main"


def _is_basic_land(card: Mapping[str, Any]) -> bool:
    type_line = str(card.get("typeLine", "")).casefold()
    return "basic land" in type_line or "basic snow land" in type_line


def _is_expanded_copy(card: Mapping[str, Any]) -> bool:
    """An Engine card is one copy; it may still carry its saved entry's quantity."""
    return "isSideboard" in card or "isCommander" in card


def _quantity(card: Mapping[str, Any]) -> int:
    if _is_expanded_copy(card):
        return 1
    return max(0, int(card.get("quantity", 1) or 0))


def apply_rules(
    cards: list[dict[str, Any]],
    game_format: str,
    legalities: Mapping[str, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return the cards a match may use, and what had to change.

    Accepts saved entries (``section``/``quantity``) or the expanded one-per-copy
    cards sent to the Engine; the result has the same shape.
    """
    kept = [dict(card) for card in cards]
    changes: dict[tuple[str, str, str], int] = {}
    problems: list[str] = []
    ignored = [
        _section(card) == "considering" or auxiliary_flags(card)[1] or bool(card.get("isToken"))
        for card in kept
    ]
    sections = [_section(card) for card in kept]
    counts = [0 if ignored[i] else _quantity(card) for i, card in enumerate(kept)]
    removed = [0] * len(kept)

    def note(index: int, reason: str, quantity: int) -> None:
        name = str(kept[index].get("name", "Unknown card"))
        key = (name, sections[index], reason)
        changes[key] = changes.get(key, 0) + quantity

    def cut(index: int, quantity: int, reason: str) -> int:
        quantity = min(quantity, counts[index])
        if quantity > 0:
            note(index, reason, quantity)
            counts[index] -= quantity
            removed[index] += quantity
        return quantity

    def total(*names: str) -> int:
        return sum(counts[i] for i in range(len(kept)) if sections[i] in names)

    side = ("sideboard", "companion")
    commander = game_format == "commander"
    playable = ("main", "commander") if commander else ("main", *side)

    if not commander:
        for i in range(len(kept)):
            if sections[i] == "commander" and counts[i]:
                note(i, "commander_to_main", counts[i])
                sections[i] = "main"
                kept[i]["isCommander"] = False
                if "section" in kept[i]:
                    kept[i]["section"] = "main"

    for i, card in enumerate(kept):
        status = legalities.get(_key(card.get("name")), {}).get(game_format)
        if sections[i] in playable and status in ILLEGAL_STATUSES:
            if sections[i] == "commander" and counts[i]:
                problems.append(f"The commander {card.get('name')} is not legal in this format.")
            else:
                cut(i, counts[i], "banned" if status == "banned" else "not_legal")

    # Copies: keep the main deck intact by cutting sideboard copies first.
    limit = 1 if commander else COPY_LIMIT
    by_name: dict[str, list[int]] = {}
    for i, card in enumerate(kept):
        if sections[i] in playable and not _is_basic_land(card):
            by_name.setdefault(str(card.get("name", "")).strip().casefold(), []).append(i)
    for indexes in by_name.values():
        excess = sum(counts[i] for i in indexes) - limit
        order = sorted(
            reversed(indexes),
            key=lambda i: 0 if sections[i] in side else 2 if sections[i] == "commander" else 1,
        )
        for i in order:
            if excess <= 0:
                break
            excess -= cut(i, excess, "copy_limit")

    if commander:
        leaders = [i for i in range(len(kept)) if sections[i] == "commander" and counts[i]]
        if sum(counts[i] for i in leaders) != 1:
            problems.append(f"Commander needs exactly one commander; found {total('commander')}.")
        else:
            identity = set(kept[leaders[0]].get("colorIdentity") or [])
            if "colorIdentity" in kept[leaders[0]]:
                for i, card in enumerate(kept):
                    if sections[i] == "main" and set(card.get("colorIdentity") or []) - identity:
                        cut(i, counts[i], "color_identity")
        excess = total("main", "commander") - COMMANDER_SIZE
        for i in reversed(range(len(kept))):
            if excess <= 0:
                break
            if sections[i] == "main":
                excess -= cut(i, excess, "deck_size")
        size = total("main", "commander")
        if size < COMMANDER_SIZE:
            problems.append(
                f"Commander needs exactly {COMMANDER_SIZE} cards; only {size} are usable."
            )
    else:
        excess = total(*side) - MAXIMUM_SIDEBOARD
        order = sorted(
            reversed(range(len(kept))), key=lambda i: 1 if sections[i] == "companion" else 0
        )
        for i in order:
            if excess <= 0:
                break
            if sections[i] in side:
                excess -= cut(i, excess, "sideboard_limit")
        size = total("main")
        if size < MINIMUM_MAIN:
            problems.append(
                f"Legacy needs at least {MINIMUM_MAIN} cards in the main deck; only {size} are usable."
            )

    result: list[dict[str, Any]] = []
    for i, card in enumerate(kept):
        if ignored[i]:
            result.append(card)
            continue
        if not removed[i]:
            result.append(card)
        elif counts[i]:
            result.append({**card, "quantity": counts[i]})
    report = {
        "status": "illegal" if problems else "adjusted" if changes else "ok",
        "problems": problems,
        "changes": [
            {"name": name, "section": section, "reason": reason, "quantity": quantity}
            for (name, section, reason), quantity in changes.items()
        ],
    }
    return result, report


def enforce(
    root: Path, cards: list[dict[str, Any]], game_format: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """``apply_rules`` with the current banned list."""
    legalities = card_legalities(root, [str(card.get("name", "")) for card in cards])
    return apply_rules(cards, game_format, legalities)


def playable(root: Path, cards: list[dict[str, Any]], game_format: str) -> list[dict[str, Any]]:
    """The copy a match plays. An unfixable deck is left for the Engine to refuse."""
    trimmed, report = enforce(root, cards, game_format)
    return trimmed if report["status"] == "adjusted" else cards


def check(root: Path, deck: Mapping[str, Any]) -> dict[str, Any]:
    """The report for a saved deck."""
    cards = [card for card in deck.get("cards", []) if isinstance(card, dict)]
    return enforce(root, cards, str(deck.get("format", "legacy")))[1]


_REASONS = {
    "banned": "banned",
    "not_legal": "not legal in this format",
    "copy_limit": "over the copy limit",
    "sideboard_limit": "sideboard over 15 cards",
    "commander_to_main": "commander marker moved to the main deck",
    "color_identity": "outside the commander's colors",
    "deck_size": "over 100 cards",
}


def describe(report: Mapping[str, Any]) -> str:
    """One line for logs and error messages."""
    parts = list(report.get("problems", []))
    parts += [
        f"{change['quantity']}x {change['name']} ({_REASONS.get(change['reason'], change['reason'])})"
        for change in report.get("changes", [])
    ]
    return "; ".join(parts)
