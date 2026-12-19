"""Game positions: start a local table from a set position read from a user folder.

A position file (`docs/game-positions.md`) lists, for two players, the cards in each zone,
life, the turn, the step and a goal. The Learner ships no position: the user chooses a
folder in the Play tab and the Learner lists the `.json` files directly inside it. A file
is read only through `position_path`, which refuses any name that would leave the folder.

`prepare_position` turns a file into what a local table needs: one setup deck per player
(the named cards, resolved like deck cards, with their Oracle rules compiled by the
running Engine) and the Engine's `position` request, keyed by the table's player ids.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import string
from pathlib import Path
from typing import Any

import httpx

from .card_kinds import auxiliary_flags
from .card_models import card_identifier, compile_oracle_rules, refresh_playtest_deck
from .scryfall import post_collection

SCHEMA_VERSION = "deepdeck-position/v1"
SETTINGS_SCHEMA = "deepdeck-position-settings/v1"
MAX_FILE_BYTES = 512 * 1024
MAX_FILES = 500
MAX_CARDS = 2000
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.()+-]{0,119}\.json")
LOCAL_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
STEPS = (
    "untap",
    "upkeep",
    "draw",
    "precombatMain",
    "beginningOfCombat",
    "declareAttackers",
    "declareBlockers",
    "postcombatMain",
    "endStep",
    "cleanup",
)
ZONES = ("hand", "library", "graveyard", "exile", "command", "battlefield")
MANA = {"W", "U", "B", "R", "G", "C"}
TOP_KEYS = {
    "schemaVersion",
    "name",
    "description",
    "goal",
    "turnLimit",
    "turn",
    "activePlayer",
    "step",
    "stepBegins",
    "players",
}
PLAYER_KEYS = {"name", "life", "counters", "landsPlayedThisTurn", "manaPool", *ZONES}
CARD_KEYS = {"card", "token", "id"}
PERMANENT_KEYS = CARD_KEYS | {
    "tapped",
    "counters",
    "damage",
    "attachedTo",
    "summoningSick",
    "enterTriggers",
    "owner",
    "transformed",
    "tokenCopy",
}
TOKEN_KEYS = {"name", "typeLine", "power", "toughness", "oracleText", "manaCost"}


class PositionError(ValueError):
    """A position file or the positions folder cannot be used."""


# -- settings ----------------------------------------------------------------------------------


def _settings_path(root: Path) -> Path:
    return root / ".deepdeck" / "positions-settings.json"


def positions_folder(root: Path) -> Path | None:
    """The configured folder, or None while the feature is not set up."""
    try:
        value = json.loads(_settings_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    folder = value.get("folder") if isinstance(value, dict) else None
    if not isinstance(folder, str) or not folder.strip():
        return None
    return Path(folder)


def save_positions_folder(root: Path, folder: Any) -> dict[str, Any]:
    """Set the folder (an absolute path to an existing directory) or clear it with ""."""
    if folder is None or (isinstance(folder, str) and not folder.strip()):
        value = ""
    elif not isinstance(folder, str) or len(folder) > 1024 or not folder.isprintable():
        raise PositionError("Choose a folder path of at most 1024 characters.")
    else:
        path = Path(folder.strip())
        if not path.is_absolute():
            raise PositionError("Choose an absolute folder path.")
        if not path.is_dir():
            raise PositionError("This folder does not exist.")
        value = str(path.resolve())
    target = _settings_path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"schemaVersion": SETTINGS_SCHEMA, "folder": value}, indent=2) + "\n",
        encoding="utf-8",
    )
    return list_positions(root)


# -- folder browser ----------------------------------------------------------------------------

MAX_BROWSE_ENTRIES = 500


def _roots() -> list[Path]:
    """Where browsing starts: the drives on Windows, else the home folder and `/`."""
    if os.name == "nt":
        drives = [Path(f"{letter}:\\") for letter in string.ascii_uppercase]
        return [drive for drive in drives if drive.exists()]
    return [Path.home(), Path("/")]


def _position_count(folder: Path) -> int | None:
    """How many files the positions list would show in `folder` (None when unreadable)."""
    try:
        count = 0
        for index, entry in enumerate(os.scandir(folder)):
            if index >= MAX_FILES * 4:
                break
            if entry.name.casefold().endswith(".json") and FILE_NAME.fullmatch(entry.name):
                with contextlib.suppress(OSError):
                    if entry.is_file():
                        count += 1
        return count
    except OSError:
        return None


def browse_folders(path: Any = None) -> dict[str, Any]:
    """One level of the computer's folders, for the positions folder picker: the subfolders of
    `path` (or the starting places when it is empty), each with its count of position files.
    Only folder names and counts are returned, never file contents."""
    if path is None or (isinstance(path, str) and not path.strip()):
        return {
            "path": None,
            "parent": None,
            "positions": None,
            "folders": [
                {"name": str(item), "path": str(item), "positions": _position_count(item)}
                for item in _roots()
            ],
        }
    if not isinstance(path, str) or len(path) > 1024 or not path.isprintable():
        raise PositionError("Choose a folder path of at most 1024 characters.")
    folder = Path(path.strip())
    if not folder.is_absolute() or not folder.is_dir():
        raise PositionError("This folder does not exist.")
    folder = folder.resolve()
    folders: list[dict[str, Any]] = []
    try:
        entries = sorted(os.scandir(folder), key=lambda item: item.name.casefold())
    except OSError as error:
        raise PositionError("This folder cannot be read.") from error
    for entry in entries:
        if entry.name.startswith((".", "$")):
            continue
        try:
            if not entry.is_dir():
                continue
        except OSError:
            continue
        child = folder / entry.name
        folders.append({"name": entry.name, "path": str(child), "positions": _position_count(child)})
        if len(folders) >= MAX_BROWSE_ENTRIES:
            break
    parent = folder.parent
    return {
        "path": str(folder),
        # At a drive or `/`, going up returns to the starting places.
        "parent": str(parent) if parent != folder else "",
        "positions": _position_count(folder),
        "folders": folders,
    }


# -- files -------------------------------------------------------------------------------------


def position_path(root: Path, file_name: Any) -> Path:
    """The file named `file_name` directly inside the configured folder, never anything else."""
    folder = positions_folder(root)
    if folder is None:
        raise PositionError("Choose a positions folder first.")
    if not isinstance(file_name, str) or not FILE_NAME.fullmatch(file_name) or ".." in file_name:
        raise PositionError("Choose a position file from the positions folder.")
    base = folder.resolve()
    path = (base / file_name).resolve()
    if path.parent != base or not path.is_file():
        raise PositionError("This position file is not in the positions folder.")
    return path


def read_position(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise PositionError("A position file must be at most 512 KB.")
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        if isinstance(error, PositionError):
            raise
        raise PositionError("This position file is not valid JSON.") from error
    return validate_position(value)


def list_positions(root: Path) -> dict[str, Any]:
    """The folder's position files with their summary, invalid ones with their error."""
    folder = positions_folder(root)
    if folder is None:
        return {"folder": None, "positions": []}
    if not folder.is_dir():
        return {"folder": str(folder), "error": "This folder no longer exists.", "positions": []}
    items: list[dict[str, Any]] = []
    for path in sorted(folder.iterdir(), key=lambda item: item.name.casefold())[: MAX_FILES * 4]:
        if not path.is_file() or path.suffix.casefold() != ".json":
            continue
        if not FILE_NAME.fullmatch(path.name):
            continue
        try:
            position = read_position(path)
        except PositionError as error:
            items.append({"file": path.name, "name": path.stem, "error": str(error)})
        else:
            items.append({"file": path.name, **position_summary(position)})
        if len(items) >= MAX_FILES:
            break
    solved = position_results(root)
    for item in items:
        if item["file"] in solved:
            item["solved"] = solved[item["file"]]
    return {"folder": str(folder), "positions": items}


