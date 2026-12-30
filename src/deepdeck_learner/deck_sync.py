from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .blank_cards import complete_blank_cards
from .deck_edits import check_deck_version
from .deck_workshop import SCHEMA_VERSION, find_deck, list_decks, store_workspace
from .formats import FORMATS
from .league_account import (
    LeagueAccountError,
    LeagueAuthenticationError,
    LeagueConflictError,
    deck_sync_client,
    deck_sync_identity,
    platform_url,
    request,
)
from .replay_lock import replay_storage_lock

_locks: dict[str, Any] = {}
_locks_guard = threading.Lock()


class DeckSyncConflict(LeagueAccountError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _deck_lock(root: Path, deck_id: str) -> Iterator[None]:
    key = str(root.resolve()) + ":" + deck_id
    with _locks_guard:
        lock = _locks.setdefault(key, threading.RLock())
    with lock, replay_storage_lock(root, namespace="decks"):
        yield


def _hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def content_fingerprint(deck: dict[str, Any]) -> str:
    return _hash(
        {
            "name": deck.get("name"),
            "description": deck.get("description", ""),
            "format": deck.get("format"),
            "cards": [
                {
                    key: card.get(key)
                    for key in ("name", "quantity", "section", "scryfallId", "tags")
                }
                for card in deck.get("cards", [])
            ],
            "combos": deck.get("combos", []),
            "openingHands": deck.get("openingHands", []),
            "cohesion": deck.get("serverState", {}).get("cohesion"),
            # Only when starred, so decks without key cards keep their fingerprint.
            **({"keyCards": deck["keyCards"]} if deck.get("keyCards") else {}),
        }
    )


def _remote_fingerprint(workspace: dict[str, Any]) -> str:
    return _hash(
        {
            "name": workspace.get("name"),
            "description": workspace.get("description") or "",
            "isMetaDeck": bool(workspace.get("isMetaDeck", False)),
            "state": workspace.get("state", {}),
        }
    )


def _safe_id(value: Any) -> str:
    result = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", result):
        raise LeagueAccountError("The League returned an invalid workspace identifier.")
    return result


def _owner(root: Path) -> str:
    return deck_sync_identity(root)[1]


def _check_binding(root: Path, sync: dict[str, Any]) -> str:
    owner = _owner(root)
    if sync and (sync.get("ownerId") != owner or sync.get("platformUrl") != platform_url()):
        raise DeckSyncConflict(
            "This deck is linked to a different League account or server. "
            "Fork it to publish a new copy."
        )
    return owner


def sync_summary(deck: dict[str, Any]) -> dict[str, Any]:
    sync = deck.get("sync", {})
    current = content_fingerprint(deck)
    return {
        "linked": bool(sync.get("workspaceId")),
        "workspaceId": sync.get("workspaceId"),
        "deckId": sync.get("deckId"),
        "publishedVersionId": sync.get("publishedVersionId"),
        "needsUpload": sync.get("syncedFingerprint") != current,
        "needsPublishing": not sync.get("publishedVersionId")
        or sync.get("publishedFingerprint") != current,
        "syncedAt": sync.get("syncedAt"),
    }


def _payload(deck: dict[str, Any]) -> dict[str, Any]:
    state = deepcopy(deck.get("serverState", {}))
    cards = []
    for card in deck.get("cards", []):
        entry = deepcopy(card)
        section = str(card.get("section", "main"))
        printing = card.get("scryfallId") or card.get("printingId") or card.get("cardId")
        entry.update(
            {
                "id": card.get("entryId")
                or str(uuid.uuid5(uuid.NAMESPACE_URL, f"{deck['id']}:{card['name']}:{section}")),
                "scryfallId": printing,
                "isCommander": section == "commander",
                "isSideboard": section == "sideboard",
                "isConsidering": section == "considering",
                "isCompanion": section == "companion",
                "isToken": bool(card.get("isToken"))
                or str(card.get("typeLine", "")).casefold().startswith("token"),
            }
        )
        entry["isGamePiece"] = bool(card.get("isGamePiece")) or entry["isToken"]
        entry["selectedOption"] = {**(card.get("selectedOption") or {}), "scryfallId": printing}
        cards.append(entry)
    state.update({"format": deck["format"], "cards": cards})
    if "keyCards" in deck:
        state["keyCards"] = list(deck["keyCards"])
    state["deepdeckLearner"] = {
        "localDeckId": deck["id"],
        "combos": deck.get("combos", []),
        "openingHands": deck.get("openingHands", []),
    }
    return {
        "name": deck["name"],
        "description": deck.get("description", ""),
        "isMetaDeck": bool(deck.get("isMetaDeck", False)),
        "state": state,
    }


def _site_format(value: Any) -> str:
    """The site may store "Legacy" or nothing; the Learner keys formats in lower case, and the
    Playbook and agents only recognize the formats played here."""
    result = str(value or "").strip().casefold() or "legacy"
    if result not in FORMATS:
        raise LeagueAccountError(
            f"This site deck uses the {value} format; the Learner supports Legacy, Commander "
            "and Open. Change the deck to Open on the site to play any list here."
        )
    return result


def _site_cards(state: dict[str, Any]) -> list[dict[str, Any]]:
    """A site draft's cards in the Learner's shape."""
    cards = []
    for raw in state.get("cards", []):
        selected = raw.get("selectedOption") or {}
        section = raw.get("section") or next(
            (
                section
                for field, section in (
                    ("isCommander", "commander"),
                    ("isCompanion", "companion"),
                    ("isConsidering", "considering"),
                    ("isSideboard", "sideboard"),
                )
                if raw.get(field)
            ),
            "main",
        )
        printing = (
            raw.get("scryfallId")
            or selected.get("scryfallId")
            or raw.get("printingId")
            or raw.get("cardId")
            or raw.get("id")
        )
        cards.append(
            {
                **raw,
                "entryId": raw.get("id"),
                "scryfallId": printing,
                "cardId": printing,
                "oracleId": raw.get("oracleId") or raw.get("oracle_id"),
                "section": section,
                "quantity": int(raw.get("quantity", 1)),
                "tags": raw.get("tags", []),
                "typeLine": raw.get("typeLine") or raw.get("type_line", ""),
                "manaCost": raw.get("manaCost") or raw.get("mana_cost", ""),
                "manaValue": raw.get("manaValue", raw.get("cmc", 0)),
                "colorIdentity": raw.get("colorIdentity", raw.get("color_identity", [])),
                "imageUri": raw.get("imageUri")
                or raw.get("imageUrl")
                or raw.get("image_uris", {}).get("normal", ""),
            }
        )
    return cards


def _recovered_workspace(client: Any, deck_id: str) -> dict[str, Any] | None:
    """The site draft that names this never-linked local deck, if the League has one."""
    return next(
        (
            item
            for item in request(client, "GET", "me/deck-sessions")
            if isinstance(item, dict)
            and item.get("state", {}).get("deepdeckLearner", {}).get("localDeckId") == deck_id
        ),
        None,
    )


def site_copy(root: Path, deck_id: str) -> dict[str, Any]:
    """The League's current draft of a local deck, to compare both before settling a conflict.
    Writes nothing."""
    deck = find_deck(root, deck_id)
    sync = deck.get("sync", {})
    _check_binding(root, sync)
    with deck_sync_client(root) as client:
        workspace_id = sync.get("workspaceId")
        remote = (
            request(client, "GET", f"me/deck-sessions/{_safe_id(workspace_id)}")
            if workspace_id
            else _recovered_workspace(client, deck_id)
        )
    if remote is None:
        raise LeagueAccountError("This deck has no copy on the site yet.")
    state = remote.get("state", {})
    return {
        "name": remote.get("name") or "",
        "description": remote.get("description") or "",
        "format": _site_format(state.get("format")),
        "cards": _site_cards(state),
    }


def list_server_workspaces(root: Path) -> list[dict[str, Any]]:
    with deck_sync_client(root) as client:
        result = request(client, "GET", "me/deck-sessions")
    if not isinstance(result, list):
        raise LeagueAccountError("The League did not return a deck workspace list.")
    return [workspace for workspace in result if isinstance(workspace, dict)]


def sync_deck(
    root: Path, deck_id: str, *, force: bool = False, expected_version: Any = None
) -> dict[str, Any]:
    with _deck_lock(root, deck_id):
        deck = find_deck(root, deck_id)
        if expected_version is not None:
            check_deck_version(deck, expected_version)
        sync = dict(deck.get("sync", {}))
        owner = _check_binding(root, sync)
        with deck_sync_client(root) as client:
            remote = None
            workspace_id = sync.get("workspaceId")
            if workspace_id:
                workspace_id = _safe_id(workspace_id)
                remote = request(client, "GET", f"me/deck-sessions/{workspace_id}")
                if sync.get("remoteFingerprint") != _remote_fingerprint(remote) and not force:
                    raise DeckSyncConflict(
                        "The site draft changed since your last sync. Download its changes "
                        "or explicitly replace it with this local version."
                    )
            else:
                # Recover an uncertain create response instead of creating another deck.
                remote = _recovered_workspace(client, deck_id)
                if remote:
                    workspace_id = _safe_id(remote.get("id"))
                    if not force and _remote_fingerprint(remote) != _remote_fingerprint(
                        _payload(deck)
                    ):
                        raise DeckSyncConflict(
                            "A linked site draft already exists. "
                            "Import it or choose to replace the site draft."
                        )
            if remote is not None and force:
                backup = root / ".deepdeck" / "deck-workspaces" / "remote-backups" / deck_id
                backup.mkdir(parents=True, exist_ok=True)
                (backup / f"{uuid.uuid4().hex}.json").write_text(
                    json.dumps(remote, indent=2), encoding="utf-8"
                )
            if workspace_id:
                remote = request(client, "PUT", f"me/deck-sessions/{workspace_id}", _payload(deck))
            else:
                remote = request(client, "POST", "me/deck-sessions", _payload(deck))
            workspace_id = _safe_id(remote.get("id"))
        deck["sync"] = {
            **sync,
            "platformUrl": platform_url(),
            "ownerId": owner,
            "workspaceId": workspace_id,
            "deckId": remote.get("deckId"),
            "remoteFingerprint": _remote_fingerprint(remote),
            "syncedFingerprint": content_fingerprint(deck),
            "syncedAt": _now(),
        }
        return store_workspace(root, deck)


def publish_deck(
    root: Path, deck_id: str, *, force: bool = False, expected_version: Any = None
) -> dict[str, Any]:
    with _deck_lock(root, deck_id):
        deck = sync_deck(root, deck_id, force=force, expected_version=expected_version)
        sync = dict(deck["sync"])
        with deck_sync_client(root) as client:
            remote = request(
                client, "POST", f"me/deck-sessions/{_safe_id(sync['workspaceId'])}/publish"
            )
        version_id = str(remote.get("latestVersionId") or "")
        try:
            uuid.UUID(version_id)
        except ValueError as error:
            raise LeagueAccountError(
                "The site saved the draft but did not confirm a published deck version."
            ) from error
        if remote.get("hasUnpublishedChanges"):
            raise LeagueAccountError("The site has not finished publishing this deck yet.")
        deck["sync"] = {
            **sync,
            "publishedVersionId": version_id,
            "publishedFingerprint": content_fingerprint(deck),
            "remoteFingerprint": _remote_fingerprint(remote),
            "publishedAt": _now(),
        }
        deck = store_workspace(root, deck)
        snapshot = {
            **json.loads(
                (root / ".deepdeck" / "decks" / f"{deck_id}.json").read_text(encoding="utf-8")
            ),
            "id": version_id,
            "deckId": remote.get("deckId"),
            "version": remote.get("version", 1),
            "creator": "You · League",
        }
        cache = root / ".deepdeck" / "decks" / f"{version_id}.json"
        pending = cache.with_suffix(".pending")
        pending.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
        pending.replace(cache)
        return deck


def import_server_workspace(
    root: Path,
    workspace_id: str,
    *,
    deck_id: str | None = None,
    discard_local: bool = False,
    expected_version: Any = None,
) -> dict[str, Any]:
    workspace_id = _safe_id(workspace_id)
    if deck_id is None:
        # Opening an already imported site draft must not create another local deck.
        for item in list_decks(root):
            candidate = find_deck(root, str(item["id"]))
            binding = candidate.get("sync", {})
            if (
                binding.get("workspaceId") == workspace_id
                and binding.get("platformUrl") == platform_url()
            ):
                _check_binding(root, binding)
                deck_id = str(candidate["id"])
                break
    with _deck_lock(root, deck_id or workspace_id):
        current = find_deck(root, deck_id) if deck_id else None
        if current and expected_version is not None:
            check_deck_version(current, expected_version)
        owner = _check_binding(root, (current or {}).get("sync", {}))
        if current and sync_summary(current)["needsUpload"] and not discard_local:
            raise DeckSyncConflict(
                "This deck has local changes. Save them to the site or explicitly download "
                "the site version; a local backup will be kept."
            )
        with deck_sync_client(root) as client:
            remote = request(client, "GET", f"me/deck-sessions/{workspace_id}")
        state = remote.get("state", {})
        cards = _site_cards(state)
        notes = state.get("deepdeckLearner", {})
        deck = {
            **(current or {}),
            "schemaVersion": SCHEMA_VERSION,
            "id": deck_id or f"localdeck-{uuid.uuid4().hex[:12]}",
            "name": remote["name"],
            "description": remote.get("description") or "",
            "format": _site_format(state.get("format")),
            "cards": cards,
            "combos": notes.get("combos", []),
            "openingHands": notes.get("openingHands", []),
            "serverState": state,
            "keyCards": [
                name for name in state.get("keyCards") or [] if isinstance(name, str)
            ][:3],
            "isMetaDeck": bool(remote.get("isMetaDeck", False)),
            "version": int((current or {}).get("version", 0)) + 1,
            "createdAt": (current or {}).get("createdAt", _now()),
            "updatedAt": _now(),
            "origin": {"kind": "league", "versionId": remote.get("latestVersionId")},
        }
        fingerprint = content_fingerprint(deck)
        deck["sync"] = {
            "platformUrl": platform_url(),
            "ownerId": owner,
            "workspaceId": workspace_id,
            "deckId": remote.get("deckId"),
            "publishedVersionId": remote.get("latestVersionId"),
            "remoteFingerprint": _remote_fingerprint(remote),
            "syncedFingerprint": fingerprint,
            "syncedAt": _now(),
        }
        if not remote.get("hasUnpublishedChanges") and remote.get("latestVersionId"):
            deck["sync"]["publishedFingerprint"] = fingerprint
        # The site can hold a card by name and picture only: learn its colors now, for the lists.
        # The saved cards stay as the site sent them.
        complete_blank_cards(root, cards)
        return store_workspace(root, deck, backup=bool(current))


def delete_site_draft(root: Path, sync: dict[str, Any]) -> dict[str, Any]:
    """Delete the League site draft a local deck was linked to (`sync` is its binding).

    Called after the local deck is gone, so it reports instead of raising: `status` is
    `deleted`, `kept` (the League refused, e.g. a published deck's draft), `failed` or
    `notLinked`, with a `reason` for the last three. A published deck stays published."""
    workspace_id = str(sync.get("workspaceId") or "")
    if not workspace_id:
        return {"status": "notLinked", "reason": "It was not linked to a League site draft."}
    try:
        _check_binding(root, sync)
        with deck_sync_client(root) as client:
            request(client, "DELETE", f"me/deck-sessions/{_safe_id(workspace_id)}")
    except LeagueConflictError as error:
        return {"status": "kept", "reason": str(error)}
    except (OSError, ValueError) as error:
        return {"status": "failed", "reason": str(error)}
    return {"status": "deleted"}


def _exclusions_path(root: Path) -> Path:
    return root / ".deepdeck" / "sync-exclusions.json"


def sync_exclusions(root: Path) -> set[str]:
    """Local deck and site workspace ids the player unchecked in "Sync all" on this computer."""
    try:
        value = json.loads(_exclusions_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    ids = value.get("ids") if isinstance(value, dict) else None
    return {item for item in ids if isinstance(item, str)} if isinstance(ids, list) else set()


def set_sync_excluded(root: Path, ids: list[str], excluded: bool) -> list[str]:
    """Remember that "Sync all" leaves these decks alone, or stop leaving them alone."""
    chosen = {_safe_id(value) for value in ids}
    with replay_storage_lock(root, namespace="decks"):
        saved = sync_exclusions(root)
        result = sorted(saved | chosen if excluded else saved - chosen)
        path = _exclusions_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = path.with_suffix(".pending")
        pending.write_text(json.dumps({"ids": result}, indent=2) + "\n", encoding="utf-8")
        pending.replace(path)
    return result


SYNC_ACTIONS = ("toLocal", "toLeague", "unchanged", "conflict", "skip")


def plan_sync_all(root: Path) -> dict[str, Any]:
    """Dry run of "Sync all": what would be copied each way, without writing anything.

    A local deck and a site deck are the same deck when the local deck's sync binding names the
    site workspace (as import and push record it), or, for a local deck never linked, when the
    site workspace carries its `localDeckId` (the recovery link of `sync_deck`). Each side has
    changed when its fingerprint differs from the one recorded at the last sync; both changed
    is a conflict the player settles. Items: `key` (local deck id, else workspace id),
    `action` (one of `SYNC_ACTIONS`), `name`, `format`, `deckId`, `workspaceId`, `reason`,
    `excluded` (the player unchecked it on this computer)."""
    owner = _owner(root)
    platform = platform_url()
    with deck_sync_client(root) as client:
        listed = request(client, "GET", "me/deck-sessions")
        if not isinstance(listed, list):
            raise LeagueAccountError("The League did not return a deck workspace list.")
        remotes: dict[str, dict[str, Any]] = {}
        for item in listed:
            if isinstance(item, dict) and re.fullmatch(
                r"[A-Za-z0-9_-]{1,160}", str(item.get("id"))
            ):
                remotes[str(item["id"])] = item
        decks = [find_deck(root, str(item["id"])) for item in list_decks(root)]
        items: list[dict[str, Any]] = []
        claimed: set[str] = set()
        unlinked: list[dict[str, Any]] = []
        for deck in decks:
            sync = deck.get("sync", {})
            base = {
                "key": deck["id"],
                "deckId": deck["id"],
                "name": deck["name"],
                "format": deck["format"],
            }
            workspace_id = str(sync.get("workspaceId") or "")
            if not workspace_id:
                unlinked.append(deck)
                continue
            claimed.add(workspace_id)
            if sync.get("ownerId") != owner or sync.get("platformUrl") != platform:
                items.append(
                    {
                        **base,
                        "workspaceId": workspace_id,
                        "action": "skip",
                        "reason": "Linked to another League account or server.",
                    }
                )
                continue
            remote = remotes.get(workspace_id)
            if remote is None:
                items.append(
                    {
                        **base,
                        "workspaceId": workspace_id,
                        "action": "skip",
                        "reason": "Its site copy no longer exists.",
                    }
                )
                continue
            local_changed = sync.get("syncedFingerprint") != content_fingerprint(deck)
            remote_changed = sync.get("remoteFingerprint") != _remote_fingerprint(remote)
            if remote_changed:
                # The list may carry a summary only: confirm with the full workspace.
                remote = request(client, "GET", f"me/deck-sessions/{workspace_id}")
                remote_changed = sync.get("remoteFingerprint") != _remote_fingerprint(remote)
            action = (
                "conflict"
                if local_changed and remote_changed
                else "toLeague"
                if local_changed
                else "toLocal"
                if remote_changed
                else "unchanged"
            )
            items.append(
                {
                    **base,
                    "workspaceId": workspace_id,
                    "action": action,
                    "siteName": remote.get("name"),
                }
            )
        for deck in unlinked:
            base = {
                "key": deck["id"],
                "deckId": deck["id"],
                "name": deck["name"],
                "format": deck["format"],
            }
            match = next(
                (
                    (workspace_id, remote)
                    for workspace_id, remote in remotes.items()
                    if workspace_id not in claimed
                    and remote.get("state", {}).get("deepdeckLearner", {}).get("localDeckId")
                    == deck["id"]
                ),
                None,
            )
            if match is None:
                items.append({**base, "action": "toLeague", "reason": "New on the site."})
                continue
            workspace_id, remote = match
            claimed.add(workspace_id)
            same = _remote_fingerprint(remote) == _remote_fingerprint(_payload(deck))
            items.append(
                {
                    **base,
                    "workspaceId": workspace_id,
                    "action": "toLeague" if same else "conflict",
                    "siteName": remote.get("name"),
                }
            )
        for workspace_id, remote in remotes.items():
            if workspace_id in claimed:
                continue
            raw_format = remote.get("state", {}).get("format")
            try:
                game_format = _site_format(raw_format)
            except LeagueAccountError as error:
                items.append(
                    {
                        "key": workspace_id,
                        "workspaceId": workspace_id,
                        "name": str(remote.get("name") or "Site deck"),
                        "format": str(raw_format),
                        "action": "skip",
                        "reason": str(error),
                    }
                )
                continue
            items.append(
                {
                    "key": workspace_id,
                    "workspaceId": workspace_id,
                    "name": str(remote.get("name") or "Site deck"),
                    "format": game_format,
                    "action": "toLocal",
                    "reason": "New on this computer.",
                }
            )
    # A site deck keeps its choice once it has a copy here, whose key is the local deck id.
    excluded = sync_exclusions(root)
    for item in items:
        item["excluded"] = not excluded.isdisjoint({item["key"], str(item.get("workspaceId"))})
    counts = {action: sum(item["action"] == action for item in items) for action in SYNC_ACTIONS}
    return {"items": items, "counts": counts}


def apply_sync_all(root: Path, choices: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """Carry out "Sync all" through the single-deck import and push paths.

    The plan is computed again: an item is applied only when its action is still the one the
    player confirmed (`expected`: key -> action). A conflict is applied only with a choice
    (`choices`: key -> "local" | "league"); otherwise it is skipped. Nothing stops at the first
    failure; every item is reported."""
    plan = plan_sync_all(root)
    report: dict[str, list[dict[str, Any]]] = {
        "toLocal": [],
        "toLeague": [],
        "skipped": [],
        "failed": [],
    }
    for item in plan["items"]:
        action = item["action"]
        entry = {"key": item["key"], "name": item["name"]}
        if action == "unchanged":
            continue
        if item["excluded"]:
            report["skipped"].append(entry)
            continue
        if expected.get(item["key"]) != action:
            report["skipped"].append(
                {**entry, "reason": "It changed after the summary. Run Sync all again."}
            )
            continue
        if action == "skip":
            report["skipped"].append({**entry, "reason": item.get("reason", "")})
            continue
        force = discard = False
        if action == "conflict":
            choice = choices.get(item["key"])
            if choice == "local":
                action, force = "toLeague", True
            elif choice == "league":
                action, discard = "toLocal", True
            else:
                report["skipped"].append({**entry, "reason": "Conflict left as it is."})
                continue
        try:
            if action == "toLeague":
                sync_deck(root, item["deckId"], force=force)
            else:
                import_server_workspace(
                    root, item["workspaceId"], deck_id=item.get("deckId"), discard_local=discard
                )
        except (OSError, ValueError) as error:
            report["failed"].append({**entry, "reason": str(error)})
            continue
        report[action].append(entry)
    return report


def published_deck_version(root: Path, deck_id: str) -> str:
    if not deck_id.startswith("localdeck-"):
        return deck_id
    deck = find_deck(root, deck_id)
    summary = sync_summary(deck)
    if summary["needsPublishing"]:
        raise ValueError(
            f"Publish the current version of {deck['name']} before sending its agent to the League."
        )
    if deck.get("sync", {}).get("platformUrl") != platform_url():
        raise ValueError(f"{deck['name']} was published to another League server.")
    return str(summary["publishedVersionId"])


def league_deck_bindings(root: Path, mastered: Any, selected: list[str]) -> dict[str, str]:
    """The published League version of each deck an agent advertises when it is sent.

    The selected decks are the ones it plays: each must have its current version published on
    this League server, and an error names that deck. The agent's other mastered decks are
    advertised only when they already are; one that is not is left out rather than blocking a
    send that does not use it."""
    bindings = {deck: published_deck_version(root, deck) for deck in selected}
    for deck in mastered:
        if deck not in bindings:
            try:
                bindings[deck] = published_deck_version(root, deck)
            except ValueError:
                continue
    return bindings


def prepare_league_decks(root: Path, deck_ids: list[str]) -> dict[str, Any]:
    """Explicit deployment preparation; never evict an existing AI deck slot."""
    versions = list(dict.fromkeys(published_deck_version(root, value) for value in deck_ids))
    with deck_sync_client(root) as client:
        runtime = request(client, "GET", "runtime-config")
        if not isinstance(runtime, dict) or not isinstance(runtime.get("capabilities"), list):
            raise LeagueAccountError("The League did not confirm its supported capabilities.")
        if "ai-decks" not in runtime["capabilities"]:
            return {
                "deckVersionIds": versions,
                "pool": None,
                "slotManagementAvailable": False,
                "notice": "This release does not expose personal AI deck slots. Matchmaking validates the selected decks against the competition pool.",
            }
        try:
            pool = request(client, "GET", "me/ai-decks")
        except LeagueAuthenticationError:
            # The League keeps AI deck places to a website sign-in: an account key cannot read them.
            return {
                "deckVersionIds": versions,
                "pool": None,
                "slotManagementAvailable": False,
                "notice": "Choose your AI deck places on the League site. Matchmaking validates the selected decks against the competition pool.",
            }
        if not isinstance(pool, dict) or not isinstance(pool.get("items"), list):
            raise LeagueAccountError("The League did not return your AI deck slots.")
        owned = {str(item.get("deckVersionId")): item for item in pool["items"]}
        for version in versions:
            item = owned.get(version)
            if item and not item.get("selected"):
                pool = request(
                    client, "PUT", f"me/ai-decks/{_safe_id(item.get('deckId'))}", {"active": True}
                )
    return {"deckVersionIds": versions, "pool": pool, "slotManagementAvailable": True}
