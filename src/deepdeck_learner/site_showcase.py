"""Send one finished match of a local tournament to the site, as a draft.

The site shows a filmed tournament one match at a time: a draft stays invisible
until an administrator publishes it there. This module decides what leaves the
computer. A recording holds much more than the table (agent reasoning, audit,
seeds, local ids): only the fields listed here are copied, everything else stays.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from .league_account import (
    LeagueAccountError,
    deck_sync_client,
    platform_url,
    request,
)

SCHEMA = "mtg-showcase-replay/v1"
MAX_COMPRESSED = 4 * 1024 * 1024
CARD_IMAGES = "https://cards.scryfall.io/"

STATE_VALUES = (
    "activePlayer",
    "priorityPlayer",
    "turnNumber",
    "step",
    "phase",
    "status",
    "gameMode",
    "combat",
    "ruleModifiers",
)
OUTCOME_VALUES = ("winner", "losers", "reason", "turnNumber")
EVENT_VALUES = ("kind", "sequence", "playerId", "turnNumber", "step", "cardInstanceId")
EVENT_DETAILS = ("cardName", "stackId", "selected", "targets", "amount")
PLAYER_VALUES = (
    "id",
    "life",
    "poisonCounters",
    "energyCounters",
    "hasLost",
    "manaPool",
    "commanderDamageTaken",
    "landsPlayedThisTurn",
)
ZONES = ("library", "hand", "battlefield", "graveyard", "exile", "commandZone")
STACK_VALUES = ("id", "controller", "abilityKind", "targets", "cantBeCountered")
CARD_VALUES = (
    "instanceId",
    "owner",
    "controller",
    "tapped",
    "damageMarked",
    "flags",
    "summoningSick",
    "powerModifier",
    "toughnessModifier",
    "counters",
    "attachedTo",
    "isToken",
    "chosenValues",
    "keywords",
)
DEFINITION_VALUES = (
    "id",
    "name",
    "manaCost",
    "typeLine",
    "power",
    "toughness",
    "isToken",
    "isGamePiece",
)
ART_TEXTS = ("name", "flavorName", "manaCost", "typeLine", "oracleText", "layout")
ART_IMAGES = ("imageUrl", "urlFront", "urlBack")

# The last net: whatever a whitelisted field holds, these never leave the computer.
_LOCAL = re.compile(
    r"(?<![A-Za-z])[A-Za-z]:[\\/]|localdeck-|programmatic-|\.deepdeck|127\.0\.0\.1|localhost"
)


def _pick(value: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in keys if value.get(key) is not None}


def _objects(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _card(card: Any) -> dict[str, Any] | None:
    # A hidden card is recorded as `null`: it stays one, so the counts are right.
    if not isinstance(card, dict):
        return None
    definition = _pick(card.get("definition"), DEFINITION_VALUES)
    return {**_pick(card, CARD_VALUES), "definition": {**definition, "rules": []}}


def _state(state: dict[str, Any], names: list[str]) -> dict[str, Any]:
    players = [
        {
            **_pick(player, PLAYER_VALUES),
            "name": name,
            **{zone: [_card(card) for card in player.get(zone) or []] for zone in ZONES},
        }
        for player, name in zip(_objects(state.get("players")), names, strict=True)
    ]
    stack = [
        {**_pick(item, STACK_VALUES), "card": _card(item.get("card"))}
        for item in _objects(state.get("stack"))
    ]
    events = [
        {**_pick(event, EVENT_VALUES), "detail": _pick(event.get("detail"), EVENT_DETAILS)}
        for event in _objects(state.get("events"))
    ]
    shown = {**_pick(state, STATE_VALUES), "players": players, "stack": stack, "events": events}
    if outcome := _pick(state.get("outcome"), OUTCOME_VALUES):
        shown["outcome"] = outcome
    return shown


def _art(card: Any, *, faces: bool = True) -> dict[str, Any]:
    if not isinstance(card, dict):
        return {}
    art: dict[str, Any] = {
        key: card[key] for key in ART_TEXTS if isinstance(card.get(key), str) and card[key]
    }
    for key in ART_IMAGES:
        if isinstance(card.get(key), str) and card[key].startswith(CARD_IMAGES):
            art[key] = card[key]
    for key in ("power", "toughness"):
        if isinstance(card.get(key), (str, int)):
            art[key] = card[key]
    for key in ("isToken", "isGamePiece"):
        if card.get(key) is True:
            art[key] = True
    if faces and (sides := [_art(face, faces=False) for face in _objects(card.get("faces"))]):
        art["faces"] = sides
    return art


def _plain_name(name: object) -> str:
    return re.sub(r"\s+token$", "", " ".join(str(name or "").split()).lower())


def _catalog(catalog: Any, frames: list[dict[str, Any]]) -> dict[str, Any]:
    """The art of the cards somebody saw: an unseen part of a decklist stays private."""
    ids: set[str] = set()
    names: set[str] = set()
    for frame in frames:
        state = frame["observableState"]["state"]
        cards = [card for player in state["players"] for zone in ZONES for card in player[zone]]
        for card in [*cards, *(item["card"] for item in state["stack"])]:
            if card:
                ids.add(str(card["definition"].get("id")))
                names.add(_plain_name(card["definition"].get("name")))
    names.discard("")
    seen: dict[str, Any] = {}
    for key, card in (catalog if isinstance(catalog, dict) else {}).items():
        # `player-1:token-art:…` repeats a token for a seat name these recordings do not use.
        if key.startswith("player-") or not isinstance(card, dict):
            continue
        if key in ids or _plain_name(card.get("name")) in names:
            seen[key] = _art(card)
    return seen


def public_replay(view: Any, game_id: str, names: list[str]) -> dict[str, Any]:
    """The replay the site shows, from the table views the Learner's own player displays."""
    states = _objects(view.get("states")) if isinstance(view, dict) else []
    if not states:
        raise ValueError("This match has no recording to send.")
    if any(len(_objects(state.get("players"))) != len(names) for state in states):
        raise ValueError("This recording does not have the two players of the match.")
    frames = [
        {
            "sequenceNumber": number,
            "seat": 0,
            "observableState": {"state": _state(state, names)},
        }
        for number, state in enumerate(states, start=1)
    ]
    return {
        "schemaVersion": SCHEMA,
        "game": {"id": game_id},
        "spectator": False,
        "cardCatalog": _catalog(view.get("cardCatalog"), frames),
        "decisions": frames,
    }


