"""The Decks page library: the player's League decks, as the site lists them.

The Learner's decks are the League's decks. The League holds the truth for what the site shows
(tags, folders, rating, key cards, main and side counts); the Learner keeps a local copy of a
deck only once the player pulls it (`pull`), because agents and tables play local files.

- `library` lists the account's decks (`GET /v1/me/decks`, every page) and its folders, and
  tells which ones are on this computer (`localDeckId`). A linked local copy takes the League's
  tags, so competitions can draw decks by tag offline.
- `set_tags`, `move_to_folder`, `create_folder` and `delete_league_decks` act on the League
  (entity labels, folder routes). Local decks never sent to the League keep their tags in their
  own file.
- `pull` copies the decks with some tags (or named ones) to this computer.

Tags are lower case. `draft` marks work in progress: a tag series in a competition leaves it out.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from .deck_sync import DeckSyncConflict, import_server_workspace
from .deck_workshop import find_deck, list_decks, update_deck
from .entity_selection import labels
from .league_account import (
    LeagueAccountError,
    LeagueAuthenticationError,
    deck_sync_client,
    request,
)

PAGE_SIZE = 100
MAX_PAGES = 50
DRAFT_TAG = "draft"
NOT_SIGNED_IN = (
    "Not deleted on the League: deleting a League deck needs your website sign-in, and only "
    "an account key is connected."
)
_ID = re.compile(r"[A-Za-z0-9_-]{1,160}")


def _safe(value: Any) -> str:
    text = str(value or "")
    if not _ID.fullmatch(text):
        raise ValueError("This League deck id is not valid.")
    return text


def tag_match(tags: Iterable[str], wanted: Iterable[str], match: str = "any") -> bool:
    """Whether a deck's tags match a tag series: any of them, or all of them."""
    have = {str(t).casefold() for t in tags}
    want = [str(t).casefold() for t in wanted]
    if not want:
        return True
    return all(t in have for t in want) if match == "all" else any(t in have for t in want)


def _league_decks(client: Any, tags: list[str], match: str) -> list[dict[str, Any]]:
    """Every page of `GET /v1/me/decks`; the tag filter is asked of the League and checked here
    too, so an older League that ignores it still returns the right decks."""
    items: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        query: list[tuple[str, Any]] = [("page", page), ("pageSize", PAGE_SIZE)]
        query += [("tag", tag) for tag in tags]
        if tags:
            query.append(("match", match))
        body = request(client, "GET", f"me/decks?{urlencode(query)}")
        batch = body.get("items") if isinstance(body, dict) else body
        if not isinstance(batch, list):
            raise LeagueAccountError("The League did not return your deck list.")
        items += [item for item in batch if isinstance(item, dict) and item.get("id")]
        pages = (body.get("pagination") or {}).get("totalPages") if isinstance(body, dict) else 1
        if not isinstance(pages, int) or page >= pages:
            break
    return [item for item in items if tag_match(item.get("tags") or [], tags, match)]


def _local_links(root: Path) -> dict[str, dict[str, Any]]:
    """Local decks by the League deck id (and draft id) they are linked to."""
    links: dict[str, dict[str, Any]] = {}
    for summary in list_decks(root):
        sync = summary.get("syncStatus") or {}
        deck = find_deck(root, str(summary["id"]))
        binding = deck.get("sync") or {}
        for key in (binding.get("deckId"), sync.get("workspaceId")):
            if key:
                links[str(key)] = {**summary, "tags": deck.get("tags", [])}
    return links


def _mirror_tags(root: Path, local: dict[str, Any], tags: list[str]) -> None:
    if labels(tags) != labels(local.get("tags") or []):
        update_deck(root, str(local["id"]), {"tags": tags})


def library(root: Path, tags: Iterable[str] = (), match: str = "any") -> dict[str, Any]:
    wanted = labels(list(tags))
    with deck_sync_client(root) as client:
        decks = _league_decks(client, wanted, match)
        folders = request(client, "GET", "me/deck-folders")
    links = _local_links(root)
    rows = []
    for item in decks:
        local = links.get(str(item["id"])) or links.get(str(item.get("workspaceSessionId") or ""))
        league_tags = labels(item.get("tags") or [])
        if local:
            _mirror_tags(root, local, league_tags)
        rows.append(
            {
                **item,
                "tags": league_tags,
                "localDeckId": local["id"] if local else None,
                "localChanged": bool(local and (local.get("syncStatus") or {}).get("needsUpload")),
            }
        )
    return {
        "decks": rows,
        "folders": [f for f in folders if isinstance(f, dict)] if isinstance(folders, list) else [],
    }


def _labels_by_deck(client: Any) -> dict[str, dict[str, list[str]]]:
    body = request(client, "GET", "me/entity-labels")
    items = body.get("items") if isinstance(body, dict) else body
    return {
        str(item.get("id")): {
            "tags": list(item.get("tags") or []),
            "collections": list(item.get("collections") or []),
        }
        for item in items or []
        if isinstance(item, dict) and item.get("kind") == "deck"
    }


def edited_tags(tags: list[str], add: list[str], remove: list[str]) -> list[str]:
    kept = [t for t in labels(tags) if t not in set(remove)]
    return labels(kept + [t for t in add if t not in kept])


