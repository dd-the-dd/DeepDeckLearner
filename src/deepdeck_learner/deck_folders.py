"""Deck folders: Format > Common deck > Variant, computed when read.

Deck files are never changed. Within a format, decks whose main decks are alike
(Jaccard on copies, `GROUP_SIMILARITY`) form one *common deck* (single linkage, as
`deck_families`). Its *core* is what every variant holds (the fewest copies), and each
variant is shown as its difference from the core.

The player's corrections (move a deck, split it out, rename a group) live in
`.deepdeck/deck-folders.json` and survive regrouping: a corrected group is a *manual*
group with explicit members; a new deck alike to one of its members joins it.
"""

from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from deepdeck_examples.playbook.inference import deck_counts, deck_families, list_similarity

from .catalogs import _snapshot_items
from .deck_workshop import _write_json
from .formats import FORMATS

GROUP_SIMILARITY = 0.75
_GROUP_ID = re.compile(r"(?:g-[a-f0-9]{12}|auto:(?:legacy|commander|open):[A-Za-z0-9_.:-]{1,160})")
_DECK_ID = re.compile(r"[A-Za-z0-9_.:-]{1,160}")


def _corrections_path(root: Path) -> Path:
    return root / ".deepdeck" / "deck-folders.json"


def load_corrections(root: Path) -> dict[str, Any]:
    try:
        value = json.loads(_corrections_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = {}
    groups = value.get("groups") if isinstance(value, dict) else None
    members = value.get("members") if isinstance(value, dict) else None
    return {
        "groups": {
            str(key): {"name": str(item.get("name") or "")}
            for key, item in (groups or {}).items()
            if isinstance(item, dict) and _GROUP_ID.fullmatch(str(key))
        },
        "members": {
            str(deck): str(group)
            for deck, group in (members or {}).items()
            if _DECK_ID.fullmatch(str(deck)) and _GROUP_ID.fullmatch(str(group))
        },
    }


def main_counts(deck: Mapping[str, Any]) -> dict[str, int]:
    """Main-deck copies by name (commanders count; sideboard, companion and maybe-board do not)."""
    cards = deck.get("cards", [])
    if not isinstance(cards, list):
        return {}
    return deck_counts([
        card for card in cards
        if isinstance(card, Mapping) and card.get("section") not in {"companion", "considering"}
        and not card.get("isCompanion")
    ])


def name_stem(name: str) -> str:
    """'Delver (variant) v2' -> 'delver': the name without copy/version/variant suffixes."""
    stem = name.strip()
    while True:
        shorter = re.sub(
            r"\s*(\([^)]*\)|\[[^\]]*\]|[-–·:|]\s*(copy|variant|fork|test)\b.*|\bv\d+(\.\d+)*|#?\d+|\bcopy|\bvariant)\s*$",
            "", stem, flags=re.IGNORECASE,
        )
        if shorter == stem or not shorter:
            return stem.casefold()
        stem = shorter.rstrip(" -–·:|")


def core_of(lists: Sequence[Mapping[str, int]]) -> dict[str, int]:
    """The cards every list holds, each at the fewest copies any list has."""
    if not lists:
        return {}
    names = set(lists[0]).intersection(*lists[1:])
    return {name: min(counts[name] for counts in lists) for name in names}


def list_diff(base: Mapping[str, int], deck: Mapping[str, int]) -> dict[str, list[dict[str, Any]]]:
    added = [{"name": n, "quantity": c - base.get(n, 0)} for n, c in deck.items() if c > base.get(n, 0)]
    removed = [{"name": n, "quantity": c - deck.get(n, 0)} for n, c in base.items() if c > deck.get(n, 0)]
    key = lambda item: (-int(item["quantity"]), str(item["name"]))  # noqa: E731
    return {"added": sorted(added, key=key), "removed": sorted(removed, key=key)}


def _card_list(counts: Mapping[str, int]) -> list[dict[str, Any]]:
    return [{"name": n, "quantity": c} for n, c in sorted(counts.items(), key=lambda i: (-i[1], i[0]))]


def _group_name(decks: Sequence[Mapping[str, Any]]) -> str:
    stems = Counter(name_stem(str(deck["name"])) for deck in decks)
    oldest = decks[0]
    stem, count = stems.most_common(1)[0] if stems else ("", 0)
    if count >= 2 and list(stems.values()).count(count) == 1:
        # Display the stem with the casing of the oldest deck carrying it.
        for deck in decks:
            if name_stem(str(deck["name"])) == stem:
                original = str(deck["name"])
                return original[: len(stem)] if original.casefold().startswith(stem) else stem
    return str(oldest["name"])


def _library(root: Path) -> dict[str, dict[str, Any]]:
    library: dict[str, dict[str, Any]] = {}
    for summary, deck in _snapshot_items(root, FORMATS):
        library[summary["id"]] = {
            "id": summary["id"], "name": summary["name"], "format": summary["format"],
            "createdAt": str(deck.get("createdAt") or deck.get("updatedAt") or ""),
            "counts": main_counts(deck),
        }
    return library


def _assign(library: Mapping[str, Mapping[str, Any]], corrections: Mapping[str, Any]) -> dict[str, str]:
    """Deck id -> group id. Corrected decks keep their manual group; any other deck joins the
    manual group of the corrected deck of its automatic family it is most alike to (ties: the
    smaller deck id), else its family. Inputs are sorted, so the result never depends on file
    listing order or on the random ids of manual groups."""
    members = {d: g for d, g in corrections["members"].items() if d in library}
    assignment: dict[str, str] = {}
    for game_format in FORMATS:
        pool = {d: library[d]["counts"] for d in sorted(library) if library[d]["format"] == game_format}
        families = deck_families(pool, similarity=GROUP_SIMILARITY)
        for deck_id in pool:
            families.setdefault(deck_id, deck_id)  # empty lists stay alone
        by_family: dict[str, list[str]] = {}
        for deck_id in sorted(families):
            by_family.setdefault(families[deck_id], []).append(deck_id)
        for family, ids in sorted(by_family.items()):
            pinned = [d for d in ids if d in members]
            for deck_id in ids:
                if deck_id in members:
                    assignment[deck_id] = members[deck_id]
                elif pinned:
                    nearest = min(pinned, key=lambda d: (-list_similarity(pool[deck_id], pool[d]), d))
                    assignment[deck_id] = members[nearest]
                else:
                    assignment[deck_id] = f"auto:{game_format}:{family}"
    return assignment


def deck_folders(root: Path) -> dict[str, Any]:
    library = _library(root)
    corrections = load_corrections(root)
    assignment = _assign(library, corrections)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for deck_id, group_id in assignment.items():
        grouped.setdefault(group_id, []).append(library[deck_id])
    formats: dict[str, list[dict[str, Any]]] = {game_format: [] for game_format in FORMATS}
    for group_id, decks in grouped.items():
        decks.sort(key=lambda deck: (deck["createdAt"] or "~", deck["id"]))
        core = core_of([deck["counts"] for deck in decks])
        manual_name = corrections["groups"].get(group_id, {}).get("name", "")
        variants = []
        for deck in decks:
            diff = list_diff(core, deck["counts"])
            variants.append({
                "deckId": deck["id"], "name": deck["name"], "createdAt": deck["createdAt"] or None,
                "added": diff["added"], "removed": diff["removed"],
                "addedCount": sum(item["quantity"] for item in diff["added"]),
                "removedCount": sum(item["quantity"] for item in diff["removed"]),
                "cards": _card_list(deck["counts"]),
            })
        formats[decks[0]["format"]].append({
            "id": group_id,
            "name": manual_name or _group_name(decks),
            "renamed": bool(manual_name),
            "manual": group_id.startswith("g-"),
            "format": decks[0]["format"],
            "deckIds": [deck["id"] for deck in decks],
            "core": _card_list(core),
            "coreCount": sum(core.values()),
            "variants": variants,
        })
    return {
        "similarity": GROUP_SIMILARITY,
        "formats": [
            {"format": game_format, "groups": sorted(groups, key=lambda g: (str(g["name"]).casefold(), g["id"]))}
            for game_format, groups in formats.items()
        ],
    }


def _pin(corrections: dict[str, Any], group_id: str, deck_ids: Sequence[str]) -> str:
    """The manual id for `group_id`; an automatic group becomes manual with its members."""
    if group_id.startswith("g-"):
        corrections["groups"].setdefault(group_id, {"name": ""})
        return group_id
    manual = f"g-{uuid.uuid4().hex[:12]}"
    corrections["groups"][manual] = {"name": ""}
    for deck_id in deck_ids:
        corrections["members"][deck_id] = manual
    return manual


def correct_folders(root: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Apply one correction: move (deckId, groupId), split (deckId), rename (groupId, name),
    or reset (deckId: back to automatic grouping). Returns the regrouped folders."""
    action = str(payload.get("action", ""))
    current = deck_folders(root)
    groups = {g["id"]: g for fmt in current["formats"] for g in fmt["groups"]}
    deck_group = {deck_id: g for g in groups.values() for deck_id in g["deckIds"]}
    corrections = load_corrections(root)
    deck_id = str(payload.get("deckId", ""))
    group_id = str(payload.get("groupId", ""))
    if action in {"move", "split", "reset"} and deck_id not in deck_group:
        raise ValueError("Unknown deck.")
    if action in {"move", "rename"} and group_id not in groups:
        raise ValueError("Unknown deck group.")
    if action == "move":
        target = groups[group_id]
        if target["format"] != deck_group[deck_id]["format"]:
            raise ValueError("A deck can only join a group of its own format.")
        corrections["members"][deck_id] = _pin(corrections, group_id, target["deckIds"])
    elif action == "split":
        source = deck_group[deck_id]
        if len(source["deckIds"]) > 1 and not source["id"].startswith("g-"):
            # Keep the rest of the group together, so the split deck cannot pull it back.
            _pin(corrections, source["id"], [d for d in source["deckIds"] if d != deck_id])
        alone = f"g-{uuid.uuid4().hex[:12]}"
        corrections["groups"][alone] = {"name": ""}
        corrections["members"][deck_id] = alone
    elif action == "rename":
        name = str(payload.get("name", "")).strip()
        if len(name) > 120:
            raise ValueError("A group name must contain at most 120 characters.")
        manual = _pin(corrections, group_id, groups[group_id]["deckIds"])
        corrections["groups"][manual]["name"] = name
    elif action == "reset":
        corrections["members"].pop(deck_id, None)
    else:
        raise ValueError("Action must be move, split, rename or reset.")
    used = set(corrections["members"].values())
    corrections["groups"] = {key: value for key, value in corrections["groups"].items() if key in used}
    _write_json(_corrections_path(root), corrections)
    return deck_folders(root)
