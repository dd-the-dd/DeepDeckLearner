"""The opponent prevents "the next damage a source of your choice would deal to you this turn", unless
a player pays a price: which attacker they stop, when I pay, and what the net leaves unread. Invented
cards, hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_ward import read_ward, ward_marks
from deepdeck_examples.net_adversary import AdversarialPlannerAgent, _proof_paths

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
ONE = {"kind": "payMana", "manaCost": "{1}"}
SHIELD = {"kind": "preventDamage", "amount": {"kind": "all"}, "nextTimeOnly": True, "combatOnly": False,
          "duration": {"kind": "untilEndOfCurrentTurn"}, "recipient": YOU, "sourceChoice": {"where": None}}
OFFER = {"kind": "offerAction", "action": {"kind": "payCost", "cost": ONE, "player": YOU},
         "players": {"kind": "eachPlayer"}, "onDeclined": [SHIELD]}
PLAIN = "ward:opponent:Wurm"


def _creature(name: str, power: int, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power), "toughness": "5",
            "rules": list(rules)}


def _warder(effect: dict[str, Any]) -> dict[str, Any]:
    """An enchantment with "{1}: <effect>"."""
    return {"name": "Warder", "typeLine": "Enchantment", "manaCost": "{1}", "rules": [
        {"kind": "activatedAbility", "source": SELF, "costs": [ONE], "effects": [effect]}]}


WURM, OX = _creature("Wurm", 5), _creature("Ox", 5)
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
BOLT: dict[str, Any] = {"name": "Bolt", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
    "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                 "recipient": {"kind": "chosenTarget", "id": "target"}, "source": SELF}]}]}


def _prove(mine: list[str], *, life: int, theirs: int, lands: int = 0, effect: dict[str, Any] = OFFER,
           bolt: bool = False) -> Any:
    """My attackers against `life`, with `theirs` lands to use the ward and `lands` of mine."""
    net = build_petri_net([WURM, WURM, OX, BOLT, MOUNTAIN], [_warder(effect), MOUNTAIN])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for name in mine:
        marking[f"bf:me:{name}"] = marking.get(f"bf:me:{name}", 0) + 1
    marking.update({"creatures:me": len(mine), "bf:opponent:Warder": 1, "perms:opponent": 1 + theirs,
                    "startLife:opponent": life, "bf:opponent:Mountain": theirs, "lands:opponent": theirs,
                    "bf:me:Mountain": lands, "lands:me": lands})
    if bolt:
        marking.update({"hand:me:Bolt": 1, "hand:me": 1})
    search = AndOrSearch(net, "me")
    result = search.prove(marking, max_nodes=4000, max_seconds=20)
    result.search = search
    return result


@pytest.mark.parametrize("effect", [OFFER, SHIELD])
def test_a_ward_stops_one_attacker(effect: dict[str, Any]) -> None:
    assert _prove(["Wurm"], life=5, theirs=0, effect=effect).verified is True  # no mana for the ward
    assert _prove(["Wurm"], life=5, theirs=1, effect=effect).status == "unproven"
    assert _prove(["Wurm", "Ox"], life=5, theirs=1, effect=effect).verified is True  # the other one hits
    assert _prove(["Wurm", "Wurm"], life=5, theirs=1, effect=effect).verified is True
    assert _prove(["Wurm", "Ox"], life=10, theirs=1, effect=effect).status == "unproven"
    assert _prove(["Wurm", "Ox"], life=5, theirs=2, effect=effect).status == "unproven"  # one ward each


def test_i_pay_the_price_to_stop_it() -> None:
    result = _prove(["Wurm"], life=5, theirs=1, lands=1)
    assert result.status == "proven" and result.verified is True
    assert _prove(["Wurm"], life=5, theirs=2, lands=1).status == "unproven"  # they ask twice
    # a ward no one may pay for
    assert _prove(["Wurm"], life=5, theirs=1, lands=1, effect=SHIELD).status == "unproven"


class _Stub(Agent):
    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


def _offer(source: dict[str, Any], mine: list[str]) -> Decision:
    """The Engine's request as the ward resolves (`offered_player_accepts`): one option to decline, one to
    perform, no `choice`, and the ward's permanent as the source."""
    def card(instance: str, definition: dict[str, Any], seat: str, tapped: bool = False) -> dict[str, Any]:
        return {"instanceId": instance, "controller": seat, "tapped": tapped, "summoningSick": False,
                "definition": definition}

    asked = "offerAction:stack:7:seat-1:41"
    warder = card("w1", source, "seat-2")
    options = [{"id": f"{asked}:{i}", "kind": "chooseResolution", "playerId": "seat-1", "label": label,
                "cardInstanceId": "w1", "decisions": {"performOfferedAction": perform}}
               for i, (perform, label) in enumerate([(False, "Decline the offered action"),
                                                     (True, "Perform the offered action")])]
    fields = [[*(card(f"c{i}", _creature(name, 5), "seat-1") for i, name in enumerate(mine)),
               card("m1", MOUNTAIN, "seat-1")], [warder, card("m2", MOUNTAIN, "seat-2", tapped=True)]]
    game = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [],
            "players": [{"id": f"seat-{i + 1}", "life": life, "library": [], "hand": [], "battlefield": field,
                         "graveyard": []} for i, (life, field) in enumerate(zip((20, 5), fields, strict=True))]}
    return Decision(asked, "seat-1", {"id": asked, "kind": "resolutionChoice", "playerId": "seat-1",
                                      "sourceCard": warder, "sourceCardInstanceId": "w1", "options": options},
                    Game(game, "seat-1"))


