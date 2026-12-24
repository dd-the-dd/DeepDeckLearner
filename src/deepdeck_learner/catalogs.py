from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

from . import card_images, deck_legality, scryfall
from .card_kinds import playable_card_count
from .deck_visuals import deck_cover
from .jobs import is_loopback_url
from .league_connection import platform_url


class CatalogError(RuntimeError):
    pass


class CatalogAuthenticationError(CatalogError):
    pass


class CatalogNotFoundError(CatalogError):
    pass


def account_api_key() -> str:
    api_key = os.getenv("DEEPDECK_API_KEY", "").strip()
    if not api_key:
        raise CatalogAuthenticationError(
            "Add DEEPDECK_API_KEY to the project .env and restart DeepDeckLearner."
        )
    return api_key


def _platform_url() -> str:
    return platform_url()


def _data(response: httpx.Response) -> Any:
    if response.status_code in {401, 403}:
        raise CatalogAuthenticationError(
            "The saved Deep Deck League API key was rejected. "
            "Replace it with a new active agent key."
        )
    try:
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise CatalogError(f"The deck catalog request failed: {error}") from error
    if not isinstance(body, dict) or "data" not in body:
        raise CatalogError("The deck catalog returned an unsupported response.")
    return body["data"]


def platform_decks(search: str, game_format: str, page: int = 1) -> dict[str, Any]:
    if game_format not in {"legacy", "commander"}:
        raise CatalogError("Format must be legacy or commander.")
    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.get(
                f"{_platform_url()}/decks",
                params={
                    "page": page,
                    "page_size": 12,
                    "search": search.strip() or None,
                    "format": game_format,
                },
            )
    except httpx.HTTPError as error:
        raise CatalogError(f"The Deep Deck League deck catalog is unavailable: {error}") from error
    data = _data(response)
    if not isinstance(data, dict):
        raise CatalogError("The deck catalog did not return a page.")
    return data


