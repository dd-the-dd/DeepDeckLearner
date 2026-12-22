"""A card exiled until its source leaves the battlefield comes back when the source leaves, read
from hand-built Engine IR: the exile holds it, the source's leave trigger returns it; an Aura comes
back onto a creature without targeting it."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
RING: dict[str, Any] = {  # when it enters, exile another nonland permanent until it leaves
    "name": "Ring", "typeLine": "Enchantment", "manaCost": "{2}{W}",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "excludeSource": True,
                                   "where": {"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}}}}]},
               "effects": [{"kind": "exilePermanent", "linkToSource": True,
                            "permanent": {"kind": "chosenTarget", "id": "target"}}]},
              {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentLeftBattlefield", "object": SELF},
               "effects": [{"kind": "moveCards", "bind": "movedOntoBattlefield",
                            "cards": {"kind": "cardsExiledWithSource", "link": "pair"},
                            "to": {"kind": "battlefield", "tapped": False,
                                   "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}}}]}],
}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}
CHAIN: dict[str, Any] = {  # enchant creature, no other text
    "name": "Chain", "typeLine": "Enchantment — Aura", "manaCost": "{W}",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}}],
}


def _leave(net: Any, marking: dict[str, float]) -> dict[str, float]:
    """The Ring leaves (to its owner's hand): its leave trigger waits."""
    marking = {**marking, "bf:me:Ring": 0, "perms:me": marking.get("perms:me", 0) - 1, "hand:me:Ring": 1,
               "trig:me:Ring:1": 1}
    return marking


def test_an_exiled_creature_returns_when_its_source_leaves() -> None:
    net = build_petri_net([RING] * 20, [WOLF] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Ring": 1, "mana:me": 3, "mana:me:W": 3,
                    "bf:opponent:Wolf": 1, "creatures:opponent": 1, "perms:opponent": 1})
    exiled = net.settle(net.fire(marking, next(t for t in net.transitions if t.startswith("cast:me:Ring@Wolf")
                                               and "~" not in t and "@Wolf" in t and t.count("@") == 1)))
    assert exiled["held:me:Ring:opponent:Wolf"] == 1 and not exiled.get("bf:opponent:Wolf")
    left = _leave(net, exiled)
    assert not net.enabled(left, net.transitions["trigger:me:Ring:1"])  # it must return the Wolf
    back = net.fire(left, "trigger:me:Ring:1^Wolf")
    assert not back.get("held:me:Ring:opponent:Wolf") and back["creatures:opponent"] == 1
    assert sum(back.get(f"{z}:opponent:Wolf", 0) for z in ("bf", "new", "tapped")) == 1


def test_an_exiled_aura_returns_onto_a_creature_it_does_not_target() -> None:
    net = build_petri_net([RING] * 20, [CHAIN] * 10 + [WOLF] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"trig:me:Ring:1": 1, "held:me:Ring:opponent:Chain": 1, "exile:opponent": 1,
                    "bf:opponent:Wolf": 1, "creatures:opponent": 1, "perms:opponent": 1})
    returned = net.fire(marking, "trigger:me:Ring:1^Chain")
    assert returned["owed:opponent:attach:Chain"] == 1 and not returned.get("exile:opponent")
    back = net.fire(returned, "attach:opponent:Chain@opponent:Wolf")
    assert back["bf:opponent:Chain"] == 1 and back["bf:opponent:Wolf"] == 1 and not back.get("owed:opponent:attach:Chain")


def test_the_owner_of_a_returned_aura_chooses_what_it_enchants() -> None:
    """It enters under its owner's control, who chooses the creature (CR 303.4f): each creature
    it may enchant, mine too, is a choice the opponent owes (`owes`), not one of my trigger's."""
    net = build_petri_net([RING] * 10 + [WOLF] * 10, [CHAIN] * 10 + [WOLF] * 10)
    assert not any(t.startswith("trigger:me:Ring:1^Chain@") for t in net.transitions)
    picks = {t.id: t for t in net.transitions.values() if t.id.startswith("attach:opponent:Chain@")}
    assert {"attach:opponent:Chain@opponent:Wolf", "attach:opponent:Chain@me:Wolf"} <= set(picks)  # theirs, mine
    assert all(t.side == "opponent" and t.provenance["owes"] == "owed:opponent:attach:Chain" and not t.urgent
               for t in picks.values())


def test_the_reader_links_an_exiled_card_to_the_source_that_entered_just_before() -> None:
    net = build_petri_net([RING] * 20, [WOLF] * 20)

    def card(instance: str, number: int, definition: dict[str, Any], owner: str) -> dict[str, Any]:
        return {"instanceId": instance, "controller": owner, "owner": owner, "definition": definition,
                "flags": {f"trackedZoneObject:object:incarnation:{number}:{instance}": True}}

    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "exile": [],
                                "battlefield": [card("r1", 10, RING, "p1")]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [],
                                "exile": [card("w0", 4, WOLF, "p2"), card("w1", 11, WOLF, "p2")], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["held:me:Ring:opponent:Wolf"] == 1  # the one exiled after it entered, not before


