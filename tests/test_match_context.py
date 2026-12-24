from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from deepdeck_learner import app as app_module
from deepdeck_learner.jobs import JobValidationError
from deepdeck_learner.match_context import (
    MIN_GAMES,
    MatchContexts,
    competition_event,
    favourite,
    head_to_head,
    plain_lands,
    possessive,
    results_favourite,
    top_reason,
    with_report,
)

TYPES = {
    "Mountain": ("Basic Land — Mountain", "({T}: Add {R}.)"),
    "Swamp": ("Basic Land — Swamp", "({T}: Add {B}.)"),
    "Badlands": ("Land — Swamp Mountain", "({T}: Add {B} or {R}.)"),
    "Wasteland": ("Land", "{T}: Add {C}.\n{T}, Sacrifice this land: Destroy target nonbasic land."),
    "Goblin Guide": ("Creature — Goblin Scout", "Haste"),
}


def snapshot(root: Path, deck_id: str, name: str, cards: list[tuple[str, int, str]], **extra: Any) -> None:
    folder = root / ".deepdeck" / "decks"
    folder.mkdir(parents=True, exist_ok=True)
    rows = [{"cardId": f"{deck_id}-{i}", "name": card, "quantity": count, "section": section,
             "imageUri": f"https://cards.scryfall.io/normal/front/{deck_id}{i}.jpg?1",
             **dict(zip(("typeLine", "oracleText"), TYPES.get(card, ("Instant", "")), strict=True))}
            for i, (card, count, section) in enumerate(cards)]
    (folder / f"{deck_id}.json").write_text(json.dumps({"name": name, "format": "legacy", "colors": ["B"],
                                                         "archetype": None, "cards": rows, **extra}), encoding="utf-8")


def two_decks(root: Path) -> None:
    snapshot(root, "aggro", "Aggro Deck", [("Goblin Guide", 4, "main"), ("Mountain", 16, "main"),
                                           ("Lightning Bolt", 2, "main"), ("Lightning Bolt", 2, "main"),
                                           ("Pyroblast", 3, "sideboard"), ("Brainstorm", 4, "considering")])
    snapshot(root, "reanimator", "Reanimator", [("Griselbrand", 2, "main"), ("Entomb", 4, "main"),
                                                ("Swamp", 10, "main")])


def report() -> dict[str, Any]:
    plan = {"rank": 1, "typicalTurn": 3, "curve": [0, 0.2, 0.4]}
    return {
        "samples": 1500,
        "verdict": {
            "me": {"deploy": {"curve": [0.1, 0.3, 0.5, 0.6]}, "lethalCurve": [0, 0, 0, 0.2, 0.5, 0.8]},
            "opponent": {"deploy": {"curve": [0.2, 0.4]}, "lethalCurve": [0, 0.3, 0.5, 0.6, 0.7, 0.75]},
        },
        "plans": {
            "me": [{**plan, "id": "line-1", "label": "Goblin Guide beats", "kind": "clock", "cards": ["Goblin Guide"],
                    "lethal": {"curve": [0, 0.3, 0.6]}},
                   {**plan, "id": "line-2", "label": "Burn", "kind": "burn", "cards": ["Lightning Bolt"],
                    "lethal": {"curve": [0, 0.1, 0.2]}},
                   {**plan, "id": "line-3", "label": "Nothing", "kind": "clock", "cards": ["Mountain"],
                    "lethal": {"curve": [0, 0, 0]}}],
            "opponent": [{**plan, "id": "line-1", "label": "Entomb into Griselbrand", "kind": "clock",
                          "cards": ["Entomb", "Griselbrand"], "lethal": {"curve": [0, 0.5, 0.7]}}],
        },
        "cards": {
            "me": [
                {"card": "Goblin Guide", "dropEarly": [0.05, 0.15, 0.2], "cutValue": 0.0, "cutEarly": [0, 0, 0],
                 "turnShift": 0.5, "tone": "good", "cuts": [], "reason": "carries lines #1"},
                {"card": "Lightning Bolt", "dropEarly": [0.0, 0.01, 0.02], "cutValue": 0.12, "cutEarly": [0, 0.05, 0.06],
                 "turnShift": 0.1, "tone": "good", "cuts": ["line-1"], "reason": "kills Griselbrand"},
                {"card": "Mountain", "dropEarly": [0.01, 0.0, 0.0], "cutValue": 0.0, "cutEarly": [0, 0, 0],
                 "turnShift": 0.0, "tone": "neutral", "cuts": [], "reason": "mana for the lines"},
                {"card": "Nothing", "dropEarly": [0, 0, 0], "cutValue": 0.0, "cutEarly": [0, 0, 0],
                 "turnShift": 0.0, "tone": "bad", "cuts": [], "reason": ""},
            ],
            "opponent": [
                {"card": "Entomb", "dropEarly": [0.3, 0.4, 0.3], "cutValue": 0.0, "cutEarly": [0, 0, 0],
                 "turnShift": 1.0, "tone": "good", "cuts": [], "reason": "carries lines #1"},
            ],
        },
        "cuts": [{"side": "me", "card": "Lightning Bolt", "line": "line-1", "text": "kills Griselbrand"},
                 {"side": "me", "card": "Lightning Bolt", "line": "line-1", "text": "kills Griselbrand"}],
    }