def test_the_agent_answers_the_offer_as_its_line_does() -> None:
    result = _prove(["Wurm"], life=5, theirs=1, lands=1)
    andor, root = result.search, result.root
    line = {"net": andor.net, "andor": andor, "root": root, "node": root,
            "baseline": (view(andor.net, root.marking),) * 2}
    asked = [n for n, _, _ in _proof_paths(andor, root) if n.mine and andor.asked(n.marking)]
    assert asked
    agent = AdversarialPlannerAgent(_Stub())
    assert agent._planned_offer(_offer(_warder(OFFER), ["Wurm"])) is None  # no line to follow
    agent._line = line
    assert agent._planned_offer(_offer(OX, ["Wurm"])) is None  # the price of another card
    response = agent._planned_offer(_offer(_warder(OFFER), ["Wurm"]))
    assert response is not None and response.action_id == "offerAction:stack:7:seat-1:41:1"
    assert agent.counters["planned.offer"] == 1
    # a line that does not pay declines
    for node in asked:
        node.children = [(steps, child) for steps, child in node.children
                         if not andor.net.transitions[steps[-1].transition].provenance.get("pays")]
        for _, child in node.children:
            child.pn = 0.0
    response = agent._planned_offer(_offer(_warder(OFFER), ["Wurm"]))
    assert response is not None and response.action_id == "offerAction:stack:7:seat-1:41:0"


def test_damage_outside_combat_is_left_unread_while_they_can_use_the_ward() -> None:
    result = _prove([], life=3, theirs=1, lands=1, bolt=True)
    assert result.status == "unproven" and result.disproofs["approxUnreadPreventDamage"] >= 1
    assert _prove([], life=3, theirs=0, lands=1, bolt=True).verified is True