def test_a_card_held_in_exile_is_no_move_waiting_on_the_stack() -> None:
    """The held card waits on nothing: the defender still blocks, and nothing resolves it."""
    from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Landmarks, Node

    net = build_petri_net([RING] * 10 + [WOLF] * 10, [WOLF] * 20)
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking.update({"bf:me:Ring": 1, "perms:me": 2, "held:me:Ring:opponent:Wolf": 1, "exile:opponent": 1,
                    "bf:me:Wolf": 1, "creatures:me": 1, "attacks:me": 1,
                    "bf:opponent:Wolf": 1, "creatures:opponent": 1, "perms:opponent": 1})
    attacking = net.settle(net.fire(marking, "attack:me:Wolf"))
    assert net.waiting(attacking) == []
    assert net.resolve_held(attacking).get("held:me:Ring:opponent:Wolf") == 1
    search = AndOrSearch(net, "me")
    node = Node(net.settle(net.fire(attacking, "pass:me:declareAttackers")), mine=False, blocks_ok=True)
    answers = search.their_children(node, Landmarks(), frozenset())
    assert any(steps and net.transitions[steps[0].transition].kind == "block" for steps, _ in answers)


HARE: dict[str, Any] = {"name": "Hare", "typeLine": "Creature — Hare", "manaCost": "{G}", "power": "1", "toughness": "1",
                        "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "hexproof"}}]}


def _aura(name: str, *modifiers: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Enchantment — Aura", "manaCost": "{W}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF,
         "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
         "modifiers": [{"objects": {"kind": "attachedPermanent", "attachment": SELF}, **m} for m in modifiers]}]}


SHACKLE = _aura("Shackle", {"kind": "grantKeyword", "keyword": "cantBlock"})
GIFT = _aura("Gift", {"kind": "modifyPowerToughness", "power": {"kind": "integer", "value": 2},
                      "toughness": {"kind": "integer", "value": 2}}, {"kind": "grantKeyword", "keyword": "trample"})


def _hare_decision() -> dict[str, Any]:
    """Their Hare (hexproof) wears their Gift and my Shackle, which a Ring's trigger put there."""
    def card(instance: str, definition: dict[str, Any], owner: str, on: str | None = None) -> dict[str, Any]:
        return {"instanceId": instance, "controller": owner, "owner": owner, "definition": definition,
                **({"attachedTo": on} if on else {})}

    return {"playerId": "p1", "observation": {
        "players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "exile": [],
                     "battlefield": [card("s1", SHACKLE, "p1", "h1")]},
                    {"id": "p2", "life": 20, "hand": [], "graveyard": [], "exile": [],
                     "battlefield": [card("h1", HARE, "p2"), card("g1", GIFT, "p2", "h1")]}],
        "activePlayer": 0, "step": "precombatMain"}}


def test_the_auras_of_a_creature_stay_on_it_as_a_trigger_returns_another() -> None:
    net = build_petri_net([RING] * 10 + [SHACKLE] * 10, [HARE] * 10 + [GIFT] * 10)
    gifted = net.aura_kinds[("opponent", "Gift", "opponent", "Hare")]
    both = net.aura_kinds[("me", "Shackle", "opponent", gifted)]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"trig:me:Ring:1": 1, "held:me:Ring:me:Shackle": 1, "exile:me": 1, f"bf:opponent:{gifted}": 1,
                    "bf:opponent:Gift": 1, f"enchants:opponent:Gift:opponent:{gifted}": 1,
                    "creatures:opponent": 1, "perms:opponent": 2})
    back = net.settle(net.fire(marking, f"trigger:me:Ring:1^Shackle@{gifted}"))
    assert back[f"bf:opponent:{both}"] == 1 and back["bf:me:Shackle"] == 1
    assert back["bf:opponent:Gift"] == 1 and not back.get("gy:opponent")  # their Aura did not fall
    assert back[f"enchants:opponent:Gift:opponent:{both}"] == 1


def test_the_reader_places_an_untargetable_creature_in_the_kind_an_aura_put_on_it_gives() -> None:
    net = build_petri_net([RING] * 10 + [SHACKLE] * 10, [HARE] * 10 + [GIFT] * 10)
    assert not any(t.kind == "cast" and t.card == "Shackle" and "Hare" in t.id for t in net.transitions.values())
    marking = marking_from_decision(net, _hare_decision())
    held = [k for q, k in net.kinds if q == "opponent" and marking.get(f"bf:opponent:{k}")]
    assert len(held) == 1 and {"cantBlock", "trample"} <= net.kinds[("opponent", held[0])]["keywords"]