def wait_ready(contexts: MatchContexts, ids: list[str]) -> dict[str, Any]:
    for _ in range(200):
        value = contexts.get(ids, "legacy")
        if value["status"] != "pending":
            return value
        time.sleep(0.01)
    raise AssertionError("the context stayed pending")


def test_decklists_count_cards_by_name_and_use_the_cached_image_route(tmp_path: Path) -> None:
    two_decks(tmp_path)
    value = MatchContexts(tmp_path, lambda payload: report()).get(["aggro", "reanimator", "aggro"], "legacy")
    assert value["status"] == "ready" and value["favourite"] is None  # one deck twice: no pair to analyse, decklists only
    deck = value["decks"]["aggro"]
    assert deck["deckName"] == "Aggro Deck" and deck["colors"] == ["B"] and deck["archetype"] is None
    bolt = next(card for card in deck["main"] if card["name"] == "Lightning Bolt")
    assert bolt["count"] == 4 and bolt["imageUrl"].startswith("/api/scryfall-images/normal/front/")
    assert deck["sideboard"] == [{"name": "Pyroblast", "count": 3, "imageUrl": deck["sideboard"][0]["imageUrl"]}]
    assert "Brainstorm" not in {card["name"] for card in deck["main"]}
    assert deck["top"] == deck["plans"] == deck["answers"] == []


def test_the_first_request_is_pending_then_the_report_completes_the_decks(tmp_path: Path) -> None:
    two_decks(tmp_path)
    release = threading.Event()
    calls: list[dict[str, Any]] = []

    def slow(payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload)
        release.wait(5)
        return report()

    contexts = MatchContexts(tmp_path, slow)
    first = contexts.get(["aggro", "reanimator"], "Legacy")
    assert first["status"] == "pending" and first["decks"]["aggro"]["main"]  # decklists right away
    assert contexts.get(["aggro", "reanimator"], "legacy")["status"] == "pending"
    release.set()
    ready = wait_ready(contexts, ["aggro", "reanimator"])
    assert len(calls) == 1 and calls[0] == {"deckA": "aggro", "deckB": "reanimator", "format": "legacy", "onThePlay": True}
    aggro = ready["decks"]["aggro"]
    # Mountain scores but never makes the top three: a land that only taps for mana.
    assert [card["name"] for card in aggro["top"]] == ["Goblin Guide", "Lightning Bolt"]
    assert next(card for card in aggro["main"] if card["name"] == "Mountain")["rank"] == 3
    assert aggro["top"][0]["reason"] == "Carries 33% of the plan online by turn 4"
    assert aggro["top"][1]["reason"] == "Cuts Reanimator's main line (12 pts of their wins)"
    assert [(c["name"], c["rank"], c["tone"]) for c in aggro["main"][:2]] == [("Goblin Guide", 1, "good"), ("Lightning Bolt", 2, "good")]
    assert [(p["id"], p["share"]) for p in aggro["plans"]] == [("line-1", 0.75), ("line-2", 0.25)]
    assert aggro["plans"][0] == {"id": "line-1", "label": "Goblin Guide beats", "kind": "clock", "typicalTurn": 3,
                                 "share": 0.75, "pieces": ["Goblin Guide"]}
    assert aggro["answers"] == [{"card": "Lightning Bolt", "cuts": ["line-1"], "text": "Kills Griselbrand"}]
    assert ready["decks"]["reanimator"]["answers"] == []
    assert ready["favourite"]["deckVersionId"] == "reanimator" and ready["favourite"]["samples"] == 1500
    assert ready["favourite"]["source"] == "estimate"
    assert contexts.get(["aggro", "reanimator"], "legacy") == ready