def slug_of(competition: dict[str, Any]) -> str:
    """The tournament's address on the site: readable, and always the same for this tournament."""
    text = unicodedata.normalize("NFKD", competition["name"]).encode("ascii", "ignore").decode()
    words = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-")
    mark = hashlib.sha256(str(competition["id"]).encode()).hexdigest()[:6]
    return f"{words or 'tournament'}-{mark}"


def unsupported(competition: dict[str, Any]) -> str:
    """Why the site cannot show this tournament, or nothing."""
    parameters = competition.get("parameters") or {}
    if competition.get("type") != "single" or competition.get("format") == "commander":
        return "The site shows two-player, single-elimination tournaments only."
    if parameters.get("reseed"):
        return "The site shows fixed brackets only: this one pairs its players again every round."
    if int(parameters.get("playoffWins") or 1) != 1:
        return "The site shows brackets of single matches only, not series."
    if any(entrant.get("kind") == "human" for entrant in competition["entrants"]):
        return "The site shows tournaments played by AI agents only."
    return ""


def bracket_of(competition: dict[str, Any]) -> list[dict[str, Any]]:
    """Who meets whom, without any result."""

    def source(value: Any) -> dict[str, str] | None:
        if isinstance(value, dict):
            return {"winnerOf": value["match"]}
        return {"entrant": value} if value else None

    slots: dict[int, int] = {}
    bracket = []
    for match in competition["matches"]:
        number = match["round"]
        slot = slots.get(number, 0)
        slots[number] = slot + 1
        sources = [source(value) for value in match["sources"]]
        bracket.append({"key": match["id"], "round": number, "slot": slot, "sources": sources})
    return bracket