def position_summary(position: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": position["name"],
        "description": position.get("description", ""),
        "goal": position.get("goal", ""),
        "turnLimit": position["turnLimit"],
        "turn": position["turn"],
        "step": position["step"],
        "activePlayer": position["activePlayer"],
        "players": [
            {"name": player["name"], "life": player["life"]} for player in position["players"]
        ],
    }


# -- results -----------------------------------------------------------------------------------
# A position counts as solved when seat 1 wins it within its turn limit. The tally is kept on this
# computer only (the data root's .deepdeck folder), by position file name.

SOLVERS = ("player", "agent")


def _results_path(root: Path) -> Path:
    return root / ".deepdeck" / "position-results.json"


def position_results(root: Path) -> dict[str, dict[str, int]]:
    """Wins by seat 1, by file name: `{file: {"player": n, "agent": n}}`."""
    try:
        raw = json.loads(_results_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    positions = raw.get("positions") if isinstance(raw, dict) else None
    if not isinstance(positions, dict):
        return {}
    return {
        str(file): {solver: int(counts.get(solver, 0) or 0) for solver in SOLVERS}
        for file, counts in positions.items()
        if isinstance(counts, dict)
    }


def record_solved(root: Path, file_name: str, solver: str) -> dict[str, int]:
    """Count one win of seat 1 on this position, by the player or by an agent."""
    if solver not in SOLVERS:
        raise ValueError("solver must be 'player' or 'agent'")
    results = position_results(root)
    counts = results.setdefault(file_name, {name: 0 for name in SOLVERS})
    counts[solver] += 1
    path = _results_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".json.pending")
    pending.write_text(
        json.dumps({"schemaVersion": "position-results/v1", "positions": results}, indent=2) + "\n",
        encoding="utf-8",
    )
    pending.replace(path)
    return counts