def test_a_failed_analysis_is_unavailable_with_its_decklists(tmp_path: Path) -> None:
    two_decks(tmp_path)

    def broken(payload: dict[str, Any]) -> dict[str, Any]:
        raise JobValidationError("Choose a downloaded legacy playtest deck.")

    value = wait_ready(MatchContexts(tmp_path, broken), ["aggro", "reanimator"])
    assert value["status"] == "unavailable" and value["decks"]["aggro"]["main"]
    assert "legacy playtest deck" in value["reason"]


def test_a_missing_deck_or_bad_ids_never_start_the_analysis(tmp_path: Path) -> None:
    two_decks(tmp_path)
    contexts = MatchContexts(tmp_path, lambda payload: pytest.fail("no analysis"))
    assert contexts.get(["aggro", "missing"], "legacy")["status"] == "unavailable"
    with pytest.raises(JobValidationError):
        contexts.get(["../etc"], "legacy")
    with pytest.raises(JobValidationError):
        contexts.get(["a", "b", "c", "d", "e"], "legacy")


def test_a_mirror_keeps_one_deck_entry(tmp_path: Path) -> None:
    two_decks(tmp_path)
    value = with_report({"aggro": MatchContexts(tmp_path, lambda payload: report()).get(["aggro"], "legacy")["decks"]["aggro"]},
                        ["aggro", "aggro"], report())
    assert list(value["decks"]) == ["aggro"] and value["decks"]["aggro"]["top"][0]["name"] == "Goblin Guide"


def test_top_reason_falls_back_on_the_turn_shift_and_the_report_text() -> None:
    row = {"dropEarly": [0, 0, 0], "cutValue": 0, "cutEarly": [0, 0, 0], "turnShift": 2, "cuts": []}
    assert top_reason(row, [], {}, "Them") == "Brings the kill 2 turns earlier"
    assert top_reason({**row, "turnShift": 0, "reason": "matters late; x"}, [], {}, "Them") == "Matters late"
    no_base = {**row, "dropEarly": [0.1, 0, 0]}
    assert top_reason(no_base, [], {}, "Them") == "Without it, the plan is online by turn 2 10 pts less often"


def test_a_cut_names_a_short_line() -> None:
    row = {"dropEarly": [0, 0, 0], "cutValue": 0.2, "cutEarly": [0, 0, 0], "turnShift": 0, "cuts": ["line-2", "line-3"]}
    plans = {"line-2": {"rank": 2, "label": "Show and Tell → Emrakul, the Aeons Torn / Atraxa"},
             "line-3": {"rank": 3, "label": "Sneak Attack"}}
    assert top_reason(row, [], plans, "Sneak") == "Cuts Sneak's line #2 (20 pts of their wins)"
    assert top_reason({**row, "cuts": ["line-3"]}, [], plans, "Sneak") == "Cuts Sneak's Sneak Attack (20 pts of their wins)"


def test_favourite_reads_both_lethal_curves() -> None:
    even = {"samples": 10, "verdict": {"me": {"lethalCurve": [0.5]}, "opponent": {"lethalCurve": [0.5]}}}
    assert favourite(even, {"me": "a", "opponent": "b"}) == {"deckVersionId": "a", "winRate": 0.5, "samples": 10,
                                                             "source": "estimate"}
    fast = {"samples": 10, "verdict": {"me": {"lethalCurve": [0.9, 1]}, "opponent": {"lethalCurve": [0, 0.1]}}}
    assert favourite(fast, {"me": "a", "opponent": "b"})["winRate"] == 0.85  # never beyond 15-85 %
    # Burn against Doomsday as analysed: Doomsday's kill line is not modelled, so no estimate at all.
    no_plan = {"samples": 10, "verdict": {"me": {"lethalCurve": [0, 0.14, 0.59]},
                                          "opponent": {"lethalCurve": [0, 0.001, 0.009]}}}
    assert favourite(no_plan, {"me": "a", "opponent": "b"}) is None
    assert favourite({"verdict": {"me": {"lethalCurve": [0]}, "opponent": {"lethalCurve": [0]}}},
                     {"me": "a", "opponent": "b"}) is None


