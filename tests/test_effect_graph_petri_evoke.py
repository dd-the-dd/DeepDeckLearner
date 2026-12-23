"""Evoke (CR 702.74a), from hand-built Engine IR: a creature cast for its evoke cost is sacrificed
once it has entered. The sacrifice waits as a move of its controller's, so they may act before it
resolves, and the creature card reaches the graveyard, where other effects find it."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.cast_profile import cast_profile
from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
SEER: dict[str, Any] = {  # {3}{U} 1/1: when it enters, draw two cards; evoke {1}{U}
    "name": "Seer", "typeLine": "Creature — Spirit", "manaCost": "{3}{U}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 2}, "player": YOU}]},
              {"kind": "keywordAbility", "source": SELF,
               "ability": {"kind": "alternativeCost", "mode": "evoke",
                           "costs": [{"kind": "payMana", "manaCost": "{1}{U}"}]}}]}
HELPER: dict[str, Any] = {  # {T}: put a land card from your hand onto the battlefield (any time)
    "name": "Helper", "typeLine": "Creature — Elf", "manaCost": "{G}", "power": "1", "toughness": "1",
    "rules": [{"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
               "declaration": {"kind": "castingDeclaration", "decisions": []},
               "effects": [{"kind": "chooseCards", "id": "land", "player": YOU,
                            "minimum": {"kind": "integer", "value": 0}, "maximum": {"kind": "integer", "value": 1},
                            "candidates": {"kind": "cards", "where": {"kind": "cardTypeContains", "value": "Land"},
                                           "zone": {"kind": "hand", "player": YOU}}},
                           {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "land"},
                            "to": {"kind": "battlefield", "player": YOU, "tapped": False}}]}]}
CRYPT: dict[str, Any] = {  # a land: when it enters, put target creature card from your graveyard on top of your library
    "name": "Crypt", "typeLine": "Land", "manaCost": "",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "card", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "cards", "where": {"kind": "cardTypeContains", "value": "Creature"},
                                   "zone": {"kind": "graveyard", "player": YOU}}}]},
               "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "card"},
                            "to": {"kind": "library", "player": YOU, "position": "top"}}]},
              {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
               "effects": [{"kind": "addMana", "mana": "{B}", "player": YOU}]}]}
ISLAND: dict[str, Any] = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}


def _net() -> Any:
    return build_petri_net([SEER] * 4 + [HELPER] * 4 + [CRYPT] * 4 + [ISLAND] * 8, [WOLF] * 20)


def test_the_profile_keeps_the_evoke_mode() -> None:
    assert [alt.get("mode") for alt in cast_profile(SEER)["alternativeCosts"]] == ["evoke"]


def _position(net: Any) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Seer": 1, "hand:me:Crypt": 1, "bf:me:Helper": 1, "creatures:me": 1,
                    "perms:me": 1, "mana:me": 2, "mana:me:U": 2, "lib:me": 10, "lib:me:Island": 8,
                    "lib:me:Helper": 2})
    return marking


def test_the_evoked_creature_is_sacrificed_after_it_enters_and_its_draws_wait() -> None:
    net = _net()
    cast = net.settle(net.fire(_position(net), "cast:me:Seer@alt0"))
    assert cast["new:me:Seer"] == 1 and cast["evoked:me:Seer"] == 1 and cast["drawReq:me"] == 2
    sacrifice = net.transitions["trigger:me:Seer:evoke@new"]
    assert not sacrifice.urgent  # its controller may act first
    assert not any(net.enabled(cast, t) for t in net.transitions.values() if t.kind == "pass")
    # nothing at sorcery speed while the trigger is on the stack: a land play waits, the ability does not
    land = {"hand:me:Island": 1, "landDrops:me": 1}
    assert net.enabled({**_position(net), **land}, net.transitions["play:me:Island"])
    assert not net.enabled({**cast, **land}, net.transitions["play:me:Island"])
    assert net.enabled(cast, net.transitions["act:me:Helper:0:Crypt"])
    after = net.settle(net.fire(cast, sacrifice))
    assert after["gy:me:Seer"] == 1 and not after.get("new:me:Seer") and after["creaturesDied:me"] == 1
    assert after["drawReq:me"] == 2 and not after.get("evoked:me:Seer")
    # its card is drawn again: a land put onto the battlefield at instant speed puts it on top
    m = net.settle(net.fire(after, "act:me:Helper:0:Crypt"))
    m = net.settle(net.fire(m, "trigger:me:Crypt:enter0:Seer"))
    m = net.settle(net.fire(m, "draw:me:Seer@top"))
    assert m["hand:me:Seer"] == 1 and m["drawReq:me"] == 1


def test_the_sacrifice_may_come_before_the_draw_it_triggers_with() -> None:
    net = _net()
    cast = net.settle(net.fire(_position(net), "cast:me:Seer@alt0"))
    mover, sacrifice = Mover(net, "me", relevant=None, own_turn_moves=True), net.transitions["trigger:me:Seer:evoke@new"]
    assert cast["drawWaits:me"] == 2 and mover.beside_a_draw(sacrifice, cast)
    # a draw under way (a spell's) lets nothing in between, one of the two cards is enough
    assert not mover.beside_a_draw(sacrifice, {**cast, "drawReq:me": 3.0})


def test_a_cast_for_its_mana_cost_is_not_sacrificed() -> None:
    net = _net()
    assert not any(p.startswith("evoked:") for p, _ in net.transitions["cast:me:Seer"].outputs)


def test_the_sacrifice_does_nothing_once_the_creature_has_left() -> None:
    net = _net()
    cast = net.settle(net.fire(_position(net), "cast:me:Seer@alt0"))
    gone = {**cast, "new:me:Seer": 0, "creatures:me": 1, "perms:me": 1, "hand:me:Seer": 1}
    assert net.enabled(gone, net.transitions["trigger:me:Seer:evoke:gone"])
    assert not net.enabled(cast, net.transitions["trigger:me:Seer:evoke:gone"])
    after = net.fire(gone, "trigger:me:Seer:evoke:gone")
    assert not after.get("evoked:me:Seer") and not after.get("gy:me:Seer")


def test_a_card_put_on_top_is_one_more_seen_card() -> None:
    # the whole library seen and ordered: a card put on top keeps it seen whole, so the next draws
    # stay mine to choose, the known card pushed past the known depth included
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"trig:me:Crypt:enter0": 1, "gy:me": 1, "gy:me:Seer": 1, "lib:me": 3, "lib:me:Island": 3,
                    "libSeen:me": 3, "top:me:1:Island": 1, "top:me:2:Island": 1, "top:me:3:Island": 1, "known:me": 3})
    after = net.fire(marking, "trigger:me:Crypt:enter0:Seer")
    assert after["lib:me"] == 4 and after["libSeen:me"] == 4 and after["top:me:1:Seer"] == 1 and after["known:me"] == 3