def set_tags(
    root: Path,
    league_ids: list[str],
    local_ids: list[str],
    add: Iterable[str] = (),
    remove: Iterable[str] = (),
) -> dict[str, Any]:
    """Add and remove tags on several decks at once (the Tags menu of the selection bar)."""
    plus, minus = labels(list(add)), labels(list(remove))
    result: dict[str, list[str]] = {}
    if league_ids:
        links = _local_links(root)
        with deck_sync_client(root) as client:
            current = _labels_by_deck(client)
            for deck_id in dict.fromkeys(league_ids):
                safe = _safe(deck_id)
                saved = current.get(safe, {"tags": [], "collections": []})
                tags = edited_tags(saved["tags"], plus, minus)
                request(
                    client,
                    "PUT",
                    f"me/entity-labels/deck/{safe}",
                    {"tags": tags, "collections": saved["collections"]},
                )
                result[safe] = tags
                if safe in links:
                    _mirror_tags(root, links[safe], tags)
    for deck_id in dict.fromkeys(local_ids):
        deck = find_deck(root, deck_id)
        tags = edited_tags(deck.get("tags") or [], plus, minus)
        update_deck(root, deck_id, {"tags": tags})
        result[deck_id] = tags
    return {"tags": result}


def move_to_folder(
    root: Path,
    league_ids: list[str],
    folder_id: str | None,
    folders: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Move decks, and folders (`{id, name}`, the League keeps a folder's name on a move), into
    a folder, or to the top with `folder_id` None."""
    target = _safe(folder_id) if folder_id else None
    moved = 0
    with deck_sync_client(root) as client:
        for deck_id in dict.fromkeys(league_ids):
            request(client, "PUT", f"me/decks/{_safe(deck_id)}/folder", {"folderId": target})
            moved += 1
        for folder in folders:
            folder_key = _safe(folder.get("id"))
            if folder_key == target:
                raise ValueError("A folder cannot move into itself.")
            request(
                client,
                "PUT",
                f"me/deck-folders/{folder_key}",
                {"name": str(folder.get("name") or "").strip() or "Folder", "parentId": target},
            )
            moved += 1
    return {"moved": moved, "folderId": target}


def create_folder(root: Path, name: str, parent_id: str | None = None) -> Any:
    text = str(name or "").strip()
    if not 1 <= len(text) <= 80:
        raise ValueError("A folder name has 1 to 80 characters.")
    with deck_sync_client(root) as client:
        return request(
            client,
            "POST",
            "me/deck-folders",
            {"name": text, "parentId": _safe(parent_id) if parent_id else None},
        )


def delete_league_decks(
    root: Path, league_ids: list[str], folder_ids: Iterable[str] = ()
) -> dict[str, Any]:
    """Delete League decks (the page deletes their copies on this computer first) and folders
    (a deleted folder never deletes its decks: the League moves them up one level). A refusal
    is reported and does not stop the others."""
    deleted: list[str] = []
    refused: list[dict[str, Any]] = []
    with deck_sync_client(root) as client:
        targets = [("me/decks", i) for i in dict.fromkeys(league_ids)]
        targets += [("me/deck-folders", i) for i in dict.fromkeys(folder_ids)]
        for route, item in targets:
            try:
                request(client, "DELETE", f"{route}/{_safe(item)}")
                deleted.append(item)
            except LeagueAuthenticationError:
                # The League lets only a website sign-in delete a deck, not an account key: the
                # page then deletes the copy here only and says so (`signInRequired`).
                refused.append({"id": item, "reason": NOT_SIGNED_IN, "signInRequired": True})
            except (LeagueAccountError, ValueError) as error:
                refused.append({"id": item, "reason": str(error)})
    return {"deleted": deleted, "refused": refused}


def pull(
    root: Path,
    tags: Iterable[str] = (),
    match: str = "any",
    league_ids: Iterable[str] = (),
) -> dict[str, Any]:
    """Copy League decks to this computer: those with the tags (any or all), or those named.

    A deck already here is refreshed, unless it has local changes not sent to the League
    (skipped, never overwritten). Draft decks join a tag series only when `draft` is one of
    the tags asked for."""
    wanted = labels(list(tags))
    named = {str(i) for i in league_ids}
    if not wanted and not named:
        raise ValueError("Choose the tags or the decks to pull.")
    listing = library(root, wanted if not named else (), match)
    pulled: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for deck in listing["decks"]:
        if named and str(deck["id"]) not in named:
            continue
        if not named and DRAFT_TAG in deck["tags"] and DRAFT_TAG not in wanted:
            continue
        workspace = deck.get("workspaceSessionId")
        if not workspace:
            skipped.append(
                {"id": deck["id"], "name": deck.get("name"), "reason": "No League draft to copy."}
            )
            continue
        try:
            local = import_server_workspace(root, _safe(workspace), deck_id=deck.get("localDeckId"))
        except DeckSyncConflict as error:
            skipped.append({"id": deck["id"], "name": deck.get("name"), "reason": str(error)})
            continue
        except (LeagueAccountError, ValueError) as error:
            skipped.append({"id": deck["id"], "name": deck.get("name"), "reason": str(error)})
            continue
        _mirror_tags(root, local, deck["tags"])
        pulled.append({"id": deck["id"], "localDeckId": local["id"], "name": local.get("name")})
    return {"pulled": pulled, "skipped": skipped}