BURN = {"kind": "dealDamage", "amount": {"kind": "integer", "value": 3}, "source": SELF,
        "recipient": {"kind": "opponentsOf", "player": YOU}}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def _burns_when(event: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": event, "effects": [BURN]}


def _spell(name: str, *effects: dict[str, Any], sacrifice: bool = False) -> dict[str, Any]:
    """An instant for {R}, a creature of mine sacrificed as it is cast if `sacrifice`."""
    declaration: dict[str, Any] = {"kind": "castingDeclaration", "decisions": []}
    if sacrifice:
        declaration["additionalCosts"] = [
            {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost"}}]
        declaration["decisions"] = [{"kind": "chooseObjects", "id": "cost", "minimum": 1, "maximum": 1,
                                     "candidates": {"kind": "permanents", "controller": YOU, "where": CREATURE}}]
    return {"name": name, "typeLine": "Instant", "manaCost": "{R}", "rules": [
        {"kind": "spellAbility", "source": SELF, "declaration": declaration, "effects": list(effects)}]}


MOURNER = _creature("Mourner", 0, {  # whenever another creature dies, each opponent loses 1 life
    "kind": "triggeredAbility", "source": SELF,
    "event": {"kind": "permanentDied", "where": CREATURE, "excludeSource": True},
    "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 1},
                 "player": {"kind": "opponentsOf", "player": YOU}}]})
WAKE = _creature("Wake", 0, _burns_when({"kind": "permanentDied", "where": CREATURE, "excludeSource": True}))
RAIDER = _creature("Raider", 0, _burns_when({"kind": "declaredAttacker", "object": SELF}))
CRATER = {"name": "Crater", "typeLine": "Land", "manaCost": "",
          "rules": [_burns_when({"kind": "enterBattlefield", "object": SELF})]}
FLING = _spell("Fling", BURN, sacrifice=True)
AIMED = {"kind": "chosenTarget", "id": "player"}
EDICT = _spell(
    "Edict",
    {"kind": "chooseCards", "id": "given", "player": AIMED, "count": {"kind": "integer", "value": 1},
     "from": {"kind": "eachPermanent", "player": AIMED, "where": CREATURE}},
    {"kind": "sacrificePermanents", "player": AIMED, "objects": {"kind": "decisionResult", "decisionId": "given"}})
EDICT["rules"][0]["declaration"]["decisions"] = [{"kind": "chooseTargets", "id": "player", "minimum": 1, "maximum": 1,
                                                  "candidates": {"kind": "players", "where": {"kind": "isOpponentOf"}}}]


@pytest.mark.parametrize(("mine", "hand", "life"), [
    ({"tapped:me:Ox": 1, "tapped:me:Mourner": 1}, "Fling", 4),  # waits on the stack: its cost sets off a trigger
    ({}, "Crater", 3),  # a land's enter trigger
    ({"bf:me:Raider": 1}, None, 3),  # an attack trigger
    ({"tapped:me:Wake": 1}, "Edict", 3),  # the creature they choose to sacrifice
])
def test_no_win_by_damage_outside_combat_however_it_is_dealt(mine: dict[str, int], hand: str | None, life: int) -> None:
    net = build_petri_net([OX, MOURNER, WAKE, RAIDER, CRATER, FLING, EDICT, MOUNTAIN],
                          [_warder(OFFER), WURM, MOUNTAIN])
    for theirs in (0, 1):  # their lands: no mana for the ward, then enough for one
        marking = initial_marking(net, active="me", step="main1", life=20)
        marking.update({**mine, "creatures:me": len(mine), "bf:me:Mountain": 1, "lands:me": 1, "perms:me": 1 + len(mine),
                        "bf:opponent:Warder": 1, "tapped:opponent:Wurm": 1, "creatures:opponent": 1,
                        "bf:opponent:Mountain": theirs, "lands:opponent": theirs, "perms:opponent": 2 + theirs,
                        "startLife:opponent": life, **({f"hand:me:{hand}": 1, "hand:me": 1} if hand else {})})
        result = AndOrSearch(net, "me").prove(marking, max_nodes=4000, max_seconds=20)
        assert (result.status, result.verified is True) == (("unproven", False) if theirs else ("proven", True)), theirs
        assert not theirs or result.disproofs["approxUnreadPreventDamage"] >= 1


def test_only_the_wards_the_net_models_are_read() -> None:
    rule = {"kind": "activatedAbility", "costs": [ONE]}
    assert read_ward({**rule, "effects": [OFFER]}) is not None
    for changed in ({"amount": {"kind": "integer", "value": 2}}, {"nextTimeOnly": False}, {"recipient": SELF},
                    {"sourceChoice": {"where": {"kind": "colorContains", "value": "R"}}}):
        assert read_ward({**rule, "effects": [{**SHIELD, **changed}]}) is None


def test_the_shields_of_the_engine_are_read() -> None:
    net = build_petri_net([WURM, OX], [_warder(OFFER), WURM])
    placed = {"w": ("me", "Wurm"), "t": ("opponent", "Wurm")}
    shield = {"kind": "damagePreventionShield", "remaining": None, "recipient": {"playerId": "p2"},
              "sourcePermanentId": "w", "nextTimeOnly": True}
    unread = "approxUnreadPreventDamage"
    for changed, mark in (({}, PLAIN), ({"spent": True}, None), ({"recipient": {"playerId": "p1"}}, None),
                          ({"sourcePermanentId": "t"}, None), ({"sourcePermanentId": None}, unread),
                          ({"nextTimeOnly": False}, unread)):
        assert ward_marks(net, {**shield, **changed}, placed, "p1") == mark, changed
