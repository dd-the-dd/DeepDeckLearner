"""Make a deck playable under the Engine's construction rules, and say how.

A match plays a repaired *copy* of the deck; the saved list is never edited.
The report is ``ok``, ``adjusted`` (cards were left out) or ``illegal`` (no
removal can make the deck legal). The size and copy rules mirror the Engine's
``game_rules.rs``; the banned list comes from Scryfall and is cached locally.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import unicodedata
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import httpx

from . import scryfall
from .blank_cards import with_known_facts
from .card_kinds import auxiliary_flags
from .formats import OPEN

MINIMUM_MAIN = 60
OPEN_MINIMUM_MAIN = 7  # An opening hand: the only rule of Open.
MAXIMUM_SIDEBOARD = 15
COPY_LIMIT = 4
COMMANDER_SIZE = 100
HELPER_TYPES = frozenset({"card", "counter", "marker", "checklist", "helper"})
ILLEGAL_STATUSES = frozenset({"banned", "not_legal"})
CACHE_SECONDS = 7 * 24 * 3600
_BASIC_NAMES = ("plains", "island", "swamp", "mountain", "forest", "wastes")
BASIC_LANDS = frozenset(prefix + name for name in _BASIC_NAMES for prefix in ("", "snow-covered "))


def _key(name: Any) -> str:
    """Scryfall resolves split and double-faced cards by their front face."""
    return str(name or "").split(" // ")[0].strip().casefold()


def _folded(key: str) -> str:
    """A key without accents, so ``Lim-Dul`` and ``Lim-Dûl`` find each other."""
    return "".join(c for c in unicodedata.normalize("NFKD", key) if not unicodedata.combining(c))


def _cache_path(root: Path) -> Path:
    return root / ".deepdeck" / "card-legalities.json"


_cache_lock = threading.Lock()
_memory: dict[Path, tuple[tuple[int, int], dict[str, Any]]] = {}


def _load_cache(path: Path) -> dict[str, Any]:
    """The cache file, parsed once per change: a listing reads it for every deck."""
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        remembered = _memory.get(path)
        if remembered and remembered[0] == stamp:
            return remembered[1]
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(cache, dict):
        return {}
    _memory[path] = (stamp, cache)
    return cache


def _save_cache(path: Path, cache: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = path.with_suffix(".pending")
        pending.write_text(json.dumps(cache, sort_keys=True), encoding="utf-8")
        pending.replace(path)
    except OSError:
        pass  # A missed cache write only means fetching again later.


def _is_fresh(entry: Any, now: float) -> bool:
    return isinstance(entry, dict) and now - float(entry.get("fetchedAt", 0) or 0) <= CACHE_SECONDS


def _request_collection(names: list[str]) -> list[dict[str, Any]]:
    body = scryfall.post_collection(
        [{"name": name} for name in names],
        user_agent="DeepDeckLearner/0.2 deck-legality",
        timeout=12.0,
    )
    data = body.get("data", [])
    return [card for card in data if isinstance(card, dict)] if isinstance(data, list) else []


def _is_playtest(card: Mapping[str, Any]) -> bool:
    """A playtest or Un-card that shares a real card's name (Mystery Booster's playtest cards
    include another "Wasteland", never legal). Its legality is never the real card's: such an
    answer is ignored, so the name stays unknown rather than wrongly "not legal"."""
    return "playtest" in (card.get("promo_types") or []) or card.get("set_type") == "funny"


def _fetch(root: Path, keys: Iterable[str]) -> None:
    """Ask Scryfall for every stale key and remember the answer, found or not.

    A card is stored under the key that was asked for: Scryfall may answer a
    back-face or accent-free name with another printed name. A key Scryfall
    does not know is cached as ``missing`` so it is not asked for again until
    the entry expires.
    """
    path = _cache_path(root)
    with _cache_lock:
        cache = dict(_load_cache(path))
        now = time.time()
        stale = sorted({key for key in keys if key and not _is_fresh(cache.get(key), now)})
        changed = False
        for start in range(0, len(stale), 75):
            batch = stale[start : start + 75]
            try:
                found = _request_collection(batch)
            except (httpx.HTTPError, ValueError):
                break  # Offline: keep whatever the cache already knows.
            by_name: dict[str, dict[str, Any]] = {}
            for card in found:
                legalities = card.get("legalities")
                if not isinstance(legalities, dict) or _is_playtest(card):
                    continue
                entry = {
                    "fetchedAt": now,
                    "legacy": legalities.get("legacy"),
                    "commander": legalities.get("commander"),
                }
                faces = [card.get("name")] + [
                    face.get("name")
                    for face in card.get("card_faces") or []
                    if isinstance(face, dict)
                ]
                for name in faces:
                    if _key(name):
                        by_name.setdefault(_folded(_key(name)), entry)
                cache[_key(card.get("name"))] = entry
            for key in batch:
                cache[key] = by_name.get(_folded(key), {"fetchedAt": now, "missing": True})
            changed = True
        if changed:
            _save_cache(path, cache)
            _memory.pop(path, None)


def card_legalities(
    root: Path, names: Iterable[str], *, fetch: bool = True
) -> dict[str, dict[str, Any]]:
    """Known legalities by card key. Unreachable or unknown cards are omitted.

    ``fetch=False`` never touches the network: stale or unknown cards are
    queued for a background refresh and answered from the cache meanwhile.
    """
    wanted = sorted({_key(name) for name in names if _key(name)})
    if fetch:
        _fetch(root, wanted)
    cache = _load_cache(_cache_path(root))
    if not fetch:
        now = time.time()
        refresh_later(root, [key for key in wanted if not _is_fresh(cache.get(key), now)])
    return {
        key: cache[key]
        for key in wanted
        if isinstance(cache.get(key), dict) and not cache[key].get("missing")
    }


_queue_lock = threading.Lock()
_queued: dict[Path, set[str]] = {}
_worker: threading.Thread | None = None


def _drain() -> None:
    global _worker
    while True:
        with _queue_lock:
            if not _queued:
                _worker = None
                return
            root, keys = _queued.popitem()
        with contextlib.suppress(Exception):  # A background refresh must never kill the server.
            _fetch(root, keys)


def refresh_later(root: Path, keys: Iterable[str]) -> None:
    """Fetch these card keys on one background thread, outside any request."""
    global _worker
    keys = {key for key in keys if key}
    if not keys:
        return
    with _queue_lock:
        _queued.setdefault(root, set()).update(keys)
        if _worker is None:
            _worker = threading.Thread(target=_drain, name="card-legalities", daemon=True)
            _worker.start()


def _section(card: Mapping[str, Any]) -> str:
    if card.get("section"):
        return str(card["section"])
    if card.get("isCommander"):
        return "commander"
    return "sideboard" if card.get("isSideboard") else "main"


def _is_ignored(card: dict[str, Any]) -> bool:
    """Considered cards, tokens and game pieces never count toward legality."""
    return _section(card) == "considering" or auxiliary_flags(card)[1] or bool(card.get("isToken"))


def _is_loose_piece(card: dict[str, Any]) -> bool:
    """A game piece listed in the main deck that a match has to leave out: a helper card ("On an
    Adventure"), or any piece of an Engine list without its flag, which the Engine would count."""
    if _section(card) != "main" or not auxiliary_flags(card)[1]:
        return False
    if str(card.get("typeLine", "")).strip().casefold() in HELPER_TYPES:
        return True
    return _is_expanded_copy(card) and not (card.get("isToken") or card.get("isGamePiece"))


def commander_size(cards: Iterable[dict[str, Any]]) -> int:
    """The real cards of a Commander list, its commander included."""
    return sum(
        _quantity(card)
        for card in cards
        if not _is_ignored(card) and _section(card) in ("main", "commander")
    )


def _is_basic_land(card: Mapping[str, Any]) -> bool:
    """By its name too: a deck saved without its card data has blank type lines, and its 41 Mountains
    are no copies over the limit."""
    if str(card.get("name", "")).strip().casefold() in BASIC_LANDS:
        return True
    type_line = str(card.get("typeLine", "")).casefold()
    return "basic land" in type_line or "basic snow land" in type_line


def _is_expanded_copy(card: Mapping[str, Any]) -> bool:
    """An Engine card is one copy; it may still carry its saved entry's quantity.

    Every Engine copy names its ``sourceSessionId``. A saved entry may also carry
    ``isSideboard``/``isCommander`` (decks synced from the League do), so those flags
    only mark a copy when the card has no ``quantity`` of its own."""
    if "sourceSessionId" in card:
        return True
    return ("isSideboard" in card or "isCommander" in card) and "quantity" not in card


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
    ignored = [_is_ignored(card) for card in kept]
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
        if game_format != OPEN and sections[i] in playable and not _is_basic_land(card):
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
        # The game pieces go first, then the last cards of the list; never the commander.
        pieces = [i for i, card in enumerate(kept) if _is_loose_piece(card)]
        for i in pieces:
            ignored[i] = False
            counts[i] = _quantity(kept[i])
        excess = total("main", "commander") - COMMANDER_SIZE
        for i in sorted(reversed(range(len(kept))), key=lambda i: i not in pieces):
            if excess <= 0:
                break
            if sections[i] == "main":
                excess -= cut(i, excess, "deck_size")
        size = total("main", "commander") - sum(counts[i] for i in pieces)
        if size < COMMANDER_SIZE:
            problems.append(
                f"Commander needs exactly {COMMANDER_SIZE} cards; only {size} are usable."
            )
    else:
        excess = 0 if game_format == OPEN else total(*side) - MAXIMUM_SIDEBOARD
        order = sorted(
            reversed(range(len(kept))), key=lambda i: 1 if sections[i] == "companion" else 0
        )
        for i in order:
            if excess <= 0:
                break
            if sections[i] in side:
                excess -= cut(i, excess, "sideboard_limit")
        size = total("main")
        minimum = OPEN_MINIMUM_MAIN if game_format == OPEN else MINIMUM_MAIN
        if size < minimum:
            problems.append(
                f"{game_format.title()} needs at least {minimum} cards in the main deck; only {size} are usable."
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
    root: Path, cards: list[dict[str, Any]], game_format: str, *, fetch: bool = True
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """``apply_rules`` with the current banned list.

    ``fetch=False`` uses the cached list only (see ``card_legalities``); the
    report then names the cards whose legality is not known yet in ``unchecked``.
    """
    if game_format == "commander":  # A bare commander would look colorless and cut colored cards.
        cards = with_known_facts(root, cards)
    if game_format == OPEN:  # Every card is allowed: nothing to look up.
        trimmed, report = apply_rules(cards, game_format, {})
        return trimmed, {**report, "unchecked": []}
    names = [str(card.get("name", "")) for card in cards if not _is_ignored(card)]
    legalities = card_legalities(root, names, fetch=fetch)
    trimmed, report = apply_rules(cards, game_format, legalities)
    report["unchecked"] = sorted(
        {name for name in names if _key(name) and _key(name) not in legalities},
        key=str.casefold,
    )
    return trimmed, report


def playable(root: Path, cards: list[dict[str, Any]], game_format: str) -> list[dict[str, Any]]:
    """The copy a match plays. An unfixable deck is left for the Engine to refuse."""
    trimmed, report = enforce(root, cards, game_format)
    return trimmed if report["status"] == "adjusted" else cards


def check(root: Path, deck: Mapping[str, Any], *, fetch: bool = True) -> dict[str, Any]:
    """The report for a saved deck. Interactive requests pass ``fetch=False``."""
    cards = [card for card in deck.get("cards", []) if isinstance(card, dict)]
    return enforce(root, cards, str(deck.get("format", "legacy")), fetch=fetch)[1]


def deck_report(root: Path, deck_id: str) -> dict[str, Any] | None:
    """The legality report of a downloaded deck, from the cached card legalities like the
    deck pickers (a launch never waits on Scryfall). None for a deck that cannot be read or
    has no card list: it is left to the launch, which reports it."""
    try:
        deck = json.loads((root / ".deepdeck" / "decks" / f"{deck_id}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(deck, dict) or not deck.get("cards"):
        return None
    return check(root, deck, fetch=False)


def illegal_report(root: Path, deck_id: str) -> dict[str, Any] | None:
    """The report of a downloaded deck that cannot be made legal, else None."""
    report = deck_report(root, deck_id)
    return report if report and report["status"] == "illegal" else None


def legal_deck_ids(root: Path, deck_ids: Iterable[str]) -> list[str]:
    """The decks a random draw may pick: never one that cannot be made legal."""
    return [deck_id for deck_id in deck_ids if illegal_report(root, str(deck_id)) is None]


def clean_deck_ids(root: Path, deck_ids: Iterable[str]) -> list[str]:
    """The decks with neither warnings nor errors: their report is "ok" (the app's
    `isFlaggedDeck` is the same rule). A deck without a report is not flagged."""
    clean = []
    for deck_id in deck_ids:
        report = deck_report(root, str(deck_id))
        if report is None or report["status"] == "ok":
            clean.append(deck_id)
    return clean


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
