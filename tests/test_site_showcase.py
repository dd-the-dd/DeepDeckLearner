"""What leaves the computer when a tournament match is sent to the site, and who can send it."""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from test_competition_delete_and_size import event, service

from deepdeck_learner import league_account, site_showcase
from deepdeck_learner.app import create_app
from deepdeck_learner.competitions import record_result
from deepdeck_learner.site_showcase import bracket_of, draft_of, public_replay, slug_of, unsupported

WON = {
    "winner": "batch-seat-1",
    "winsByPlayerId": {"batch-seat-1": 2, "batch-seat-2": 1},
    "replayId": "batch-1-0001",
}


def card(number: int, name: str, **extra: Any) -> dict[str, Any]:
    return {
        "instanceId": f"batch-seat-1:art-{number}:{number}",
        "owner": "batch-seat-1",
        "controller": "batch-seat-1",
        "tapped": True,
        "counters": {"+1/+1": 2},
        "cardId": "flat duplicate",
        "definition": {
            "id": f"art-{number}",
            "name": name,
            "typeLine": "Creature",
            "rules": [{"kind": "secret"}],
        },
        **extra,
    }


def view() -> dict[str, Any]:
    """The player's table views, with everything that must stay on the computer beside them."""
    state = {
        "turnNumber": 3,
        "step": "combat",
        "seed": 1234,
        "agentDecision": {"thoughts": "bluff"},
        "outcome": {"winner": "batch-seat-1", "audit": "D:/private/audit.json"},
        "players": [
            {
                "id": "batch-seat-1",
                "name": "Legacy pilot v5",
                "agentId": "programmatic-1",
                "life": 0,
                "library": [None, None],
                "sideboard": [card(9, "Hidden sideboard card")],
                "battlefield": [card(1, "Llanowar Elves", strategy={"plan": "win"})],
            },
            {"id": "batch-seat-2", "name": "Other pilot", "hasLost": False, "hand": []},
        ],
        "stack": [
            {"id": "stack:1", "controller": "batch-seat-1", "card": card(2, "Goblin Token"), "x": 1}
        ],
        "events": [
            {"kind": "cast", "sequence": 1, "detail": {"cardName": "Llanowar Elves", "score": 0.7}}
        ],
    }
    art = "https://cards.scryfall.io/normal/front/a.jpg"
    return {
        "states": [state, state],
        "metadata": {"seed": 1234},
        "cardCatalog": {
            "art-1": {
                "name": "Llanowar Elves",
                "imageUrl": art,
                "urlBack": "http://127.0.0.1/back.jpg",
                "oracleText": "{T}: Add {G}.",
                "canonicalRules": [{"kind": "x"}],
                "quantity": 4,
            },
            "card-art:llanowar elves": {"name": "Llanowar Elves", "imageUrl": art},
            "token-art:goblin": {"name": "Goblin", "isToken": True, "imageUrl": art},
            "player-1:token-art:goblin": {"name": "Goblin", "isToken": True, "imageUrl": art},
            "art-7": {"name": "Card nobody drew", "imageUrl": art},
        },
    }


def tournament(count: int = 4, **extra: Any) -> dict[str, Any]:
    return event("single", count, name="Série Legacy n°1", **extra)


def test_a_recording_is_reduced_to_the_table() -> None:
    replay = public_replay(view(), "slug:m1", ["Ana", "Bo"])
    assert set(replay) == {"schemaVersion", "game", "spectator", "cardCatalog", "decisions"}
    assert [frame["sequenceNumber"] for frame in replay["decisions"]] == [1, 2]
    state = replay["decisions"][0]["observableState"]["state"]
    assert set(state) == {"turnNumber", "step", "outcome", "players", "stack", "events"}
    first, second = state["players"]
    assert (first["name"], second["name"]) == ("Ana", "Bo")
    # A zero and a `false` are facts of the table; hidden cards keep their count.
    assert first["life"] == 0 and second["hasLost"] is False and first["library"] == [None, None]
    assert first["battlefield"][0] == {
        "instanceId": "batch-seat-1:art-1:1",
        "owner": "batch-seat-1",
        "controller": "batch-seat-1",
        "tapped": True,
        "counters": {"+1/+1": 2},
        "definition": {
            "id": "art-1",
            "name": "Llanowar Elves",
            "typeLine": "Creature",
            "rules": [],
        },
    }
    assert set(replay["cardCatalog"]) == {
        "art-1",
        "card-art:llanowar elves",
        "token-art:goblin",
    }
    assert set(replay["cardCatalog"]["art-1"]) == {"name", "imageUrl", "oracleText"}
    text = json.dumps(replay)
    for private in ("1234", "thoughts", "audit", "programmatic", "plan", "secret", "0.7", "Hidden"):
        assert private not in text, private


def test_a_local_value_in_a_public_field_stops_the_sending() -> None:
    c = tournament()
    record_result(c, "m1", WON)
    names = {p["id"]: "Deck" for p in c["entrants"]}
    assert draft_of(c, "m1", view(), names)[1]["winner"] == c["matches"][0]["winner"]
    for private in ("D:/games/x.json", "C:\\games", "localdeck-12", "programmatic-ab"):
        leak = view()
        leak["states"][0]["step"] = private
        with pytest.raises(ValueError, match="Nothing was sent"):
            draft_of(c, "m1", leak, names)


