from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from deepdeck_learner import card_models, scryfall

# Captured at import, before conftest swaps it for an offline stub.
REAL_SITE_LOOKUP = card_models._request_site_characteristics  # noqa: SLF001

BEAR_ID = "11111111-1111-4111-8111-111111111111"
GIANT_ID = "22222222-2222-4222-8222-222222222222"


def _creature(scryfall_id: str, name: str) -> dict[str, object]:
    return {"cardId": name.lower(), "scryfallId": scryfall_id, "name": name, "typeLine": "Creature"}


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, object]]]:
    monkeypatch.setattr(card_models, "_request_site_characteristics", REAL_SITE_LOOKUP)
    monkeypatch.setattr(card_models, "platform_url", lambda: "https://site.test/api/v1")
    sleeps: list[float] = []
    monkeypatch.setattr(scryfall.time, "sleep", sleeps.append)
    return []


def test_site_answers_without_calling_scryfall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    def post(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["json"]))
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "sourceScryfallId": BEAR_ID,
                        "card": {"power": "2", "toughness": "2", "layout": "normal"},
                    }
                ]
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(card_models.httpx, "post", post)
    [bear] = card_models.enrich_card_characteristics(tmp_path, [_creature(BEAR_ID, "Bear")])

    assert (bear["power"], bear["toughness"]) == ("2", "2")
    assert calls == [
        ("https://site.test/api/v1/cards/cheapest-printings", {"scryfallIds": [BEAR_ID]})
    ]
    cache = json.loads(
        (tmp_path / ".deepdeck" / "scryfall-card-characteristics.json").read_text("utf-8")
    )
    assert cache["schemaVersion"] == "scryfall-card-characteristics/v1"
    assert cache["cards"][BEAR_ID]["power"] == "2"


