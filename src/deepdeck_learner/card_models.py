from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

from . import scryfall
from .blank_cards import LOOKED_UP, complete_blank_cards, is_blank, with_readable_faces
from .dependencies import current_revision, engine_binary
from .league_connection import platform_url


class CardModelError(RuntimeError):
    pass


logger = logging.getLogger(__name__)

_CACHE_LOCK = threading.Lock()
_REPLACE_ATTEMPTS = 40


def _save_card_cache(
    cache_path: Path,
    header: dict[str, Any],
    cards: dict[str, Any],
    valid: Callable[[dict[str, Any]], bool],
) -> None:
    """Save a card cache that several writers update at once: a request starting a match and the
    format pilot's background playbook compile refresh the same new deck together, and match
    workers run in their own processes.

    One writer at a time in this process; a private pending file per writer (a shared one made a
    writer replace, or fail to replace, another's file); the entries another writer saved since
    this one read the cache are kept (`valid` says whether the saved cache is still compatible);
    and the replace is retried while a reader holds the file open on Windows. A cache is only a
    cache: when it still cannot be saved, the match goes on with the cards in memory."""
    with _CACHE_LOCK:
        try:
            current = json.loads(cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = {}
        merged: dict[str, Any] = (
            dict(current["cards"])
            if isinstance(current, dict)
            and valid(current)
            and isinstance(current.get("cards"), dict)
            else {}
        )
        merged.update(cards)
        pending = cache_path.with_name(
            f"{cache_path.stem}.{os.getpid()}-{threading.get_ident()}.pending"
        )
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            pending.write_text(
                json.dumps({**header, "cards": merged}, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            for attempt in range(_REPLACE_ATTEMPTS):
                try:
                    pending.replace(cache_path)
                    return
                except PermissionError:
                    if attempt == _REPLACE_ATTEMPTS - 1:
                        raise
                    time.sleep(0.05)
        except OSError as error:
            logger.warning("The card cache %s was not saved: %s", cache_path.name, error)
            with contextlib.suppress(OSError):
                pending.unlink(missing_ok=True)


_PICTURE_ID = re.compile(
    r"scryfall\.io/.*/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\."
)


def _identifier_without_id(card: dict[str, Any]) -> str:
    """A deck saved by names and pictures only: the printing its picture shows, else its name."""
    picture = _PICTURE_ID.search(str(card.get("imageUri") or ""))
    if picture:
        return picture.group(1)
    name = str(card.get("name") or "").strip().casefold()
    return f"name:{name}" if name else ""


def card_identifier(card: dict[str, Any]) -> str:
    return str(
        card.get("cardId")
        or card.get("id")
        or card.get("printingId")
        or card.get("scryfallId")
        or _identifier_without_id(card)
    )


def engine_signature(root: Path) -> str | None:
    revision = current_revision(root, "engine")
    binary = engine_binary(root)
    if not revision or not binary.is_file():
        return None
    stat = binary.stat()
    return f"{revision}:{stat.st_mtime_ns}:{stat.st_size}"


def oracle_request(card: dict[str, Any]) -> dict[str, Any]:
    faces = card.get("faces")
    return {
        "cardName": str(card.get("name", "")),
        "typeLine": str(card.get("typeLine", "")),
        "manaCost": card.get("manaCost"),
        "oracleText": card.get("oracleText"),
        "layout": card.get("layout"),
        "faces": faces if isinstance(faces, list) else [],
        # a planeswalker's printed loyalty, for the Engine's `startingLoyalty` marker; left out
        # otherwise, so other cards keep their cached rules
        **({"loyalty": card["loyalty"]} if card.get("loyalty") is not None else {}),
    }


def _card_faces(card: dict[str, Any]) -> list[dict[str, Any]]:
    faces = card.get("faces")
    return [face for face in faces if isinstance(face, dict)] if isinstance(faces, list) else []


def _has_power_toughness(face: dict[str, Any]) -> bool:
    return face.get("power") is not None and face.get("toughness") is not None


def _prints_power_toughness(type_line: object) -> bool:
    line = str(type_line or "").casefold()
    return "creature" in line or "vehicle" in line


def _faces_without_stats(faces: list[dict[str, Any]]) -> bool:
    """Whether a face lacks what its type prints. A planeswalker that transforms where it is
    (Garruk Relentless) keeps its counters: its other face prints no loyalty."""

    def walker(face: dict[str, Any]) -> bool:
        return "planeswalker" in str(face.get("typeLine", "")).casefold()

    front_loyalty = bool(faces) and walker(faces[0]) and faces[0].get("loyalty") is not None
    return any(
        (_prints_power_toughness(face.get("typeLine")) and not _has_power_toughness(face))
        or (walker(face) and face.get("loyalty") is None and not front_loyalty)
        for face in faces
    )


def requires_power_toughness(card: dict[str, Any]) -> bool:
    """A card whose front face prints them. Those of a creature on the back only (a Saga that
    becomes one) are its face's own, and the card has none."""
    type_line = str(card.get("typeLine", "")).casefold()
    if (
        bool(card.get("isToken"))
        or bool(card.get("isGamePiece"))
        or type_line.startswith(("token ", "emblem", "dungeon"))
    ):
        return False
    return _prints_power_toughness(type_line.split("//")[0])


def requires_loyalty(card: dict[str, Any]) -> bool:
    """A one-faced planeswalker card: it enters with its printed loyalty (CR 306.5b), and dies at
    once without it. The faces of a two-faced card state their own."""
    return (
        "planeswalker" in str(card.get("typeLine", "")).casefold()
        and not bool(card.get("isToken") or card.get("isGamePiece"))
        and not str(card.get("typeLine", "")).casefold().startswith(("token ", "emblem"))
        and not _two_faced(card)
    )


def _two_faced(card: dict[str, Any]) -> bool:
    return (
        bool(card.get("imageBackUri"))
        or "//" in str(card.get("name", ""))
        or "//" in str(card.get("typeLine", ""))
    )


def requires_face_characteristics(card: dict[str, Any]) -> bool:
    faces = _card_faces(card)
    faces_are_complete = (
        len(faces) >= 2 and bool(card.get("layout")) and not _faces_without_stats(faces)
    )
    return _two_faced(card) and not faces_are_complete


SITE_BATCH_SIZE = 500


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _request_site_characteristics(scryfall_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Printed P/T by Scryfall id from the DeepDeck site; unreachable means empty."""
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(scryfall_ids), SITE_BATCH_SIZE):
        batch = scryfall_ids[start : start + SITE_BATCH_SIZE]
        try:
            response = httpx.post(
                f"{platform_url()}/cards/cheapest-printings",
                json={"scryfallIds": batch},
                headers={"Accept": "application/json", "User-Agent": "DeepDeckLearner/0.2"},
                timeout=20.0,
            )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError):
            return found  # Scryfall stays the fallback for everything left.
        items = body.get("data") if isinstance(body, dict) else None
        for item in items if isinstance(items, list) else []:
            card = item.get("card") if isinstance(item, dict) else None
            source_id = str(item.get("sourceScryfallId") or "") if isinstance(item, dict) else ""
            if not isinstance(card, dict) or source_id not in batch:
                continue
            facts: dict[str, Any] = {"power": card.get("power"), "toughness": card.get("toughness")}
            if card.get("layout"):
                facts["layout"] = card["layout"]
            found[source_id] = facts
    return found


UNAVAILABLE_RETRY_SECONDS = 7 * 24 * 3600


def _recently_unavailable(cached: Any) -> bool:
    stamp = cached.get("unavailableAt") if isinstance(cached, dict) else None
    return isinstance(stamp, (int, float)) and time.time() - stamp < UNAVAILABLE_RETRY_SECONDS


def enrich_card_characteristics(root: Path, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill absent printed P/T and loyalty from Scryfall without trusting stale deck snapshots."""
    cards, unknown = complete_blank_cards(root, cards)
    if unknown:
        raise CardModelError(
            f"The deck lists cards without their type, cost or text, and they could not be looked up: "
            f"{', '.join(unknown[:5])}."
        )
    cache_path = root / ".deepdeck" / "scryfall-card-characteristics.json"
    try:
        raw_cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw_cache = {}
    cached_cards = (
        dict(raw_cache.get("cards", {}))
        if isinstance(raw_cache, dict)
        and raw_cache.get("schemaVersion") == "scryfall-card-characteristics/v1"
        and isinstance(raw_cache.get("cards"), dict)
        else {}
    )
    missing: dict[str, dict[str, Any]] = {}
    for card in cards:
        scryfall_id = str(card.get("scryfallId") or "").strip()
        cached = cached_cards.get(scryfall_id, {})
        cached_has_power_toughness = isinstance(cached, dict) and (
            cached.get("power") is not None and cached.get("toughness") is not None
        )
        cached_has_faces = isinstance(cached, dict) and (
            bool(cached.get("layout"))
            and len(_card_faces(cached)) >= 2
            and not _faces_without_stats(_card_faces(cached))
        )
        if _recently_unavailable(cached):
            continue  # Neither the site nor Scryfall knew it lately: do not ask every match.
        if scryfall_id and (
            (
                requires_power_toughness(card)
                and (card.get("power") is None or card.get("toughness") is None)
                and not cached_has_power_toughness
            )
            or (requires_face_characteristics(card) and not cached_has_faces)
            or (
                requires_loyalty(card)
                and card.get("loyalty") is None
                and not (isinstance(cached, dict) and cached.get("loyalty") is not None)
            )
        ):
            missing[scryfall_id] = card

    # The DeepDeck site serves printed P/T from its own card database; it has
    # no per-face data and no loyalty, so double-faced cards and planeswalkers still go to Scryfall.
    site_wanted = [
        card_id
        for card_id, card in missing.items()
        if not requires_face_characteristics(card)
        and not requires_loyalty(card)
        and _is_uuid(card_id)
    ]
    from_site: set[str] = set()
    for card_id, site_facts in _request_site_characteristics(site_wanted).items():
        if site_facts.get("power") is not None and site_facts.get("toughness") is not None:
            cached_cards[card_id] = site_facts
            from_site.add(card_id)
    scryfall_wanted = [card_id for card_id in missing if card_id not in from_site]

    # A deck-workspace card can carry a placeholder id ("workspace-card-0-Aether Vial"):
    # Scryfall answers a whole batch with 400 for one malformed id, so such cards are
    # asked by name and their answer is cached under the placeholder.
    by_name: dict[str, list[str]] = {}
    for card_id in scryfall_wanted:
        if not _is_uuid(card_id):
            name = str(missing[card_id].get("name") or "").strip()
            if name:
                by_name.setdefault(name.casefold(), []).append(card_id)
    requests = [{"id": card_id} for card_id in scryfall_wanted if _is_uuid(card_id)] + [
        {"name": str(missing[ids[0]].get("name")).strip()} for ids in by_name.values()
    ]

    scryfall_error: CardModelError | None = None
    for start in range(0, len(requests), 75):
        try:
            body = scryfall.post_collection(
                requests[start : start + 75],
                user_agent="DeepDeckLearner/0.2",
                timeout=30.0,
            )
        except (httpx.HTTPError, ValueError) as error:
            scryfall_error = CardModelError(
                f"Scryfall could not provide missing card characteristics: {error}"
            )
            scryfall_error.__cause__ = error
            break
        data = body.get("data")
        if not isinstance(data, list):
            scryfall_error = CardModelError(
                "Scryfall did not return the requested card characteristics."
            )
            break
        for result in data:
            if not isinstance(result, dict):
                continue
            scryfall_id = str(result.get("id") or "")
            power = result.get("power")
            toughness = result.get("toughness")
            faces = result.get("card_faces")
            if (power is None or toughness is None) and isinstance(faces, list):
                creature_face = next(
                    (
                        face
                        for face in faces
                        if isinstance(face, dict)
                        and "creature" in str(face.get("type_line", "")).casefold()
                    ),
                    None,
                )
                if isinstance(creature_face, dict):
                    power = creature_face.get("power")
                    toughness = creature_face.get("toughness")
            if scryfall_id:
                normalized_faces = [
                    {
                        "id": f"{scryfall_id}:{index}",
                        "name": str(face.get("name", "")),
                        "typeLine": str(face.get("type_line", "")),
                        "manaCost": face.get("mana_cost"),
                        "oracleText": face.get("oracle_text"),
                        "loyalty": face.get("loyalty"),
                        "power": face.get("power"),
                        "toughness": face.get("toughness"),
                    }
                    for index, face in enumerate(faces if isinstance(faces, list) else [])
                    if isinstance(face, dict)
                ]
                facts: dict[str, Any] = {
                    "power": power,
                    "toughness": toughness,
                }
                if result.get("loyalty") is not None:
                    facts["loyalty"] = str(result["loyalty"])
                if result.get("layout"):
                    facts["layout"] = result["layout"]
                if len(normalized_faces) >= 2:
                    facts["faces"] = normalized_faces
                cached_cards[scryfall_id] = facts
                for placeholder in by_name.get(str(result.get("name") or "").casefold(), []):
                    cached_cards[placeholder] = facts

    if scryfall_error is None:
        for card_id in missing:
            if card_id not in cached_cards:
                cached_cards[card_id] = {"unavailableAt": time.time()}
    if missing:
        _save_card_cache(
            cache_path,
            {"schemaVersion": "scryfall-card-characteristics/v1"},
            cached_cards,
            lambda saved: saved.get("schemaVersion") == "scryfall-card-characteristics/v1",
        )
    if scryfall_error is not None:
        # Cards the site already answered are cached above. Missing faces only make a
        # card less precise; a match stops below only when a printed P/T is still absent.
        logger.warning("%s", scryfall_error)

    enriched: list[dict[str, Any]] = []
    unresolved: list[str] = []
    without_loyalty: list[str] = []
    for card in cards:
        current = dict(card)
        facts = cached_cards.get(str(current.get("scryfallId") or ""), {})
        if requires_face_characteristics(current) and isinstance(facts, dict):
            if facts.get("layout"):
                current["layout"] = facts["layout"]
            if isinstance(facts.get("faces"), list) and len(facts["faces"]) >= 2:
                current["faces"] = facts["faces"]
        faces = _card_faces(current)
        if requires_power_toughness(current):
            if faces and not _has_power_toughness(current) and _has_power_toughness(faces[0]):
                current["power"] = faces[0]["power"]
                current["toughness"] = faces[0]["toughness"]
            if isinstance(facts, dict):
                if current.get("power") is None and facts.get("power") is not None:
                    current["power"] = facts["power"]
                if current.get("toughness") is None and facts.get("toughness") is not None:
                    current["toughness"] = facts["toughness"]
            if current.get("power") is None or current.get("toughness") is None:
                unresolved.append(str(current.get("name") or card_identifier(current)))
        if requires_loyalty(current) and current.get("loyalty") is None:
            if isinstance(facts, dict) and facts.get("loyalty") is not None:
                current["loyalty"] = facts["loyalty"]
            else:
                without_loyalty.append(str(current.get("name") or card_identifier(current)))
        enriched.append(current)
    if without_loyalty:
        names = ", ".join(sorted(set(without_loyalty))[:5])
        reason = f" ({scryfall_error})" if scryfall_error is not None else ""
        raise CardModelError(f"Missing printed loyalty for: {names}{reason}.")
    if unresolved:
        names = ", ".join(sorted(set(unresolved))[:5])
        reason = f" ({scryfall_error})" if scryfall_error is not None else ""
        raise CardModelError(f"Missing printed power/toughness for: {names}{reason}.")
    return enriched


def compile_oracle_rules(
    root: Path, engine_url: str, cards: list[dict[str, Any]]
) -> dict[str, list[Any]]:
    """Compile card text with the running Oracle, caching only for this Engine build."""
    signature = engine_signature(root)
    cache_path = root / ".deepdeck" / "oracle-card-rules.json"
    try:
        raw_cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw_cache = {}
    cache_matches = bool(
        signature
        and isinstance(raw_cache, dict)
        and raw_cache.get("schemaVersion") == "oracle-card-rules/v2"
        and raw_cache.get("engineBuild") == signature
        and isinstance(raw_cache.get("cards"), dict)
    )
    cached_cards: dict[str, Any] = dict(raw_cache.get("cards", {})) if cache_matches else {}
    compiled: dict[str, list[Any]] = {}
    missing: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}

    for card in cards:
        card_id = card_identifier(card)
        if not card_id:
            continue
        request = oracle_request(card)
        has_oracle_text = bool(request["oracleText"]) or any(
            isinstance(face, dict) and bool(face.get("oracleText")) for face in request["faces"]
        )
        if not has_oracle_text:
            existing = card.get("rules")
            if isinstance(existing, list):
                compiled[card_id] = existing
            continue
        cached = cached_cards.get(card_id)
        if (
            isinstance(cached, dict)
            and cached.get("request") == request
            and isinstance(cached.get("rules"), list)
        ):
            compiled[card_id] = list(cached["rules"])
        else:
            missing[card_id] = (card, request)

    def parse_rules(
        item: tuple[str, tuple[dict[str, Any], dict[str, Any]]],
    ) -> tuple[str, dict[str, Any], list[Any]]:
        card_id, (card, request) = item
        try:
            response = httpx.post(
                f"{engine_url.rstrip('/')}/oracle/rules",
                json=request,
                timeout=30.0,
            )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise CardModelError(
                f"Engine could not compile {card.get('name', card_id)}: {error}"
            ) from error
        rules = body.get("rules") if isinstance(body, dict) else None
        if not isinstance(rules, list):
            raise CardModelError(f"Engine did not return rules for {card.get('name', card_id)}.")
        return card_id, request, rules

    if missing:
        worker_count = min(8, len(missing))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            for card_id, request, rules in executor.map(parse_rules, missing.items()):
                compiled[card_id] = rules
                cached_cards[card_id] = {"request": request, "rules": rules}

    if signature and missing:
        _save_card_cache(
            cache_path,
            {"schemaVersion": "oracle-card-rules/v2", "engineBuild": signature},
            cached_cards,
            lambda saved: (
                saved.get("schemaVersion") == "oracle-card-rules/v2"
                and saved.get("engineBuild") == signature
            ),
        )

    cards_by_id = {card_identifier(card): card for card in cards if card_identifier(card)}
    for card_id, rules in compiled.items():
        faces = cards_by_id.get(card_id, {}).get("faces")
        if not isinstance(faces, list):
            continue
        for rule in rules:
            compiled_faces = rule.get("transformFaces") if isinstance(rule, dict) else None
            if not isinstance(compiled_faces, list):
                continue
            for compiled_face, source_face in zip(compiled_faces, faces, strict=False):
                if (
                    isinstance(compiled_face, dict)
                    and isinstance(source_face, dict)
                    and source_face.get("loyalty") is not None
                ):
                    compiled_face["loyalty"] = str(source_face["loyalty"])
    return compiled


def refresh_playtest_deck(
    root: Path,
    engine_url: str,
    version_id: str,
    cards: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    snapshot_path = root / ".deepdeck" / "decks" / f"{version_id}.json"
    try:
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        snapshot = {}
    snapshot_cards = snapshot.get("cards", []) if isinstance(snapshot, dict) else []
    cards = [with_readable_faces(card) for card in cards]
    sources = {
        card_identifier(card): with_readable_faces(card)
        for card in snapshot_cards
        if isinstance(card, dict) and card_identifier(card)
    }
    for card in cards:
        card_id = card_identifier(card)
        if card_id and card_id not in sources:
            sources[card_id] = card
    sources = {
        card_identifier(card): card
        for card in enrich_card_characteristics(root, list(sources.values()))
    }
    compiled = compile_oracle_rules(root, engine_url, list(sources.values()))
    refreshed: list[dict[str, Any]] = []
    for card in cards:
        current = dict(card)
        card_id = card_identifier(card)
        source = sources.get(card_id, {})
        if is_blank(current):  # Its type, cost and text were looked up above.
            current.update({name: source[name] for name in LOOKED_UP if name in source})
        if current.get("power") is None and source.get("power") is not None:
            current["power"] = source["power"]
        if current.get("toughness") is None and source.get("toughness") is not None:
            current["toughness"] = source["toughness"]
        if source.get("layout"):
            current["layout"] = source["layout"]
        if isinstance(source.get("faces"), list) and len(source["faces"]) >= 2:
            current["faces"] = source["faces"]
        rules = compiled.get(card_id)
        if isinstance(rules, list):
            current["rules"] = rules
        refreshed.append(current)
    return refreshed