def test_competition_event_gives_stage_score_and_seat_records() -> None:
    competition = {
        "name": "Legacy Challenge",
        "entrants": [{"id": "e1", "name": "Alpha", "agentName": "IA v12", "deck_id": "aggro"},
                     {"id": "e2", "name": "Bea", "kind": "human", "deck_id": "reanimator"}],
        "standings": [{"id": "e1", "rank": 1, "wins": 3, "losses": 1, "draws": 1}, {"id": "e2", "wins": 2, "losses": 2}],
        "matches": [{"id": "m1", "stage": "final", "round": 1, "players": ["e1", "e2"], "status": "playing",
                     "seriesWins": [1, 0]},
                    {"id": "m2", "stage": "swiss", "round": 2, "players": ["e2", "e1"], "status": "done", "score": [2, 1]}],
    }
    final = competition_event(competition, "m1")
    assert final is not None
    assert (final["label"], final["stage"], final["score"]) == ("Legacy Challenge", "Grand final", "1-0")
    assert final["seats"][0] == {"deckVersionId": "aggro", "pilot": {"label": "IA v12", "kind": "ai"},
                                 "record": {"wins": 3, "losses": 1, "draws": 1}, "rank": 1}
    assert (final["seats"][1]["record"], final["seats"][1]["rank"]) == ({"wins": 2, "losses": 2, "draws": 0}, None)
    assert final["seats"][1]["pilot"] == {"label": "Bea", "kind": "human"}
    swiss = competition_event(competition, "m2")
    assert swiss is not None and swiss["stage"] == "Swiss · round 2" and swiss["score"] == "2-1"
    assert competition_event(competition, "nope") is None


def test_match_context_route_needs_the_token_and_answers_pending_first(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    two_decks(tmp_path)
    monkeypatch.setattr(app_module, "matchup_lines_report", lambda manager, payload, url: report())
    monkeypatch.setattr(app_module, "matchup_digest", lambda manager, payload, url: "rules-code")
    client = TestClient(app_module.create_app(tmp_path))
    token = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}
    url = "/api/v1/match-context?decks=aggro,reanimator"  # the format comes from the snapshots
    assert client.get(url).status_code == 403
    assert client.get(url, headers=token).json()["status"] == "pending"
    for _ in range(200):
        body = client.get(url, headers=token).json()
        if body["status"] == "ready":
            break
        time.sleep(0.01)
    assert body["status"] == "ready" and body["decks"]["aggro"]["top"] and body["event"] is None
    assert client.get("/api/v1/match-context?decks=", headers=token).status_code == 422
    unknown = client.get(url + "&competition=none&match=m1", headers=token).json()
    assert unknown["event"] is None