# -- validation --------------------------------------------------------------------------------


def _fail(where: str, message: str) -> PositionError:
    return PositionError(f"{where}: {message}")


def _keys(value: Any, allowed: set[str], where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(where, "must be an object.")
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise _fail(where, f"unknown field {unknown[0]!r}.")
    return value


def _int(value: Any, where: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise _fail(where, f"must be a whole number from {minimum} to {maximum}.")
    return value


def _text(value: Any, where: str, maximum: int, *, required: bool = False) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > maximum:
        raise _fail(where, f"must be text of at most {maximum} characters.")
    return value.strip()


def _bool(value: Any, where: str) -> bool:
    if type(value) is not bool:
        raise _fail(where, "must be true or false.")
    return value


def _counters(value: Any, where: str) -> dict[str, int]:
    if not isinstance(value, dict) or len(value) > 20:
        raise _fail(where, "must be an object of at most 20 counter kinds.")
    result = {}
    for kind, amount in value.items():
        if not isinstance(kind, str) or not 1 <= len(kind) <= 40:
            raise _fail(where, "counter kinds must be short text.")
        result[kind] = _int(amount, f"{where}.{kind}", 0, 1000)
    return result


def _token(value: Any, where: str) -> dict[str, Any]:
    token = _keys(value, TOKEN_KEYS, where)
    result = {
        "name": _text(token.get("name"), f"{where}.name", 120, required=True),
        "typeLine": _text(token.get("typeLine"), f"{where}.typeLine", 200, required=True),
        "oracleText": _text(token.get("oracleText"), f"{where}.oracleText", 4000),
        "manaCost": _text(token.get("manaCost"), f"{where}.manaCost", 60),
    }
    for field in ("power", "toughness"):
        if field in token:
            result[field] = _text(token[field], f"{where}.{field}", 8, required=True)
    return result


def _card(value: Any, where: str, *, permanent: bool) -> dict[str, Any]:
    if isinstance(value, str):
        value = {"card": value}
    card = _keys(value, PERMANENT_KEYS if permanent else CARD_KEYS, where)
    result: dict[str, Any] = {}
    if ("card" in card) == ("token" in card):
        raise _fail(where, "needs exactly one of 'card' and 'token'.")
    if "card" in card:
        result["card"] = _text(card["card"], f"{where}.card", 200, required=True)
    else:
        result["token"] = _token(card["token"], f"{where}.token")
    if "id" in card:
        if not isinstance(card["id"], str) or not LOCAL_ID.fullmatch(card["id"]):
            raise _fail(f"{where}.id", "must be 1 to 40 letters, digits, '-' or '_'.")
        result["id"] = card["id"]
    if not permanent:
        return result
    for field in ("tapped", "summoningSick", "enterTriggers", "transformed", "tokenCopy"):
        if field in card:
            result[field] = _bool(card[field], f"{where}.{field}")
    if "tokenCopy" in result and "card" not in result:
        raise _fail(f"{where}.tokenCopy", "only applies to a named card.")
    if "counters" in card:
        result["counters"] = _counters(card["counters"], f"{where}.counters")
    if "damage" in card:
        result["damage"] = _int(card["damage"], f"{where}.damage", 0, 1000)
    if "owner" in card:
        result["owner"] = _int(card["owner"], f"{where}.owner", 1, 2)
    if "attachedTo" in card:
        if not isinstance(card["attachedTo"], str) or not LOCAL_ID.fullmatch(card["attachedTo"]):
            raise _fail(f"{where}.attachedTo", "must name another permanent's id.")
        result["attachedTo"] = card["attachedTo"]
    return result


def _player(value: Any, where: str) -> dict[str, Any]:
    player = _keys(value, PLAYER_KEYS, where)
    result: dict[str, Any] = {
        "name": _text(player.get("name"), f"{where}.name", 100),
        "life": _int(player.get("life", 20), f"{where}.life", -1000, 1000),
    }
    if "counters" in player:
        result["counters"] = _counters(player["counters"], f"{where}.counters")
    if "landsPlayedThisTurn" in player:
        result["landsPlayedThisTurn"] = _int(
            player["landsPlayedThisTurn"], f"{where}.landsPlayedThisTurn", 0, 20
        )
    if "manaPool" in player:
        pool = player["manaPool"]
        if not isinstance(pool, list) or len(pool) > 100 or any(item not in MANA for item in pool):
            raise _fail(f"{where}.manaPool", "must list mana symbols W, U, B, R, G or C.")
        result["manaPool"] = list(pool)
    for zone in ZONES:
        cards = player.get(zone, [])
        if not isinstance(cards, list):
            raise _fail(f"{where}.{zone}", "must be a list of cards.")
        result[zone] = [
            _card(card, f"{where}.{zone}[{index}]", permanent=zone == "battlefield")
            for index, card in enumerate(cards)
        ]
        if zone != "battlefield" and any("token" in card for card in result[zone]):
            raise _fail(f"{where}.{zone}", "tokens can only be on the battlefield.")
    return result


def validate_position(value: Any) -> dict[str, Any]:
    """A checked copy of a position file; raises PositionError on the first problem."""
    position = _keys(value, TOP_KEYS, "position")
    if position.get("schemaVersion") != SCHEMA_VERSION:
        raise _fail("schemaVersion", f"must be {SCHEMA_VERSION!r}.")
    step = position.get("step", "precombatMain")
    if step not in STEPS:
        raise _fail("step", f"must be one of {', '.join(STEPS)}.")
    players = position.get("players")
    if not isinstance(players, list) or len(players) != 2:
        raise _fail("players", "must list exactly two players.")
    result: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "name": _text(position.get("name"), "name", 120, required=True),
        "description": _text(position.get("description"), "description", 2000),
        "goal": _text(position.get("goal"), "goal", 500),
        "turnLimit": _int(position.get("turnLimit", 1), "turnLimit", 1, 50),
        "turn": _int(position.get("turn", 1), "turn", 1, 500),
        "activePlayer": _int(position.get("activePlayer", 1), "activePlayer", 1, 2),
        "step": step,
        "stepBegins": _bool(position.get("stepBegins", False), "stepBegins"),
        "players": [_player(player, f"players[{index}]") for index, player in enumerate(players)],
    }
    cards = [card for player in result["players"] for zone in ZONES for card in player[zone]]
    if len(cards) > MAX_CARDS:
        raise _fail("players", f"a position holds at most {MAX_CARDS} cards.")
    ids = [card["id"] for card in cards if "id" in card]
    if len(ids) != len(set(ids)):
        raise _fail("players", "every card id must be different.")
    battlefield_ids = {
        card["id"] for player in result["players"] for card in player["battlefield"] if "id" in card
    }
    for card in cards:
        if card.get("attachedTo") and card["attachedTo"] not in battlefield_ids:
            raise _fail("attachedTo", f"no permanent has the id {card['attachedTo']!r}.")
        if "attachedTo" in card and card["attachedTo"] == card.get("id"):
            raise _fail("attachedTo", "a permanent cannot be attached to itself.")
    return result


# -- Engine request ----------------------------------------------------------------------------


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")[:60] or "card"


def _owner(card: dict[str, Any], controller: int) -> int:
    return int(card.get("owner", controller))


def card_names(position: dict[str, Any]) -> list[str]:
    """Every distinct card name the position needs resolved, in first-seen order."""
    names: dict[str, str] = {}
    for player in position["players"]:
        for zone in ZONES:
            for card in player[zone]:
                if "card" in card:
                    names.setdefault(card["card"].casefold(), card["card"])
    return list(names.values())


def _token_definition(token: dict[str, Any], token_id: str, rules: list[Any]) -> dict[str, Any]:
    type_line = token["typeLine"]
    if not type_line.casefold().startswith("token"):
        type_line = f"Token {type_line}"
    definition: dict[str, Any] = {
        "id": token_id,
        "name": token["name"],
        "typeLine": type_line,
        "manaCost": token["manaCost"],
        "oracleText": token["oracleText"],
        "isToken": True,
        "rules": rules,
    }
    for field in ("power", "toughness"):
        if field in token:
            definition[field] = token[field]
    return definition


def _token_request(token: dict[str, Any]) -> dict[str, Any]:
    digest = hashlib.sha256(json.dumps(token, sort_keys=True).encode()).hexdigest()[:12]
    return {
        "id": f"position-token-{_slug(token['name'])}-{digest}",
        "name": token["name"],
        "typeLine": token["typeLine"],
        "manaCost": token["manaCost"],
        "oracleText": token["oracleText"],
        "isToken": True,
    }


def engine_position(
    position: dict[str, Any],
    player_ids: list[str],
    definition_ids: dict[str, str],
    token_rules: dict[str, list[Any]],
) -> dict[str, Any]:
    """The Engine's `position` request. `definition_ids` maps a casefolded card name to the
    setup deck's definition id; `token_rules` maps a token request id to its compiled rules."""

    def card_entry(card: dict[str, Any], controller: int, zone: str) -> dict[str, Any]:
        entry: dict[str, Any] = {}
        if "card" in card:
            entry["definitionId"] = definition_ids[card["card"].casefold()]
        else:
            request = _token_request(card["token"])
            entry["definition"] = _token_definition(
                card["token"], request["id"], token_rules.get(request["id"], [])
            )
            entry["isToken"] = True
        if "id" in card:
            entry["localId"] = card["id"]
        if zone != "battlefield":
            return entry
        if card.get("tokenCopy"):
            entry["isToken"] = True
        if _owner(card, controller) != controller:
            entry["ownerId"] = player_ids[_owner(card, controller) - 1]
        for source, target in (
            ("tapped", "tapped"),
            ("summoningSick", "enteredThisTurn"),
            ("transformed", "transformed"),
        ):
            if card.get(source):
                entry[target] = True
        if not card.get("enterTriggers", False):
            entry["noEnterTriggers"] = True
        for field in ("counters", "damage", "attachedTo"):
            if field in card:
                entry[field] = card[field]
        return entry

    players = []
    for index, player in enumerate(position["players"], start=1):
        entry: dict[str, Any] = {"playerId": player_ids[index - 1], "life": player["life"]}
        for field in ("counters", "landsPlayedThisTurn", "manaPool"):
            if field in player:
                entry[field] = player[field]
        for zone in ZONES:
            entry[zone] = [card_entry(card, index, zone) for card in player[zone]]
        players.append(entry)
    return {
        "turnNumber": position["turn"],
        "activePlayerId": player_ids[position["activePlayer"] - 1],
        "step": position["step"],
        "beginStep": position["stepBegins"],
        "players": players,
    }


def max_turns(position: dict[str, Any]) -> int:
    """The Engine's turn limit: the game may last `turnLimit` turns, this one included."""
    return int(position["turn"]) + int(position["turnLimit"]) - 1


def copies_by_owner(position: dict[str, Any]) -> list[dict[str, int]]:
    """How many copies of each named card each player's setup deck needs: one per listed card
    that player owns (a token copy uses none)."""
    counts: list[dict[str, int]] = [{}, {}]
    for index, player in enumerate(position["players"], start=1):
        for zone in ZONES:
            for card in player[zone]:
                if "card" not in card or card.get("tokenCopy"):
                    continue
                owner = _owner(card, index)
                key = card["card"].casefold()
                counts[owner - 1][key] = counts[owner - 1].get(key, 0) + 1
    return counts


# -- card resolution ---------------------------------------------------------------------------


def _resolve_cards(names: list[str]) -> dict[str, dict[str, Any]]:
    """Card entries like a deck's, by casefolded exact name (Scryfall's collection endpoint,
    paced like every Learner call). A name Scryfall does not know is left out."""
    from .deck_workshop import _resolved_card

    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(names), 75):
        batch = names[start : start + 75]
        try:
            body = post_collection(
                # A two-faced card is asked by its front face ("Front // Back" is not found).
                [{"name": name.split(" // ")[0]} for name in batch],
                user_agent="DeepDeckLearner/0.3 game-positions",
                timeout=30.0,
            )
        except httpx.HTTPError as error:
            raise PositionError(f"Scryfall could not resolve the position's cards: {error}") from error
        for card in body.get("data", []):
            if not isinstance(card, dict) or not card.get("id") or not card.get("name"):
                continue
            entry = _resolved_card(card, quantity=1, section="main", tags=[])
            raw_faces = card.get("card_faces")
            faces: list[Any] = raw_faces if isinstance(raw_faces, list) else []
            face_names = [face.get("name") for face in faces if isinstance(face, dict)]
            for name in [card["name"], *face_names]:
                if isinstance(name, str):
                    found.setdefault(name.casefold(), entry)
    return found


