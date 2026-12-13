from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from deepdeck_learner.app import create_app
from deepdeck_learner.deck_folders import core_of, deck_folders, list_diff, name_stem

BASE = {f"Card {i}": 4 for i in range(15)}  # 60 cards


def _deck(root: Path, deck_id: str, name: str, counts: dict[str, int], *, game_format: str = "legacy",
          created: str = "2026-01-01T00:00:00+00:00", sideboard: dict[str, int] | None = None) -> None:
    cards = [{"name": n, "quantity": q, "section": "main"} for n, q in counts.items()]
    cards += [{"name": n, "quantity": q, "section": "sideboard"} for n, q in (sideboard or {}).items()]
    path = root / ".deepdeck" / "decks" / f"{deck_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": deck_id, "name": name, "format": game_format, "version": 1,
                                "createdAt": created, "cards": cards}), encoding="utf-8")


def _variant(swaps: int) -> dict[str, int]:
    counts = dict(BASE)
    for i in range(swaps):
        counts.pop(f"Card {i}")
        counts[f"Other {i}"] = 4
    return counts


def _groups(result: dict, game_format: str = "legacy") -> list[dict]:
    return next(item["groups"] for item in result["formats"] if item["format"] == game_format)


def test_helpers() -> None:
    assert name_stem("Delver (variant) v2") == "delver"
    assert name_stem("Death & Taxes") == "death & taxes"
    assert core_of([{"A": 4, "B": 2}, {"A": 3, "C": 1}]) == {"A": 3}
    assert list_diff({"A": 3}, {"A": 4, "C": 1}) == {
        "added": [{"name": "A", "quantity": 1}, {"name": "C", "quantity": 1}], "removed": []}
    assert list_diff({"A": 4, "B": 2}, {"A": 2})["removed"] == [
        {"name": "A", "quantity": 2}, {"name": "B", "quantity": 2}]


def test_alike_decks_form_one_group_with_core_and_diffs(tmp_path: Path) -> None:
    _deck(tmp_path, "a", "Delver", BASE, created="2026-01-01", sideboard={"Side": 15})
    _deck(tmp_path, "b", "Delver v2", _variant(1), created="2026-02-01")  # Jaccard 56/64
    _deck(tmp_path, "c", "Burn", {f"Bolt {i}": 4 for i in range(15)})
    _deck(tmp_path, "d", "Delver", BASE, game_format="commander")

    groups = _groups(deck_folders(tmp_path))
    delver = next(g for g in groups if len(g["deckIds"]) == 2)
    assert delver["name"] == "Delver"
    assert delver["deckIds"] == ["a", "b"]
    assert delver["coreCount"] == 56
    by_deck = {v["deckId"]: v for v in delver["variants"]}
    assert by_deck["b"]["added"] == [{"name": "Other 0", "quantity": 4}]
    assert by_deck["a"]["addedCount"] == 4 and by_deck["a"]["removedCount"] == 0
    assert all(card["name"] != "Side" for card in by_deck["a"]["cards"])
    assert [g["deckIds"] for g in groups if g is not delver] == [["c"]]
    assert [g["deckIds"] for g in _groups(deck_folders(tmp_path), "commander")] == [["d"]]


def test_distant_lists_stay_apart(tmp_path: Path) -> None:
    _deck(tmp_path, "a", "Delver", BASE)
    _deck(tmp_path, "b", "Delver Remix", _variant(3))  # Jaccard 48/72 < 0.75
    assert len(_groups(deck_folders(tmp_path))) == 2


def test_corrections_endpoints_survive_regrouping(tmp_path: Path) -> None:
    _deck(tmp_path, "a", "Delver", BASE, created="2026-01-01")
    _deck(tmp_path, "b", "Delver v2", _variant(1), created="2026-02-01")
    _deck(tmp_path, "c", "Burn", {f"Bolt {i}": 4 for i in range(15)})
    client = TestClient(create_app(tmp_path))
    url = "/api/v1/deck-folders/corrections"
    assert client.post(url, json={"action": "split", "deckId": "b"}).status_code == 403
    headers = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}

    groups = _groups(client.post(url, headers=headers, json={"action": "split", "deckId": "b"}).json())
    assert sorted(len(g["deckIds"]) for g in groups) == [1, 1, 1]

    burn = next(g for g in groups if g["deckIds"] == ["c"])
    moved = _groups(client.post(url, headers=headers, json={"action": "move", "deckId": "b", "groupId": burn["id"]}).json())
    target = next(g for g in moved if "c" in g["deckIds"])
    assert sorted(target["deckIds"]) == ["b", "c"] and target["manual"]

    renamed = _groups(client.post(url, headers=headers, json={"action": "rename", "groupId": target["id"], "name": "Odd pile"}).json())
    assert next(g for g in renamed if "b" in g["deckIds"])["name"] == "Odd pile"

    # A new deck joins the corrected group of the deck it is most alike to (here Delver,
    # not the moved Delver v2); the corrections stand.
    closer_to_a = {**{k: v for k, v in BASE.items() if k != "Card 14"}, "New 0": 4}
    _deck(tmp_path, "e", "Delver v3", closer_to_a, created="2026-03-01")
    after = _groups(client.get("/api/v1/deck-folders").json())
    assert sorted(sorted(g["deckIds"]) for g in after) == [["a", "e"], ["b", "c"]]
    assert next(g for g in after if "b" in g["deckIds"])["name"] == "Odd pile"

    reset = _groups(client.post(url, headers=headers, json={"action": "reset", "deckId": "b"}).json())
    assert sorted(sorted(g["deckIds"]) for g in reset) == [["a", "b", "e"], ["c"]]

    assert client.post(url, headers=headers, json={"action": "move", "deckId": "zz", "groupId": burn["id"]}).status_code == 422
    assert client.post(url, headers=headers, json={"action": "explode"}).status_code == 422
