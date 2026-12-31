"""Cards saved without their printed characteristics.

A deck draft of the site can list cards by name and picture only: no type line, no mana cost,
no text. Sent as they are, the Engine knows nothing about them. They are looked up by name.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from . import scryfall
from .card_kinds import auxiliary_flags

_FACTS = ("typeLine", "manaCost", "oracleText", "power", "toughness", "loyalty")
LOOKED_UP = (*_FACTS, "name", "layout", "manaValue", "colors", "colorIdentity", "faces", "isToken", "isGamePiece")

_memory: dict[Path, tuple[int, dict[str, dict[str, Any]]]] = {}


def is_blank(card: dict[str, Any]) -> bool:
    """A card, not a token or a loose game piece, whose type line is missing."""
    return not (
        str(card.get("typeLine") or "").strip() or card.get("isToken") or card.get("isGamePiece")
    )


def _key(card: dict[str, Any]) -> str:
    # A two-faced card is asked by its front face ("Front // Back" is not found).
    return str(card.get("name") or "").split(" // ")[0].strip().casefold()


def card_facts(card: dict[str, Any]) -> dict[str, Any]:
    """What a Scryfall card prints, in the Learner's own field names. A card whose cost and text
    are only on its faces takes those of its front face."""
    def printed(face: dict[str, Any]) -> dict[str, Any]:
        return {
            "typeLine": str(face.get("type_line") or ""),
            "manaCost": face.get("mana_cost") or "",
            "oracleText": face.get("oracle_text") or "",
            "power": face.get("power"),
            "toughness": face.get("toughness"),
            "loyalty": face.get("loyalty"),
        }

    faces = [face for face in card.get("card_faces") or [] if isinstance(face, dict)]
    facts = printed(card)
    if faces:
        front = printed(faces[0])
        facts.update({name: facts[name] or front[name] for name in _FACTS})
        facts["name"] = str(card.get("name") or "")
    facts.update(
        layout=card.get("layout"),
        manaValue=card.get("cmc") or 0,
        colors=card.get("colors") or (faces[0].get("colors") if faces else None) or [],
        colorIdentity=card.get("color_identity") or [],
    )
    if len(faces) >= 2:
        facts["faces"] = [
            {"id": f"{card.get('id')}:{index}", "name": str(face.get("name") or ""), **printed(face)}
            for index, face in enumerate(faces)
        ]
    return facts


def with_readable_faces(card: dict[str, Any]) -> dict[str, Any]:
    """A two-faced card saved with Scryfall's own face fields (`mana_cost`, `type_line`), which
    the Engine does not read: without its cost, the card could never be cast."""
    faces = card.get("faces")
    if not isinstance(faces, list) or not any(
        isinstance(face, dict) and "type_line" in face and "typeLine" not in face for face in faces
    ):
        return card
    facts = card_facts({"id": card.get("scryfallId"), "name": card.get("name"), "card_faces": faces})
    missing = {name: facts[name] for name in (*_FACTS, "colors") if not card.get(name)}
    return {**card, **missing, "faces": facts.get("faces", faces)}


def _as_token(card: dict[str, Any]) -> dict[str, Any]:
    """A token saved among the cards of a draft: its own related tokens name and describe it."""
    option = card.get("selectedOption")
    related = option.get("relatedTokens") if isinstance(option, dict) else None
    for token in related if isinstance(related, list) else []:
        if (
            isinstance(token, dict)
            and token.get("isToken")
            and token.get("typeLine")
            and _key(token) == _key(card)
        ):
            facts = {name: token.get(name) for name in (*_FACTS, "layout", "colors", "colorIdentity")}
            return {**card, **facts, "isToken": True, "isGamePiece": True}
    return card


def _with_flags(card: dict[str, Any]) -> dict[str, Any]:
    """A token or helper card is only recognised once its type is known: without its flag, the
    Engine counts it as a card of the deck."""
    token, piece = auxiliary_flags(card)
    return {**card, "isToken": token, "isGamePiece": True} if piece else card


def _lookup(names: list[str]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(names), 75):
        body = scryfall.post_collection(
            [{"name": name} for name in names[start : start + 75]],
            user_agent="DeepDeckLearner/0.2",
            timeout=30.0,
        )
        for card in body.get("data") or []:
            if isinstance(card, dict) and card.get("type_line"):
                found[_key(card)] = card_facts(card)
    return found


def _remembered(root: Path) -> dict[str, dict[str, Any]]:
    """The facts already looked up on this computer, read again only when the file changes."""
    path = root / ".deepdeck" / "blank-card-facts.json"
    try:
        stamp = path.stat().st_mtime_ns
        if _memory.get(path, (None,))[0] != stamp:
            known = json.loads(path.read_text(encoding="utf-8"))
            _memory[path] = (stamp, known if isinstance(known, dict) else {})
        return _memory[path][1]
    except (OSError, ValueError):
        return {}


def with_known_facts(root: Path, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cards with the facts this computer already knows, under the name they were saved with.
    Never waits on Scryfall."""
    if not any(isinstance(card, dict) and is_blank(card) for card in cards):
        return cards
    known = _remembered(root)
    return [
        {**card, **known[_key(card)], "name": card["name"]}
        if isinstance(card, dict) and is_blank(card) and _key(card) in known
        else card
        for card in cards
    ]


def deck_colors(root: Path, deck: dict[str, Any]) -> list[str]:
    """A deck's colors, as the League counts them: the printed colors of the cards it plays,
    sideboard included. Its saved colors when the cards tell nothing."""
    cards = deck.get("cards")
    values: set[Any] = set()
    for card in with_known_facts(root, cards) if isinstance(cards, list) else []:
        if (
            not isinstance(card, dict)
            or card.get("section") == "considering"
            or any(auxiliary_flags(card))
        ):
            continue
        printed = card.get("colors")
        # Decks saved by older versions only hold the color identity.
        printed = printed if isinstance(printed, list) else card.get("colorIdentity")
        values.update(printed if isinstance(printed, list) else [])
    saved = deck.get("colors")
    return [color for color in "WUBRG" if color in values] or (
        saved if isinstance(saved, list) else []
    )


def complete_blank_cards(root: Path, cards: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """The cards with the missing characteristics filled in, and the names still unknown."""
    cards = [_as_token(card) if is_blank(card) else card for card in cards]
    wanted = {_key(card) for card in cards if is_blank(card)}
    if not wanted:
        return cards, []
    path = root / ".deepdeck" / "blank-card-facts.json"
    try:
        known = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    known = known if isinstance(known, dict) else {}
    missing = sorted(name for name in wanted if name and name not in known)
    if missing:
        try:
            found = _lookup(missing)
        except (httpx.HTTPError, ValueError):
            found = {}  # Offline: the names left are reported below.
        if found:
            known.update(found)
            path.parent.mkdir(parents=True, exist_ok=True)
            pending = path.with_suffix(".pending")
            pending.write_text(json.dumps(known, sort_keys=True), encoding="utf-8")
            pending.replace(path)
    completed = [
        _with_flags({**card, **known[_key(card)]})
        if is_blank(card) and _key(card) in known
        else card
        for card in cards
    ]
    unknown = sorted({str(card.get("name") or "?") for card in completed if is_blank(card)})
    return completed, unknown