def resolve_cards(root: Path, names: list[str]) -> dict[str, dict[str, Any]]:
    """Card entries by casefolded name, cached on this computer between games."""
    cache_path = root / ".deepdeck" / "position-cards.json"
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        cache = raw["cards"] if raw.get("schemaVersion") == "position-cards/v1" else {}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        cache = {}
    if not isinstance(cache, dict):
        cache = {}
    missing = [
        name
        for name in names
        if not isinstance(cache.get(name.casefold()), dict)
        or not card_identifier(cache[name.casefold()])
    ]
    if missing:
        found = _resolve_cards(missing)
        for name in missing:
            if name.casefold() in found:
                cache[name.casefold()] = found[name.casefold()]
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps({"schemaVersion": "position-cards/v1", "cards": cache}) + "\n",
            encoding="utf-8",
        )
        unknown = [name for name in missing if name.casefold() not in found]
        if unknown:
            listed = ", ".join(unknown[:5]) + (" …" if len(unknown) > 5 else "")
            raise PositionError(f"Unknown card name: {listed}. Use each card's exact English name.")
    return {name.casefold(): cache[name.casefold()] for name in names}


def _faces(entry: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Scryfall's raw card faces in the shape the Engine's Oracle reads (as `card_models`
    gives deck cards), so a two-faced card can transform."""
    faces = entry.get("faces")
    if not isinstance(faces, list):
        return None
    return [
        {
            "id": f"{card_identifier(entry)}:{index}",
            "name": str(face.get("name", "")),
            "typeLine": str(face.get("typeLine", face.get("type_line", ""))),
            "manaCost": face.get("manaCost", face.get("mana_cost")),
            "oracleText": face.get("oracleText", face.get("oracle_text")),
            "loyalty": face.get("loyalty"),
            "power": face.get("power"),
            "toughness": face.get("toughness"),
        }
        for index, face in enumerate(faces)
        if isinstance(face, dict)
    ]


def _deck_card(entry: dict[str, Any]) -> dict[str, Any]:
    is_token, is_game_piece = auxiliary_flags(entry)
    faces = _faces(entry)
    return {
        **entry,
        **({"faces": faces} if faces is not None else {}),
        "id": card_identifier(entry),
        "isToken": is_token,
        "isGamePiece": is_game_piece,
        "isSideboard": False,
        "isCommander": False,
        "rules": entry.get("rules", []),
    }


FILLER = {
    "id": "position-filler-wastes",
    "name": "Wastes",
    "typeLine": "Basic Land",
    "manaCost": "",
    "oracleText": "",
    "isToken": False,
    "isGamePiece": False,
    "isSideboard": False,
    "isCommander": False,
    "rules": [],
}


def prepare_position(
    root: Path, engine_url: str, position: dict[str, Any], player_ids: list[str]
) -> dict[str, Any]:
    """Setup decks (one per player) and the Engine `position` for a validated position."""
    resolved = resolve_cards(root, card_names(position))
    cards = {key: _deck_card(entry) for key, entry in resolved.items()}
    refreshed = refresh_playtest_deck(root, engine_url, "position", list(cards.values()))
    by_id = {card_identifier(card): card for card in refreshed}
    cards = {key: by_id.get(card_identifier(card), card) for key, card in cards.items()}
    tokens = {
        request["id"]: request
        for player in position["players"]
        for card in player["battlefield"]
        if "token" in card and card["token"]["oracleText"]
        for request in [_token_request(card["token"])]
    }
    token_rules = compile_oracle_rules(root, engine_url, list(tokens.values())) if tokens else {}
    decks = []
    for counts in copies_by_owner(position):
        deck = [dict(cards[key]) for key, count in counts.items() for _ in range(count)]
        # The Engine needs a deck card per player; an unlisted card leaves the game at once.
        decks.append(deck or [dict(FILLER)])
    definition_ids = {key: card_identifier(card) for key, card in cards.items()}
    return {
        "decks": decks,
        "position": engine_position(position, player_ids, definition_ids, token_rules),
        "maxTurns": max_turns(position),
    }
