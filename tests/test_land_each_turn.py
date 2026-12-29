"""What keeps a land drop from being lost: a net made in time, and lands whose
worth the net's moves say. The cards are invented."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from test_net_adversary import BEAR, ME, MOUNTAIN, WURM, card
from test_net_value import LAND, PASS, agent_with, race

from deepdeck_examples.effect_graph.deck_lines import DeckLine, DeckLines, Need, Seen, Tutor, Way
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet, Transition
from deepdeck_examples.effect_graph.resources import Resources

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
TAP = {"kind": "tap", "object": SELF}
HERE = {"kind": "zone", "zone": "library", "player": YOU}


def number(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def a_card(name: str, line: str, cost: str = "", *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": line, "manaCost": cost, "rules": list(rules)}


MANA = {"kind": "manaAbility", "source": SELF, "costs": [TAP], "effects": [{"kind": "addMana", "mana": "{C}", "player": YOU}]}
FIELD = a_card("Field", "Land", "", MANA)
GOLEM = {**a_card("Golem", "Artifact Creature — Golem", "{3}"), "power": "3", "toughness": "3"}
ROAD = a_card("Road", "Land", "", {
    "kind": "activatedAbility", "source": SELF, "costs": [TAP, {"kind": "sacrificePermanent", "permanent": SELF}], "effects": [
        {"kind": "chooseCards", "id": "found", "minimum": 0, "maximum": 1, "player": YOU,
         "candidates": {"kind": "cards", "where": {"kind": "cardTypeContains", "value": "Land"},
                        "zone": {"kind": "library", "player": YOU}}},
        {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "found"},
         "to": {"kind": "battlefield", "player": YOU, "tapped": False}}]})


def gains(chapter: int, ability: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF,
            "event": {"kind": "sagaChapterReached", "object": SELF, "chapters": [number(chapter)]},
            "effects": [{"kind": "grantAbility", "object": SELF, "duration": {"kind": "permanent"}, "ability": ability}]}


MAKER = {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{2}"}, TAP], "effects": [
    {"kind": "createTokens", "controller": YOU, "quantity": number(1),
     "token": {"types": ["Creature"], "subtypes": ["Sprite"], "colors": [], "power": number(1), "toughness": number(1)}}]}
TALE = a_card("Tale", "Enchantment Land — Saga", "", {
    "kind": "rulesMarker", "marker": "sagaProgression", "source": SELF, "finalChapter": number(3)},
    gains(1, MANA), gains(2, MAKER), {
        "kind": "triggeredAbility", "source": SELF, "effects": [{"kind": "gainLife", "player": YOU, "amount": number(1)}],
        "event": {"kind": "sagaChapterReached", "object": SELF, "chapters": [number(3)]}})
DECK = [FIELD] * 4 + [ROAD] * 4 + [TALE] * 4 + [GOLEM] * 8


def at(net: PetriNet, step: str = "end", **places: float) -> dict[str, float]:
    marking = {p: n for p, n in initial_marking(net, active="me", step=step, life=20).items() if not p.startswith("hand:")}
    return {**marking, **{p.replace("__", ":"): n for p, n in places.items()}}


def test_a_land_that_finds_one_is_worth_the_land_it_finds() -> None:
    net = build_petri_net(DECK, [BEAR])
    worth, hand = Resources(net), {"hand__me": 2, "hand__me__Golem": 2}
    found, road = (worth.cards(at(net, **{f"bf__me__{name}": 1}, **hand), "me") for name in ("Field", "Road"))
    nothing = worth.cards(at(net, **hand), "me")
    assert road == found > nothing
    # with none left to find it makes nothing
    bare = {**at(net, bf__me__Road=1, **hand), "lib:me:Field": 0, "lib:me:Tale": 0, "lib:me:Road": 0, "lib:me:Golem": 8}
    assert worth.cards(bare, "me") < found


def test_an_ability_a_chapter_gives_is_there_from_that_chapter_on() -> None:
    net = build_petri_net(DECK, [BEAR])
    mana = next(t.id for t in net.transitions.values() if t.kind == "mana" and t.card == "Tale" and t.side == "me")
    makes = next(t.id for t in net.transitions.values() if t.kind == "activate" and t.card == "Tale" and t.side == "me")
    played = net.settle(net.fire(at(net, "main1", hand__me=1, hand__me__Tale=1, landDrops__me=1), "play:me:Tale"))
    if played.get("trig:me:Tale:1"):
        played = net.fire(played, "trigger:me:Tale:1")
    assert not played.get("mana:me")  # the chapter gives the ability; it makes no mana itself
    paid = {**played, "mana:me": 2, "mana:me:C": 2}
    assert net.enabled(played, net.transitions[mana]) and not net.enabled(paid, net.transitions[makes])
    assert net.fire(played, mana)["mana:me"] == 1
    second = {**paid, "lore:me:Tale:1": 0, "lore:me:Tale:2": 1}
    assert net.enabled(second, net.transitions[mana]) and net.fire(second, makes)["new:me:Sprite"] == 1
    # tapped for mana in answer to its last chapter, it is sacrificed all the same, and is a land no more
    last = {**second, "lore:me:Tale:2": 0, "lore:me:Tale:3": 1, "bf:me:Tale": 0, "tapped:me:Tale": 1}
    gone = net.settle(last)
    assert gone["gy:me:Tale"] == 1 and not gone.get("tapped:me:Tale") and gone.get("lands:me", 0) == last["lands:me"] - 1
    # such a land is a land for the turn like another
    worth, hand = Resources(net), {"hand__me__Golem": 2.0, "landDrops__me": 1.0}
    with_it = worth.cards(at(net, "main1", hand__me=3, hand__me__Tale=1, **hand), "me")
    assert with_it > worth.cards(at(net, "main1", hand__me=2, **hand), "me")


def test_a_search_finds_no_card_the_library_does_not_hold() -> None:
    line = DeckLine(("Grove",), (Need((Way("Grove"),)),), 0.5, "landDrop")
    lines = DeckLines([line], lands=["Grove", "Road", "Field"], tutors=[Tutor("Road", frozenset({"Grove"}), True, waits=True)])
    there, gone = {"Grove": 1, "Field": 9}, {"Field": 10}
    for held in ({"hand": {"Road": 1}, "play": {}}, {"hand": {}, "play": {"Road": 1}}):
        # in hand or in play, the same: playing the land that searches loses nothing
        assert lines.assembled(line, Seen(**held, graveyard={}, library=there, unseen=10))[-1] == 1.0
        assert lines.assembled(line, Seen(**held, graveyard={}, library=gone, unseen=10))[-1] == 0.0


def test_while_no_net_of_the_deck_is_ready_the_cards_there_are_read_and_the_land_played(monkeypatch: Any) -> None:
    agent = agent_with(BEAR, MOUNTAIN, WURM, premove=False, max_ms=8000)
    built, gate = agent.planner._built, threading.Event()

    def slow(deck: Any, *given: Any) -> Any:
        if len(deck) == 3:  # (the whole deck)
            gate.wait(30)
        return built(deck, *given)

    monkeypatch.setattr(agent.planner, "_built", slow)
    asked = race("priority", [PASS, {**LAND, "cardInstanceId": "h1"}], "precombatMain")
    asked.game.raw["players"][0].update(landPlaysRemaining=1, battlefield=[card("b1", BEAR, ME)], hand=[
        {"instanceId": "h1", "definition": {**MOUNTAIN}}, {"instanceId": "h2", "definition": {**BEAR}}])
    try:
        asyncio.run(agent.make_decision(asked))
    finally:
        gate.set()
    assert agent.value_counters["net.atHand"] == 1 and not agent.value_counters["fallback.noNet"]
    assert agent.explain() is not None


def test_a_move_keeps_its_own_lists() -> None:
    net = PetriNet(["me", "opponent"])
    shared: list[Any] = []
    for name in "ab":
        net.add(Transition(name, "cast", "me", guards=shared, resets=shared))
    net.transitions["a"].guards.append("only its own")  # type: ignore[arg-type]
    assert not net.transitions["b"].guards and not net.transitions["a"].resets


def test_an_ability_used_once_a_turn_has_one_move_for_wherever_its_source_is() -> None:
    boast = {"kind": "activatedAbility", "source": SELF, "activationLimit": {"kind": "oncePerTurn"},
             "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "paid"}}], "effects": [
                 {"kind": "dealDamage", "source": SELF, "amount": number(1), "recipient": {"kind": "chosenTarget", "id": "struck"}}],
             "declaration": {"kind": "castingDeclaration", "decisions": [
                 {"kind": "chooseObjects", "id": "paid", "quantity": {"kind": "exactly", "value": number(1)}, "candidates": {
                     "kind": "permanents", "controller": YOU, "excludeSource": True,
                     "where": {"kind": "cardTypeContains", "value": "Artifact"}}},
                 {"kind": "chooseTargets", "id": "struck", "minimum": 1, "maximum": 1, "candidates": {"kind": "anyTarget"}}]}}
    raider = {**a_card("Raider", "Creature — Goblin", "{1}", boast), "power": "2", "toughness": "2"}
    net = build_petri_net([raider, GOLEM], [BEAR])
    moves = [t for t in net.transitions.values() if t.kind == "activate" and t.card == "Raider" and t.side == "me"]
    assert not any("source" in t.provenance for t in moves if "Raider" not in t.id[len("act:me:Raider"):])  # (its own target)
    ready = at(net, "main1", bf__me__Raider=1, creatures__me=2, perms__me=2, artifacts__me=1, once__me__Raider=1, bf__me__Golem=1)
    placed = {zone: {**ready, "bf:me:Raider": 0, f"{zone}:me:Raider": 1} for zone in ("bf", "tapped", "new", "done")}
    asks = [t for t in moves if net.enabled(ready, t) and "Raider" not in t.id[len("act:me:Raider"):]]
    assert asks and all(net.enabled(marking, t) for marking in placed.values() for t in asks)
    assert not any(net.enabled({**ready, "bf:me:Raider": 0}, t) or net.enabled({**ready, "once:me:Raider": 0}, t) for t in asks)