def _public_entrant(entrant: dict[str, Any], deck_names: dict[str, str]) -> dict[str, Any]:
    persona = entrant.get("persona") or {}
    return {
        "key": entrant["id"],
        "name": entrant["name"],
        "deckName": deck_names[entrant["id"]],
        **({"country": persona["country"]} if persona.get("country") else {}),
    }


def draft_of(
    competition: dict[str, Any], match_id: str, view: Any, deck_names: dict[str, str]
) -> tuple[str, dict[str, Any]]:
    """The tournament's address and everything that is sent for one match."""
    if reason := unsupported(competition):
        raise ValueError(reason)
    match = next((item for item in competition["matches"] if item["id"] == match_id), None)
    if match is None:
        raise KeyError(match_id)
    if match["status"] != "done" or not match.get("winner") or not match.get("score"):
        raise ValueError("Only a finished match with a result can be sent.")
    if not match.get("replayId"):
        raise ValueError("This match has no recording to send.")
    slug = slug_of(competition)
    names = {entrant["id"]: entrant["name"] for entrant in competition["entrants"]}
    replay = public_replay(view, f"{slug}:{match_id}", [names[key] for key in match["players"]])
    text = json.dumps(replay, ensure_ascii=False, separators=(",", ":"))
    entrants = [_public_entrant(entrant, deck_names) for entrant in competition["entrants"]]
    if _LOCAL.search(text) or _LOCAL.search(json.dumps(entrants, ensure_ascii=False)):
        raise ValueError(
            "This match still holds a private value of this computer. Nothing was sent."
        )
    packed = gzip.compress(text.encode(), 9, mtime=0)
    if len(packed) > MAX_COMPRESSED:
        raise ValueError("This recording is too long for the site (4 MB compressed at most).")
    return slug, {
        "tournament": {
            "title": competition["name"],
            "format": competition.get("format") or "legacy",
            "entrants": entrants,
            "bracket": bracket_of(competition),
        },
        "players": match["players"],
        "score": match["score"],
        "winner": match["winner"],
        "replayGzip": base64.b64encode(packed).decode(),
    }


def _page(slug: str) -> str:
    return f"{platform_url().split('/api/')[0]}/tournaments/{slug}"


def site_status(root: Path, competition: dict[str, Any]) -> dict[str, Any]:
    """What the site already holds. Not available to anybody but a site administrator."""
    slug = slug_of(competition)
    try:
        with deck_sync_client(root) as client:
            known = request(client, "GET", "admin/showcase-tournaments")["items"]
            sent = (
                request(client, "GET", f"admin/showcase-tournaments/{slug}")["sent"]
                if any(item["slug"] == slug for item in known)
                else {}
            )
    except (LeagueAccountError, KeyError, TypeError):
        # No account, not an administrator, or a site without this feature.
        return {"available": False}
    matches = {
        key: {"state": item["state"], "sentAt": item["sentAt"]} for key, item in sent.items()
    }
    return {
        "available": True,
        "reason": unsupported(competition),
        "url": _page(slug) if sent else None,
        "matches": matches,
    }


def send_match(
    root: Path,
    competition: dict[str, Any],
    match_id: str,
    view: Any,
    deck_names: dict[str, str],
) -> dict[str, Any]:
    slug, draft = draft_of(competition, match_id, view, deck_names)
    with deck_sync_client(root) as client:
        request(client, "PUT", f"admin/showcase-tournaments/{slug}/matches/{match_id}/draft", draft)
    return {"match": match_id, "state": "draft", "url": _page(slug)}