def test_site_miss_falls_back_to_scryfall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    def post(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["json"]))
        if url.startswith("https://site.test"):
            body = {
                "data": [{"sourceScryfallId": BEAR_ID, "card": {"power": "2", "toughness": "2"}}]
            }
        else:
            body = {"data": [{"id": GIANT_ID, "power": "7", "toughness": "7"}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(card_models.httpx, "post", post)
    bear, giant = card_models.enrich_card_characteristics(
        tmp_path, [_creature(BEAR_ID, "Bear"), _creature(GIANT_ID, "Giant")]
    )

    assert bear["power"] == "2"
    assert giant["power"] == "7"
    assert [url for url, _ in calls] == [
        "https://site.test/api/v1/cards/cheapest-printings",
        scryfall.COLLECTION_URL,
    ]
    assert calls[1][1] == {"identifiers": [{"id": GIANT_ID}]}


def test_scryfall_429_is_retried_after_retry_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    monkeypatch.setattr(card_models, "_request_site_characteristics", lambda ids: {})
    sleeps: list[float] = []
    monkeypatch.setattr(scryfall.time, "sleep", sleeps.append)
    responses = [
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.Response(200, json={"data": [{"id": GIANT_ID, "power": "7", "toughness": "7"}]}),
    ]

    def post(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["json"]))
        response = responses.pop(0)
        response.request = httpx.Request("POST", url)
        return response

    monkeypatch.setattr(card_models.httpx, "post", post)
    [giant] = card_models.enrich_card_characteristics(tmp_path, [_creature(GIANT_ID, "Giant")])

    assert giant["toughness"] == "7"
    assert len(calls) == 2
    assert 2.0 in sleeps


def test_scryfall_gives_up_after_repeated_429(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    monkeypatch.setattr(card_models, "_request_site_characteristics", lambda ids: {})

    def post(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["json"]))
        return httpx.Response(429, request=httpx.Request("POST", url))

    monkeypatch.setattr(card_models.httpx, "post", post)
    with pytest.raises(card_models.CardModelError, match="429"):
        card_models.enrich_card_characteristics(tmp_path, [_creature(GIANT_ID, "Giant")])
    assert len(calls) == scryfall.MAX_ATTEMPTS


def test_a_placeholder_id_is_asked_by_name_so_the_batch_is_not_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    def post(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["json"]))
        body: dict[str, object] = {"data": []}
        if "scryfall" in url:
            body = {"data": [{"id": GIANT_ID, "name": "Giant", "power": "5", "toughness": "5"}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(card_models.httpx, "post", post)
    monkeypatch.setattr(scryfall.httpx, "post", post)
    [giant] = card_models.enrich_card_characteristics(
        tmp_path, [_creature("workspace-card-0-Giant", "Giant")]
    )

    assert (giant["power"], giant["toughness"]) == ("5", "5")
    assert calls[-1][1] == {"identifiers": [{"name": "Giant"}]}


def test_a_scryfall_failure_does_not_stop_cards_that_have_their_stats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    def post(url: str, **kwargs: object) -> httpx.Response:
        return httpx.Response(400, json={}, request=httpx.Request("POST", url))

    monkeypatch.setattr(card_models.httpx, "post", post)
    monkeypatch.setattr(scryfall.httpx, "post", post)
    flip = {
        "cardId": "flip",
        "scryfallId": BEAR_ID,
        "name": "Flip",
        "typeLine": "Creature",
        "power": "1",
        "toughness": "1",
        "layout": "transform",
    }
    [card] = card_models.enrich_card_characteristics(tmp_path, [flip])
    assert card["power"] == "1"


def test_a_card_nobody_knows_is_not_asked_again_at_every_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    def post(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["json"]))
        return httpx.Response(200, json={"data": []}, request=httpx.Request("POST", url))

    monkeypatch.setattr(card_models.httpx, "post", post)
    monkeypatch.setattr(scryfall.httpx, "post", post)
    for _ in range(2):
        with pytest.raises(card_models.CardModelError):
            card_models.enrich_card_characteristics(tmp_path, [_creature(GIANT_ID, "Giant")])
    assert len(calls) == 2  # site + Scryfall once; the second match asks nobody


def test_two_writers_refreshing_at_once_keep_every_card_and_never_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request starting a match and the format pilot's background playbook compile refresh a
    new deck at the same time (the 0.3.9 release check's 500 on POST /api/v1/jobs): both read the
    cache before either saves it. Neither may fail on the other's file, and neither may drop the
    cards the other saved."""
    import threading

    both_read = threading.Barrier(2, timeout=10)

    def site(ids: list[str]) -> dict[str, dict[str, object]]:
        both_read.wait()  # Both writers have read the (empty) cache: they now save together.
        return {card_id: {"power": "2", "toughness": "2"} for card_id in ids}

    monkeypatch.setattr(card_models, "_request_site_characteristics", site)
    errors: list[BaseException] = []

    def refresh(scryfall_id: str, name: str) -> None:
        try:
            card_models.enrich_card_characteristics(tmp_path, [_creature(scryfall_id, name)])
        except BaseException as error:  # noqa: BLE001 - reported by the assertion below
            errors.append(error)

    writers = [
        threading.Thread(target=refresh, args=(BEAR_ID, "Bear")),
        threading.Thread(target=refresh, args=(GIANT_ID, "Giant")),
    ]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join(20)
    assert errors == []
    folder = tmp_path / ".deepdeck"
    cache = json.loads((folder / "scryfall-card-characteristics.json").read_text("utf-8"))
    assert {BEAR_ID, GIANT_ID} <= set(cache["cards"])
    assert not list(folder.glob("*.pending"))


def test_a_cache_that_cannot_be_saved_does_not_stop_the_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        card_models,
        "_request_site_characteristics",
        lambda ids: {card_id: {"power": "3", "toughness": "3"} for card_id in ids},
    )
    monkeypatch.setattr(card_models.time, "sleep", lambda seconds: None)

    def locked(self: Path, target: Path) -> Path:
        raise PermissionError(32, "The file is being used by another process")

    monkeypatch.setattr(Path, "replace", locked)
    [bear] = card_models.enrich_card_characteristics(tmp_path, [_creature(BEAR_ID, "Bear")])
    assert (bear["power"], bear["toughness"]) == ("3", "3")
    assert not list((tmp_path / ".deepdeck").glob("*.pending"))


WALKERS = {
    "Karn, the Great Creator": "5",
    "Tezzeret, Cruel Captain": "4",
    "Ugin, Eye of the Storms": "7",
    "Kaito, Bane of Nightmares": "4",
    "Jace, the Mind Sculptor": "3",
}


def _walkers() -> list[dict[str, object]]:
    return [
        {
            "cardId": name,
            "scryfallId": f"{index:08d}-1111-4111-8111-111111111111",
            "name": name,
            "typeLine": "Legendary Planeswalker",
        }
        for index, name in enumerate(WALKERS, 1)
    ]


def test_a_planeswalker_saved_without_its_loyalty_gets_the_printed_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    """The saved decks list no loyalty: the Engine then had it enter with none, and it died at once."""
    by_id = {str(card["scryfallId"]): WALKERS[str(card["name"])] for card in _walkers()}

    def post(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["json"]))
        data = [{"id": key, "loyalty": loyalty} for key, loyalty in by_id.items()]
        return httpx.Response(200, json={"data": data}, request=httpx.Request("POST", url))

    monkeypatch.setattr(card_models.httpx, "post", post)
    folder = tmp_path / ".deepdeck"
    folder.mkdir()
    # an answer kept before the loyalty was read does not count as one
    first = str(_walkers()[0]["scryfallId"])
    (folder / "scryfall-card-characteristics.json").write_text(
        json.dumps(
            {
                "schemaVersion": "scryfall-card-characteristics/v1",
                "cards": {first: {"power": None, "toughness": None, "layout": "normal"}},
            }
        ),
        encoding="utf-8",
    )
    for _ in range(2):
        cards = card_models.enrich_card_characteristics(tmp_path, _walkers())
        assert {card["name"]: card["loyalty"] for card in cards} == WALKERS
        assert [card_models.oracle_request(card)["loyalty"] for card in cards] == list(
            WALKERS.values()
        )
    assert [url for url, _ in calls] == [
        scryfall.COLLECTION_URL
    ]  # once, and not the site: it has none


def test_a_planeswalker_whose_loyalty_nobody_knows_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    def post(url: str, **kwargs: object) -> httpx.Response:
        return httpx.Response(200, json={"data": []}, request=httpx.Request("POST", url))

    monkeypatch.setattr(card_models.httpx, "post", post)
    with pytest.raises(
        card_models.CardModelError, match="printed loyalty for: Karn, the Great Creator"
    ):
        card_models.enrich_card_characteristics(tmp_path, _walkers()[:1])


def test_a_loyalty_is_asked_only_for_a_card_that_enters_as_a_planeswalker() -> None:
    [karn] = _walkers()[:1]
    assert card_models.requires_loyalty(karn)
    assert not card_models.requires_loyalty(_creature(BEAR_ID, "Bear"))
    assert not card_models.requires_loyalty({**karn, "isToken": True})
    assert not card_models.requires_loyalty({**karn, "typeLine": "Emblem — Karn"})
    # the faces of Tamiyo say it
    assert not card_models.requires_loyalty(
        {**karn, "typeLine": "Creature // Planeswalker — Tamiyo"}
    )


def _face(
    name: str, type_line: str, stats: str | None = None, loyalty: str | None = None
) -> dict[str, object]:
    return {
        "name": name,
        "typeLine": type_line,
        "power": stats,
        "toughness": stats,
        "loyalty": loyalty,
    }


def _two_faced_card(front: dict[str, object], back: dict[str, object]) -> dict[str, object]:
    return {
        "cardId": front["name"],
        "name": f"{front['name']} // {back['name']}",
        "typeLine": f"{front['typeLine']} // {back['typeLine']}",
        "layout": "transform",
        "faces": [front, back],
    }


def test_a_saga_that_becomes_a_creature_needs_no_power_of_its_own(tmp_path: Path) -> None:
    saga = _two_faced_card(
        _face("The Rise", "Legendary Enchantment — Saga"),
        _face("The Avatar", "Legendary Creature — Avatar", "4"),
    )

    [kept] = card_models.enrich_card_characteristics(tmp_path, [saga])

    assert kept == saga, "the front face prints no power: the back one keeps its own"


def test_a_two_faced_creature_takes_the_power_of_its_front_face(tmp_path: Path) -> None:
    werewolf = _two_faced_card(
        _face("Day", "Creature — Human", "1"), _face("Night", "Creature — Werewolf", "4")
    )

    [kept] = card_models.enrich_card_characteristics(tmp_path, [werewolf])

    assert (kept["power"], kept["toughness"]) == ("1", "1")


def test_a_back_face_without_its_power_is_looked_up_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list
) -> None:
    def post(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["json"]))
        faces = [
            {"name": "The Rise", "type_line": "Enchantment — Saga"},
            {
                "name": "The Avatar",
                "type_line": "Creature — Avatar",
                "power": "4",
                "toughness": "5",
            },
        ]
        body = {"data": [{"id": GIANT_ID, "layout": "transform", "card_faces": faces}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(card_models.httpx, "post", post)
    saga = _two_faced_card(
        _face("The Rise", "Enchantment — Saga"), _face("The Avatar", "Creature — Avatar")
    )
    saga["scryfallId"] = GIANT_ID

    for _ in range(2):
        [kept] = card_models.enrich_card_characteristics(tmp_path, [saga])

    assert (kept["faces"][1]["power"], kept["faces"][1]["toughness"]) == ("4", "5")
    assert kept.get("power") is None
    assert len(calls) == 1


def test_a_planeswalker_that_transforms_in_place_prints_no_loyalty_on_its_back() -> None:
    walker = "Legendary Planeswalker — Garruk"
    garruk = _two_faced_card(_face("Relentless", walker, None, "3"), _face("Cursed", walker))
    reborn = _two_faced_card(_face("Student", "Creature — Human", "1"), _face("Scholar", walker))

    assert not card_models.requires_face_characteristics(garruk)
    assert card_models.requires_face_characteristics(reborn), "it enters as its back face"