def test_the_draft_holds_the_bracket_without_any_other_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c = tournament()
    names = {p["id"]: f"Deck of {p['id']}" for p in c["entrants"]}
    with pytest.raises(ValueError, match="finished match"):
        draft_of(c, "m1", view(), names)
    before = bracket_of(c)
    record_result(c, "m1", WON)
    record_result(c, "m2", WON)
    slug, draft = draft_of(c, "m1", view(), names)
    assert slug == slug_of(c) and slug.startswith("serie-legacy-n1-")
    assert draft["tournament"]["bracket"] == before
    assert before[2] == {
        "key": "m3",
        "round": 2,
        "slot": 0,
        "sources": [{"winnerOf": "m1"}, {"winnerOf": "m2"}],
    }
    assert draft["score"] == [2, 1] and draft["winner"] == draft["players"][0]
    assert draft["tournament"]["entrants"][0]["deckName"] == "Deck of p1"
    assert set(draft["tournament"]["entrants"][0]) <= {"key", "name", "deckName", "country"}
    replay = json.loads(gzip.decompress(base64.b64decode(draft["replayGzip"])))
    assert replay["game"]["id"] == f"{slug}:m1"
    # The same match gives the same bytes: sending again changes nothing.
    assert draft_of(c, "m1", view(), names) == (slug, draft)
    monkeypatch.setattr(site_showcase, "MAX_COMPRESSED", 100)
    with pytest.raises(ValueError, match="too long"):
        draft_of(c, "m1", view(), names)


def test_byes_are_kept_and_other_tournaments_are_refused() -> None:
    assert sum(None in match["sources"] for match in bracket_of(tournament(5))) == 3
    assert unsupported(tournament()) == ""
    assert "series" in unsupported(tournament(playoff_wins=2))
    assert "again every round" in unsupported(tournament(reseed=True))
    assert "single-elimination" in unsupported(event("swiss", 8))
    assert "single-elimination" in unsupported(event("single", 16, format="commander"))


class Site:
    """The site's administration routes, as the Learner sees them."""

    def __init__(self) -> None:
        self.administrator = True
        self.public: set[str] = set()
        self.sent: dict[str, dict[str, Any]] = {}
        self.writes: list[str] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1/")
        assert request.headers["authorization"] == "Bearer ddl_agent_test_only_value"
        if path == "me":
            return httpx.Response(200, json={"data": {"id": "user-1"}})
        if not self.administrator:
            return httpx.Response(403, json={"error": {"message": "Administrators only."}})
        if request.method == "PUT":
            self.writes.append(path)
            _, _, slug, _, match, _ = path.split("/")
            if match in self.public:
                return httpx.Response(409, json={"error": {"message": "This match is public."}})
            self.sent.setdefault(slug, {})[match] = {"state": "draft", "sentAt": "2026-12-30"}
            return httpx.Response(200, json={"data": {}})
        if path == "admin/showcase-tournaments":
            return httpx.Response(200, json={"data": {"items": [{"slug": s} for s in self.sent]}})
        return httpx.Response(200, json={"data": {"sent": self.sent[path.split("/")[-1]]}})


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Site:
    site = Site()
    original = httpx.Client
    monkeypatch.setenv("DEEPDECK_PLATFORM_URL", "https://league.test/api/v1")
    monkeypatch.setenv("DEEPDECK_API_KEY", "ddl_agent_test_only_value")
    monkeypatch.setattr(league_account, "_key_owners", {})
    monkeypatch.setattr(
        league_account.httpx,
        "Client",
        lambda **kwargs: original(transport=httpx.MockTransport(site.answer), **kwargs),
    )
    return site


def test_the_page_sends_a_draft_and_follows_its_state(
    tmp_path: Path, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEEPDECK_API_KEY", "ddl_agent_test_only_value")
    app = create_app(tmp_path)
    monkeypatch.setenv("DEEPDECK_API_KEY", "ddl_agent_test_only_value")
    with TestClient(app) as client:
        c = tournament()
        record_result(c, "m1", WON)
        service(tmp_path)[0]._save(c)
        path = f"/api/v1/local-competitions/{c['id']}"
        assert client.get(f"{path}/site").json() == {
            "available": True,
            "reason": "",
            "url": None,
            "matches": {},
        }
        send = f"{path}/matches/m1/site-draft"
        assert client.post(send, json=view()).status_code in {401, 403}
        assert site.writes == []
        headers = {"X-DeepDeck-Token": app.state.session_token}
        answer = client.post(send, json=view(), headers=headers)
        assert answer.status_code == 200, answer.text
        assert answer.json()["url"] == f"https://league.test/tournaments/{slug_of(c)}"
        status = client.get(f"{path}/site").json()
        assert status["matches"] == {"m1": {"state": "draft", "sentAt": "2026-12-30"}}
        assert (
            client.post(f"{path}/matches/m3/site-draft", json=view(), headers=headers).status_code
            == 422
        )
        assert (
            client.post(f"{path}/matches/m9/site-draft", json=view(), headers=headers).status_code
            == 404
        )
        site.public.add("m1")
        refused = client.post(send, json=view(), headers=headers)
        assert (refused.status_code, refused.json()["detail"]) == (409, "This match is public.")
        # Everybody but a site administrator: nothing to see, nothing sent.
        site.administrator = False
        assert client.get(f"{path}/site").json() == {"available": False}
        assert client.post(send, json=view(), headers=headers).status_code == 401
