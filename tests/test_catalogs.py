from __future__ import annotations

import httpx
import pytest

from deepdeck_learner import catalogs


def test_artwork_proxy_rejects_unsafe_paths_as_catalog_errors(tmp_path):
    for bad in ("", "../a.jpg", "a/../b.jpg", "a.jpg?x=1", "a b.jpg", "noext"):
        with pytest.raises(catalogs.CatalogError):
            catalogs.scryfall_image(bad, tmp_path)


def test_missing_token_artwork_is_exact_bounded_and_cached(monkeypatch):
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={
                "data": [
                    {
                        "name": "Eldrazi Spawn",
                        "power": "0",
                        "toughness": "1",
                        "id": "spawn",
                        "image_uris": {
                            "normal": "https://cards.scryfall.io/normal/front/spawn.jpg"
                        },
                    },
                ]
            },
        )

    monkeypatch.setattr(catalogs.httpx, "get", get)
    catalogs.scryfall_card_artwork.cache_clear()
    artwork = catalogs.scryfall_card_artwork("Eldrazi Spawn Token", True, "0", "1")
    assert artwork["imageUrl"].endswith("/spawn.jpg")
    assert calls[0][1]["params"]["q"] == '!"Eldrazi Spawn" t:token'
    assert catalogs.scryfall_card_artwork("Eldrazi Spawn Token", True, "0", "1") == artwork
    assert len(calls) == 1
    assert catalogs.scryfall_card_artwork.cache_info().maxsize == 512
    catalogs.scryfall_card_artwork.cache_clear()


def test_missing_artwork_supports_alternate_faces_and_rejects_concealed_or_external_images(
    monkeypatch,
):
    catalogs.scryfall_card_artwork.cache_clear()
    monkeypatch.setattr(
        catalogs.httpx,
        "get",
        lambda url, **_: httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={
                "name": "Front // Back",
                "card_faces": [
                    {
                        "name": "Front",
                        "image_uris": {"normal": "https://cards.scryfall.io/front.jpg"},
                    },
                    {
                        "name": "Back",
                        "image_uris": {"normal": "https://cards.scryfall.io/back.jpg"},
                    },
                ],
            },
        ),
    )
    assert (
        catalogs.scryfall_card_artwork("Back")["imageUrl"] == "https://cards.scryfall.io/back.jpg"
    )
    for name in ["Hidden card", "Unknown card", "x\nattack", "x" * 151]:
        with pytest.raises(catalogs.CatalogError):
            catalogs.scryfall_card_artwork(name)
    catalogs.scryfall_card_artwork.cache_clear()
    monkeypatch.setattr(
        catalogs.httpx,
        "get",
        lambda url, **_: httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"image_uris": {"normal": "http://localhost/private"}},
        ),
    )
    assert catalogs.scryfall_card_artwork("Not an allowed image") is None
    catalogs.scryfall_card_artwork.cache_clear()


def test_public_deck_catalog_does_not_need_an_agent_key_but_competitions_do(monkeypatch) -> None:
    requests: list[httpx.Request] = []
    client_type = httpx.Client

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            request=request,
            json={"data": {"items": [], "pagination": {"page": 1}}},
        )

    transport = httpx.MockTransport(respond)
    monkeypatch.setenv("DEEPDECK_API_KEY", "ddl_agent_secret")
    monkeypatch.setattr(
        catalogs.httpx,
        "Client",
        lambda **kwargs: client_type(transport=transport, **kwargs),
    )

    catalogs.platform_decks("reanimator", "legacy")
    catalogs.active_competitions()

    assert [request.url.path for request in requests] == [
        "/api/v1/decks",
        "/api/v1/agents/catalog/competitions",
    ]
    assert "authorization" not in requests[0].headers
    assert requests[1].headers["Authorization"] == "Bearer ddl_agent_secret"


def test_downloaded_deck_count_excludes_tokens_and_keeps_their_snapshot(
    tmp_path, monkeypatch
) -> None:
    client_type = httpx.Client

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/decks/deck-version"
        assert "authorization" not in request.headers
        cards = [
            {
                "cardId": "island",
                "name": "Island",
                "quantity": 60,
                "section": "main",
                "typeLine": "Basic Land — Island",
            },
            {
                "cardId": "zombie-token",
                "name": "Zombie",
                "quantity": 1,
                "section": "sideboard",
                "typeLine": "Token Creature — Zombie",
            },
        ]
        return httpx.Response(
            200,
            request=request,
            json={
                "data": {
                    "name": "Token test",
                    "format": "legacy",
                    "cardCount": 61,
                    "cards": cards,
                }
            },
        )

    monkeypatch.setenv("DEEPDECK_API_KEY", "ddl_agent_secret")
    monkeypatch.setattr(
        catalogs.httpx,
        "Client",
        lambda **kwargs: client_type(transport=httpx.MockTransport(respond), **kwargs),
    )

    downloaded = catalogs.download_platform_deck(tmp_path, "deck-version")

    assert downloaded["cardCount"] == 60
    assert downloaded["rawCardCount"] == 61
    assert "zombie-token" in (tmp_path / ".deepdeck" / "decks" / "deck-version.json").read_text(
        encoding="utf-8"
    )


def test_many_missing_artworks_are_resolved_in_one_batched_scryfall_call(monkeypatch, tmp_path):
    monkeypatch.setattr(catalogs, "_artwork_by_name", {})
    posted: list[list[dict[str, str]]] = []

    def post_collection(identifiers, **kwargs):
        posted.append(identifiers)
        return {
            "data": [
                {
                    "id": f"id-{entry['name']}",
                    "name": entry["name"],
                    "image_uris": {"normal": f"https://cards.scryfall.io/normal/front/{index}.jpg"},
                }
                for index, entry in enumerate(identifiers)
                if entry["name"] != "Not a card"
            ]
        }

    monkeypatch.setattr(catalogs.scryfall, "post_collection", post_collection)
    # A position already resolved this card on this computer: no Scryfall call for it.
    (tmp_path / ".deepdeck").mkdir()
    (tmp_path / ".deepdeck" / "position-cards.json").write_text(
        '{"schemaVersion": "position-cards/v1", "cards": {"daze": {"name": "Daze",'
        ' "imageUrl": "https://cards.scryfall.io/normal/front/daze.jpg", "scryfallId": "daze"}}}',
        encoding="utf-8",
    )
    names = ["Delver of Secrets", "Force of Will", "Daze", "Not a card", "Delver of Secrets"]
    artwork = catalogs.scryfall_cards_artwork(
        [{"name": name, "token": False} for name in names], tmp_path
    )
    assert posted == [[{"name": "Delver of Secrets"}, {"name": "Force of Will"}, {"name": "Not a card"}]]
    assert [entry and entry["imageUrl"] for entry in artwork] == [
        "https://cards.scryfall.io/normal/front/0.jpg",
        "https://cards.scryfall.io/normal/front/1.jpg",
        "https://cards.scryfall.io/normal/front/daze.jpg",
        None,
        "https://cards.scryfall.io/normal/front/0.jpg",
    ]
    # Remembered: the next frame, or the next table, makes no call.
    catalogs.scryfall_cards_artwork([{"name": "Force of Will"}, {"name": "Not a card"}], tmp_path)
    assert len(posted) == 1
    for bad in ([{"name": "Hidden card"}], [{"name": ""}], [{"name": "x"}] * 129, ["Ponder"]):
        with pytest.raises(catalogs.CatalogError):
            catalogs.scryfall_cards_artwork(bad, tmp_path)
