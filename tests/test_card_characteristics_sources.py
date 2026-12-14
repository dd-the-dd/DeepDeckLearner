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
    flip = {"cardId": "flip", "scryfallId": BEAR_ID, "name": "Flip", "typeLine": "Creature",
            "power": "1", "toughness": "1", "layout": "transform"}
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