def test_a_computed_context_survives_a_restart_on_disk(tmp_path: Path) -> None:
    two_decks(tmp_path)
    calls: list[str] = []

    def counted(payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload["deckA"])
        return report()

    first = wait_ready(MatchContexts(tmp_path, counted, digest=lambda payload: "rules-1"), ["aggro", "reanimator"])
    assert first["status"] == "ready" and calls == ["aggro"]
    assert len(list((tmp_path / ".deepdeck" / "cache" / "match-context").glob("*.json"))) == 1

    def broken(payload: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("a restart must read the disk")

    restarted = wait_ready(MatchContexts(tmp_path, broken, digest=lambda payload: "rules-1"), ["aggro", "reanimator"])
    assert restarted == first
    # New rules (an Engine build or a rule fix): computed again.
    wait_ready(MatchContexts(tmp_path, counted, digest=lambda payload: "rules-2"), ["aggro", "reanimator"])
    assert calls == ["aggro", "aggro"]


def results(root: Path, games: list[tuple[str, str]], *, legacy: bool = False) -> None:
    """Recorded games: (result of aggro, result of reanimator)."""
    folder = root / ".deepdeck" / "statistics" / "matches"
    folder.mkdir(parents=True, exist_ok=True)
    for index, (a, b) in enumerate(games):
        rows = {"batch-seat-1": {"replayId": f"r{index}", "playerId": "batch-seat-1", "deckVersionId": "aggro", "result": a},
                "batch-seat-2": {"replayId": f"r{index}", "playerId": "batch-seat-2", "deckVersionId": "reanimator", "result": b}}
        (folder / f"{index}.json").write_text(json.dumps({"rows": rows}), encoding="utf-8")
        if legacy:  # the same game in an older per-agent results file: counted once
            agent = root / ".deepdeck" / "agents" / "agent-1"
            agent.mkdir(parents=True, exist_ok=True)
            with (agent / "local-results.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(rows["batch-seat-1"]) + "\n")


def test_recorded_games_between_the_two_decks_give_the_favourite(tmp_path: Path) -> None:
    two_decks(tmp_path)
    results(tmp_path, [("loss", "win")] * 13 + [("win", "loss")] * 6 + [("draw", "draw")], legacy=True)
    counts = head_to_head(tmp_path, "aggro", "reanimator")
    assert counts == {"aggro": 6, "reanimator": 13, "draws": 1, "games": 20}
    assert results_favourite(counts) == {"deckVersionId": "reanimator", "winRate": 0.65, "samples": 20, "source": "results"}
    assert head_to_head(tmp_path, "aggro", "aggro")["games"] == 0
    assert results_favourite({**counts, "games": MIN_GAMES - 1}) is None
    # Shown even before the analysis is done, and preferred over the estimate once it is.
    release = threading.Event()

    def slow(payload: dict[str, Any]) -> dict[str, Any]:
        release.wait(5)
        return report()

    contexts = MatchContexts(tmp_path, slow)
    assert contexts.get(["aggro", "reanimator"])["favourite"]["source"] == "results"
    release.set()
    assert wait_ready(contexts, ["aggro", "reanimator"])["favourite"]["source"] == "results"


def test_plain_lands_are_lands_that_only_tap_for_mana() -> None:
    cards = [{"name": name, "typeLine": kind, "oracleText": text} for name, (kind, text) in TYPES.items()]
    cards.append({"name": "Tundra", "typeLine": "Land — Plains Island", "oracleText": ""})
    cards.append({"name": "Gemstone Caverns", "typeLine": "Legendary Land",
                  "oracleText": "If this card is in your opening hand...\n{T}: Add {C}."})
    assert plain_lands({"cards": cards}) == {"Mountain", "Swamp", "Badlands", "Tundra"}


def field(root: Path) -> None:
    two_decks(root)
    snapshot(root, "control", "Control", [("Wasteland", 4, "main"), ("Counterspell", 4, "main")])
    snapshot(root, "elves", "Elves", [("Llanowar Elves", 4, "main"), ("Badlands", 4, "main")])


def pair_report(payload: dict[str, Any]) -> dict[str, Any]:
    """`report()` with the decks of the payload: the same cards for every opponent."""
    value = report()
    rows = {"aggro": value["cards"]["me"], "reanimator": value["cards"]["opponent"],
            "control": [{**value["cards"]["me"][2], "card": "Wasteland", "dropEarly": [0.2, 0.2, 0.2], "tone": "good"},
                        {**value["cards"]["me"][1], "card": "Counterspell", "cuts": ["line-1"]}],
            "elves": [{**value["cards"]["me"][0], "card": "Llanowar Elves"},
                      {**value["cards"]["me"][0], "card": "Badlands"}]}
    plans = {"aggro": value["plans"]["me"], "reanimator": value["plans"]["opponent"],
             "control": [], "elves": [{**value["plans"]["me"][0], "label": "Elves", "cards": ["Llanowar Elves"]}]}
    cuts = {"control": [{"card": "Counterspell", "line": "line-1", "text": f"counters {payload['deckB']}"}],
            "aggro": [{"card": "Lightning Bolt", "line": "line-1", "text": "kills Griselbrand"}]}
    a, b = payload["deckA"], payload["deckB"]
    value["cards"] = {"me": rows[a], "opponent": rows[b]}
    value["plans"] = {"me": plans[a], "opponent": plans[b]}
    value["cuts"] = ([{**cut, "side": "me"} for cut in cuts.get(a, [])]
                     + [{**cut, "side": "opponent", "text": f"counters {a}" if b == "control" else cut["text"]}
                        for cut in cuts.get(b, [])])
    return value


def test_four_decks_get_top_cards_plans_and_answers_against_the_field(tmp_path: Path) -> None:
    field(tmp_path)
    calls: list[tuple[str, str]] = []

    def run(payload: dict[str, Any]) -> dict[str, Any]:
        calls.append((payload["deckA"], payload["deckB"]))
        return pair_report(payload)

    seats = ["aggro", "reanimator", "control", "elves"]
    ready = wait_ready(MatchContexts(tmp_path, run), seats)
    assert ready["status"] == "ready" and ready["favourite"] is None
    # Every pair once, in seat order: six reports for four decks.
    assert sorted(calls) == sorted([("aggro", "reanimator"), ("aggro", "control"), ("aggro", "elves"),
                                    ("reanimator", "control"), ("reanimator", "elves"), ("control", "elves")])
    decks = ready["decks"]
    assert [card["name"] for card in decks["aggro"]["top"]] == ["Goblin Guide", "Lightning Bolt"]
    assert [plan["id"] for plan in decks["aggro"]["plans"]] == ["line-1", "line-2"]
    assert [card["name"] for card in decks["control"]["top"]] == ["Wasteland", "Counterspell"]  # Wasteland does something
    assert [card["name"] for card in decks["elves"]["top"]] == ["Llanowar Elves"]  # never the dual land
    assert decks["elves"]["plans"][0]["label"] == "Elves"
    counter = decks["control"]["answers"]
    assert len(counter) == 1 and counter[0]["card"] == "Counterspell" and counter[0]["cuts"] == ["line-1"]
    assert {"aggro", "reanimator", "elves"} <= {part.split()[-1] for part in counter[0]["text"].split("; ")}
    assert decks["reanimator"]["answers"] == []


def test_a_multiplayer_context_is_pending_until_every_pair_is_ready_and_fills_what_is_ready(tmp_path: Path) -> None:
    field(tmp_path)
    release = threading.Event()

    def run(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["deckB"] == "control":
            release.wait(5)
        return pair_report(payload)

    contexts = MatchContexts(tmp_path, run, workers=2)
    seats = ["aggro", "reanimator", "control"]
    for _ in range(200):
        value = contexts.get(seats, "legacy")
        if value["decks"]["aggro"]["top"]:
            break
        time.sleep(0.01)
    assert value["status"] == "pending" and value["decks"]["aggro"]["top"]  # aggro vs reanimator is in
    release.set()
    ready = wait_ready(contexts, seats)
    assert ready["status"] == "ready" and ready["decks"]["control"]["top"]


def test_a_duel_never_waits_behind_a_multiplayer_table(tmp_path: Path) -> None:
    field(tmp_path)
    release = threading.Event()

    def run(payload: dict[str, Any]) -> dict[str, Any]:
        if "elves" in (payload["deckA"], payload["deckB"]):
            release.wait(5)
        return pair_report(payload)

    contexts = MatchContexts(tmp_path, run)
    assert contexts.get(["control", "elves", "aggro"], "legacy")["status"] == "pending"  # blocked on elves
    try:
        assert wait_ready(contexts, ["aggro", "reanimator"])["status"] == "ready"
    finally:
        release.set()


def test_a_deck_name_ending_in_s_takes_a_bare_apostrophe() -> None:
    assert possessive("Reanimator") == "Reanimator's"
    assert possessive("Boros Humains") == "Boros Humains'"
    row = {"card": "Bolt", "dropEarly": [0, 0, 0], "cutValue": 0.1, "cutEarly": [0, 0, 0], "cuts": [], "turnShift": 0}
    assert top_reason(row, [], {}, "Boros Humains") == "Takes 10 pts off Boros Humains' wins"


def test_closing_never_waits_for_a_running_report_and_writes_no_cache(tmp_path: Path) -> None:
    """The Player's exit must not wait for a report: the workers are daemon threads that Python
    does not join at exit (a ThreadPoolExecutor's are), and a report finishing after `close()`
    writes no cache file."""
    import concurrent.futures.thread as executor_threads

    two_decks(tmp_path)
    started, release = threading.Event(), threading.Event()
    calls: list[dict[str, Any]] = []

    def slow(payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload)
        started.set()
        release.wait(5)
        return report()

    contexts = MatchContexts(tmp_path, slow, digest=lambda payload: "digest")
    assert contexts.get(["aggro", "reanimator"], "legacy")["status"] == "pending"
    assert started.wait(5)
    workers = list(contexts._pool._threads)
    assert workers and all(t.daemon for t in workers)
    assert not any(t in executor_threads._threads_queues for t in workers)
    contexts.close()
    # Another pair (the other deck on the play) is not started any more.
    assert contexts.get(["reanimator", "aggro"], "legacy")["status"] == "pending"
    release.set()
    for worker in workers:
        worker.join(5)
        assert not worker.is_alive()
    assert len(calls) == 1  # Nothing new started after close().
    assert not list((tmp_path / ".deepdeck" / "cache").rglob("*.json"))
    assert not list((tmp_path / ".deepdeck" / "cache").rglob("*.pending"))