def _snapshot_items(
    root: Path, formats: tuple[str, ...], search: str = ""
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Read each downloaded snapshot once: (summary without legality, deck), sorted."""
    normalized = search.strip().casefold()
    items: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for path in (root / ".deepdeck" / "decks").glob("*.json"):
        try:
            deck = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(deck, dict):
            continue
        game_format = str(deck.get("format", "")).casefold()
        if game_format not in formats:
            continue
        name = str(deck.get("name", "Local deck"))
        if normalized and normalized not in name.casefold():
            continue
        cards = deck.get("cards", [])
        summary = {
            "id": str(deck.get("id") or path.stem),
            "deckId": deck.get("deckId"),
            "name": name,
            "tags": deck.get("tags", []),
            "collections": deck.get("collections", []),
            "creator": deck.get("creator"),
            "version": int(deck.get("version", 1) or 1),
            "format": game_format,
            "colors": deck.get("colors", []),
            "playableCardCount": _playable_card_count(cards) if isinstance(cards, list) else 0,
            "cached": True,
            "coverCard": deck_cover(deck),
        }
        items.append((summary, deck))
    items.sort(key=lambda item: (str(item[0]["name"]).casefold(), -int(item[0]["version"])))
    return items


def _with_legality(root: Path, summary: dict[str, Any], deck: dict[str, Any]) -> dict[str, Any]:
    # A listing never waits on Scryfall: unknown cards come back as ``unchecked``
    # and are fetched in the background for the next listing.
    return {**summary, "legality": deck_legality.check(root, deck, fetch=False)}


def cached_decks(root: Path, search: str, game_format: str, page: int = 1) -> dict[str, Any]:
    """List downloaded deck snapshots when the hosted catalog is unavailable."""
    if game_format not in {"legacy", "commander"}:
        raise CatalogError("Format must be legacy or commander.")
    items = _snapshot_items(root, (game_format,), search)
    page_size = 12
    current_page = max(1, int(page))
    start = (current_page - 1) * page_size
    total_pages = max(1, (len(items) + page_size - 1) // page_size)
    return {
        "items": [_with_legality(root, *item) for item in items[start : start + page_size]],
        "pagination": {
            "page": current_page,
            "totalPages": total_pages,
            "hasNextPage": current_page < total_pages,
        },
        "source": "local-cache",
    }


def downloaded_decks(root: Path, game_format: str = "") -> list[dict[str, Any]]:
    if game_format and game_format not in {"legacy", "commander"}:
        raise CatalogError("Format must be legacy or commander.")
    formats = (game_format,) if game_format else ("legacy", "commander")
    return [
        {**_with_legality(root, *item), "playbook": _playbook_marker(root, item[0])}
        for item in _snapshot_items(root, formats)
    ]


def _playbook_marker(root: Path, summary: dict[str, Any]) -> dict[str, Any]:
    """The deck list's Playbook indicator: every Legacy or Commander deck, local, forked or imported from the
    League, is offered the shared playbook; `compiled` only says whether its generic playbook
    file exists (the full status, with rules changes, is read on the deck panel)."""
    if str(summary["format"]).lower() not in {"legacy", "commander"}:
        return {"offered": False}
    from deepdeck_examples.playbook.sources import playbook_path

    from .deck_playbooks import deck_playbook_directory

    try:
        folder = deck_playbook_directory(root, str(summary["id"]))
    except ValueError:
        return {"offered": False}
    return {"offered": True, "compiled": playbook_path(folder, str(summary["id"]), None).is_file()}


@lru_cache(maxsize=256)
def _public_deck_cover(api_url: str, version_id: str) -> dict[str, Any] | None:
    with httpx.Client(timeout=8.0) as client:
        response = client.get(f"{api_url}/decks/{version_id}")
    data = _data(response)
    return deck_cover(data) if isinstance(data, dict) else None


def deck_cover_presentation(root: Path, version_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", version_id):
        raise CatalogNotFoundError("Unknown deck version.")
    path = root / ".deepdeck" / "decks" / f"{version_id}.json"
    if path.is_file():
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            cover = deck_cover(snapshot) if isinstance(snapshot, dict) else None
        except (OSError, ValueError) as error:
            raise CatalogError("The downloaded deck artwork could not be read.") from error
    else:
        try:
            cover = _public_deck_cover(_platform_url(), version_id)
        except httpx.HTTPError as error:
            raise CatalogError("Deck artwork is temporarily unavailable.") from error
    return {"versionId": version_id, "coverCard": cover}


def cached_deck_download(root: Path, version_id: str) -> dict[str, Any] | None:
    target = root / ".deepdeck" / "decks" / f"{version_id.strip()}.json"
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    cards = data.get("cards", []) if isinstance(data, dict) else []
    if not isinstance(cards, list):
        return None
    return {
        "versionId": version_id,
        "name": str(data.get("name", "Training deck")),
        "format": data.get("format"),
        "cardCount": _playable_card_count(cards),
        "rawCardCount": data.get("cardCount", len(cards)),
        "path": str(target),
        "cached": True,
    }


def _playable_card_count(cards: list[Any]) -> int:
    return playable_card_count(cards)


def download_platform_deck(root: Path, version_id: str) -> dict[str, Any]:
    deck_id = version_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", deck_id):
        raise CatalogError("A valid deck version is required.")
    try:
        with httpx.Client(timeout=20.0) as client:
            response = client.get(
                f"{_platform_url()}/decks/{deck_id}",
            )
    except httpx.HTTPError as error:
        raise CatalogError(f"The Deep Deck League deck download is unavailable: {error}") from error
    data = _data(response)
    if not isinstance(data, dict) or not isinstance(data.get("cards"), list):
        raise CatalogError("The deck snapshot did not contain a card list.")
    target = root / ".deepdeck" / "decks" / f"{deck_id}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = target.with_suffix(".pending")
    pending.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    pending.replace(target)
    return {
        "versionId": deck_id,
        "name": str(data.get("name", "Training deck")),
        "format": data.get("format"),
        "cardCount": _playable_card_count(data["cards"]),
        "rawCardCount": data.get("cardCount", 0),
        "path": str(target),
    }


def local_deck_presentation(root: Path, version_id: str) -> dict[str, Any]:
    """Return the downloaded printing metadata used only to render a local game."""
    deck_id = version_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", deck_id):
        raise CatalogNotFoundError("The local deck snapshot was not found.")
    target = root / ".deepdeck" / "decks" / f"{deck_id}.json"
    try:
        snapshot = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise CatalogNotFoundError("Download this deck again before playtesting.") from error
    except (OSError, ValueError) as error:
        raise CatalogError("The local deck snapshot could not be read.") from error
    raw_cards = snapshot.get("cards", []) if isinstance(snapshot, dict) else []
    if not isinstance(raw_cards, list):
        raise CatalogError("The local deck snapshot has no card list.")

    cards: list[dict[str, Any]] = []
    for raw in raw_cards:
        if not isinstance(raw, dict):
            continue
        card_id = str(
            raw.get("cardId") or raw.get("printingId") or raw.get("scryfallId") or ""
        ).strip()
        name = str(raw.get("name", "")).strip()
        if not card_id or not name:
            continue
        type_line = str(raw.get("typeLine", ""))
        image_front = str(raw.get("imageUri") or raw.get("imageUrl") or "")
        image_back = str(raw.get("imageBackUri") or raw.get("urlBack") or "")
        is_token = bool(raw.get("isToken")) or type_line.casefold().startswith("token ")
        card: dict[str, Any] = {
            "id": card_id,
            "imageUrl": image_front,
            "isGamePiece": bool(raw.get("isGamePiece")) or is_token,
            "isToken": is_token,
            "manaCost": raw.get("manaCost") or "",
            "name": name,
            "oracleId": raw.get("oracleId"),
            "oracleText": raw.get("oracleText") or "",
            "power": raw.get("power"),
            "printingId": raw.get("printingId"),
            "quantity": raw.get("quantity", 1),
            "scryfallId": raw.get("scryfallId"),
            "section": raw.get("section") or "main",
            "toughness": raw.get("toughness"),
            "typeLine": type_line,
            "urlBack": image_back,
            "urlFront": image_front,
        }
        if raw.get("flavorName"):
            card["flavorName"] = raw["flavorName"]
        if isinstance(raw.get("relatedTokens"), list):
            card["relatedTokens"] = raw["relatedTokens"]

        face_names = [part.strip() for part in name.split("//") if part.strip()]
        if len(face_names) > 1:
            card["faces"] = [
                {
                    "id": f"{card_id}:face:{index}",
                    "imageUrl": image_back if index == 1 and image_back else image_front,
                    "name": face_name,
                    "urlFront": image_back if index == 1 and image_back else image_front,
                }
                for index, face_name in enumerate(face_names)
            ]
        cards.append(card)
    return {
        "versionId": deck_id,
        "name": str(snapshot.get("name", "Local deck")),
        "cards": cards,
    }


def scryfall_image(image_path: str, root: Path | None = None) -> tuple[bytes, str]:
    """Card art for Pixi WebGL textures: memory, then ``<root>`` disk cache, then Scryfall."""
    try:
        return card_images.image_cache(root).get(image_path)
    except card_images.CardImageError as error:
        raise CatalogError(str(error)) from error


@lru_cache(maxsize=512)
def scryfall_card_artwork(
    name: str, is_token: bool = False, power: str = "", toughness: str = ""
) -> dict[str, Any] | None:
    """Resolve missing *visible* card art, never hidden slots or arbitrary URLs.

    Selected deck printings remain authoritative. This bounded metadata-only
    fallback covers generated tokens and cards not present in a deck snapshot.
    """
    name = name.strip()
    if not 1 <= len(name) <= 150 or any(c in name for c in "\r\n\0"):
        raise CatalogError("Invalid card artwork name.")
    if re.match(r"^(?:hidden|unknown)(?:\s|:|$)", name, re.I):
        raise CatalogError("Concealed card identities cannot be resolved.")
    if len(power) > 12 or len(toughness) > 12:
        raise CatalogError("Invalid token characteristics.")
    if is_token:
        name = re.sub(r"\s+token$", "", name, flags=re.I)
    try:
        response = httpx.get(
            "https://api.scryfall.com/cards/search"
            if is_token
            else "https://api.scryfall.com/cards/named",
            params={
                "q": f"!{json.dumps(name)} t:token",
                "include_extras": "true",
                "unique": "cards",
            }
            if is_token
            else {"exact": name},
            headers={"Accept": "application/json", "User-Agent": "DeepDeckLearner/0.2"},
            timeout=10.0,
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise CatalogError("Card artwork lookup is temporarily unavailable.") from error
    candidates = body.get("data", []) if is_token and isinstance(body, dict) else [body]
    candidates = [c for c in candidates if isinstance(c, dict)]
    candidates.sort(
        key=lambda c: (
            (str(c.get("power", "")) == power) + (str(c.get("toughness", "")) == toughness)
        ),
        reverse=True,
    )
    for card in candidates:
        artwork = _scryfall_card_artwork_entry(card, name, is_token)
        if artwork is not None:
            return artwork
    return None


def _scryfall_card_artwork_entry(
    card: dict[str, Any], name: str, is_token: bool
) -> dict[str, Any] | None:
    """The artwork of one Scryfall card object, only from ``cards.scryfall.io``."""
    faces = [face for face in card.get("card_faces") or [] if isinstance(face, dict)]
    image = (card.get("image_uris") or {}).get("normal")
    if not image and faces:
        # Transform, modal and reversible cards may only have face images.
        face = next(
            (f for f in faces if str(f.get("name", "")).casefold() == name.casefold()), faces[0]
        )
        image = (face.get("image_uris") or {}).get("normal")
    if not isinstance(image, str) or not image.startswith("https://cards.scryfall.io/"):
        return None
    return {
        "name": card.get("name", name),
        "imageUrl": image,
        "scryfallId": card.get("id"),
        "isToken": is_token,
        "urlBack": (
            (faces[1].get("image_uris") or {}).get("normal", "") if len(faces) > 1 else ""
        ),
    }


MAX_ARTWORK_BATCH = 128
_COLLECTION_BATCH = 75
_artwork_by_name: dict[str, dict[str, Any] | None] = {}
_ARTWORK_BY_NAME_LIMIT = 4096


def _position_card_artwork(root: Path | None, name: str) -> dict[str, Any] | None:
    """Artwork a position already resolved on this computer (no Scryfall call)."""
    if root is None:
        return None
    try:
        raw = json.loads((root / ".deepdeck" / "position-cards.json").read_text(encoding="utf-8"))
        entry = raw["cards"].get(name.casefold())
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return None
    image = entry.get("imageUrl") if isinstance(entry, dict) else None
    if not isinstance(image, str) or not image.startswith("https://cards.scryfall.io/"):
        return None
    return {
        "name": entry.get("name", name),
        "imageUrl": image,
        "scryfallId": entry.get("scryfallId") or entry.get("printingId"),
        "isToken": False,
        "urlBack": entry.get("urlBack", "") if isinstance(entry.get("urlBack"), str) else "",
    }


def scryfall_cards_artwork(
    requests: list[dict[str, Any]], root: Path | None = None
) -> list[dict[str, Any] | None]:
    """Artwork for many visible cards at once, in request order (``None``: not found).

    Each request is ``{name, token, power, toughness}`` and passes the same checks as
    :func:`scryfall_card_artwork`. Cards are looked up together through Scryfall's
    collection endpoint (75 names per paced call) instead of one call per name; tokens
    keep their search, and names a position already resolved here need no call at all.
    """
    if len(requests) > MAX_ARTWORK_BATCH:
        raise CatalogError("Too many cards in one artwork request.")
    results: list[dict[str, Any] | None] = [None] * len(requests)
    wanted: dict[str, list[int]] = {}
    for index, request in enumerate(requests):
        if not isinstance(request, dict):
            raise CatalogError("Invalid card artwork request.")
        name = str(request.get("name", "")).strip()
        power, toughness = str(request.get("power", "")), str(request.get("toughness", ""))
        if not 1 <= len(name) <= 150 or any(c in name for c in "\r\n\0"):
            raise CatalogError("Invalid card artwork name.")
        if re.match(r"^(?:hidden|unknown)(?:\s|:|$)", name, re.I):
            raise CatalogError("Concealed card identities cannot be resolved.")
        if len(power) > 12 or len(toughness) > 12:
            raise CatalogError("Invalid token characteristics.")
        if request.get("token"):
            results[index] = scryfall_card_artwork(name, True, power, toughness)
            continue
        key = name.casefold()
        if key in _artwork_by_name:
            results[index] = _artwork_by_name[key]
            continue
        local = _position_card_artwork(root, name)
        if local is not None:
            _remember_artwork(key, local)
            results[index] = local
            continue
        wanted.setdefault(name, []).append(index)
    names = list(wanted)
    for start in range(0, len(names), _COLLECTION_BATCH):
        batch = names[start : start + _COLLECTION_BATCH]
        try:
            body = scryfall.post_collection(
                # A two-faced card is asked by its front face ("Front // Back" is not found).
                [{"name": name.split(" // ")[0]} for name in batch],
                user_agent="DeepDeckLearner/0.2",
                timeout=30.0,
            )
        except httpx.HTTPError as error:
            raise CatalogError("Card artwork lookup is temporarily unavailable.") from error
        found: dict[str, dict[str, Any]] = {}
        for card in body.get("data", []):
            if not isinstance(card, dict) or not isinstance(card.get("name"), str):
                continue
            faces = [face for face in card.get("card_faces") or [] if isinstance(face, dict)]
            for card_name in [card["name"], *[str(face.get("name", "")) for face in faces]]:
                if card_name and card_name.casefold() not in found:
                    artwork = _scryfall_card_artwork_entry(card, card_name, False)
                    if artwork is not None:
                        found[card_name.casefold()] = artwork
        for name in batch:
            artwork = found.get(name.casefold()) or found.get(name.split(" // ")[0].casefold())
            # Only a definite answer is kept: a failed call above raised before this.
            _remember_artwork(name.casefold(), artwork)
            for index in wanted[name]:
                results[index] = artwork
    return results


def _remember_artwork(key: str, artwork: dict[str, Any] | None) -> None:
    if len(_artwork_by_name) >= _ARTWORK_BY_NAME_LIMIT:
        _artwork_by_name.pop(next(iter(_artwork_by_name)))
    _artwork_by_name[key] = artwork


@lru_cache(maxsize=256)
def scryfall_card_names(query: str) -> list[str]:
    """Return Scryfall autocomplete names without exposing any game-zone contents."""
    normalized = query.strip()
    if len(normalized) < 2:
        return []
    if len(normalized) > 100 or any(character in "\r\n\0" for character in normalized):
        raise CatalogError("Invalid card-name search.")
    try:
        response = httpx.get(
            "https://api.scryfall.com/cards/autocomplete",
            params={"q": normalized, "include_extras": "false"},
            headers={
                "Accept": "application/json",
                "User-Agent": "DeepDeckLearner/0.2",
            },
            timeout=10.0,
        )
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise CatalogError(f"The Scryfall card-name search failed: {error}") from error
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise CatalogError("Scryfall returned an unsupported autocomplete response.")
    return [name for name in data[:25] if isinstance(name, str) and name.strip()]


def active_competitions() -> dict[str, Any]:
    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.get(
                f"{_platform_url()}/agents/catalog/competitions",
                headers={"Authorization": f"Bearer {account_api_key()}"},
                params={"status": "active", "page": 1, "page_size": 100},
            )
    except httpx.HTTPError as error:
        raise CatalogError(
            f"The Deep Deck League competition catalog is unavailable: {error}"
        ) from error
    data = _data(response)
    if not isinstance(data, dict):
        raise CatalogError("The competition catalog did not return a page.")
    return data


def local_legal_decks(engine_url: str, game_format: str) -> list[dict[str, str]]:
    if not is_loopback_url(engine_url):
        raise CatalogError("Local deck discovery requires a loopback Engine URL.")
    if game_format not in {"legacy", "commander"}:
        raise CatalogError("Format must be legacy or commander.")
    try:
        response = httpx.post(
            f"{engine_url.rstrip('/')}/game/decks/legal",
            json={"gameMode": game_format, "openingHandSize": 7},
            timeout=20.0,
        )
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise CatalogError(f"The local Engine deck catalog failed: {error}") from error
    if body.get("schemaVersion") != "mtg-legal-deck-catalog/v1":
        raise CatalogError("The local Engine returned an unsupported deck catalog.")
    decks = body.get("decks")
    if not isinstance(decks, list):
        raise CatalogError("The local Engine deck catalog has no deck list.")
    return [deck for deck in decks if isinstance(deck, dict)]
