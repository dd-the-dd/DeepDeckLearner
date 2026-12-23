"""The triggers the cost of a spell or an ability sets off are above it on the stack: they resolve
before its effect (CR 601.2h, 603.3b). Read from hand-built Engine IR with invented cards."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
NONTOKEN = {"kind": "and", "operands": [CREATURE, {"kind": "not", "operand": {"kind": "isToken"}}]}
EVENT_CARD = {"kind": "triggeringCard"}
ONE = {"kind": "integer", "value": 1}


def creature(name: str, *rules: Any, power: int = 1, toughness: int = 1) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{1}{B}", "power": str(power),
            "toughness": str(toughness), "rules": list(rules)}


DRAINER = creature("Drainer", {  # when it enters, each opponent loses 2 life
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
    "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 2},
                 "player": {"kind": "opponentsOf", "player": YOU}}]}, power=2)
BEAR = creature("Bear", power=2, toughness=2)
RETURNER: dict[str, Any] = {  # Aura: when enchanted creature dies, return that card to the battlefield
    "name": "Returner", "typeLine": "Enchantment — Aura", "manaCost": "{1}{B}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "attachedPermanentDied"},
         "effects": [{"kind": "moveCards", "cards": EVENT_CARD, "to": {"kind": "battlefield", "player": YOU}}]}]}
MOURNER: dict[str, Any] = {  # whenever a nontoken creature you control dies, you may exile it; if you do, a copy
    "name": "Mourner", "typeLine": "Enchantment", "manaCost": "{2}{B}", "rules": [{
        "kind": "triggeredAbility", "source": SELF,
        "event": {"kind": "permanentDied", "where": NONTOKEN, "player": YOU, "excludeSource": True},
        "effects": [{"kind": "optionalAction", "player": YOU,
                     "action": {"kind": "moveCards", "cards": EVENT_CARD, "to": {"kind": "exile"}},
                     "onPerformed": [{"kind": "createTokens", "controller": YOU, "quantity": ONE,
                                      "token": {"kind": "copyOf", "object": EVENT_CARD, "except": [
                                          {"kind": "setBasePowerToughness", "power": ONE, "toughness": ONE}]}}]}]}]}
FODDER = {"kind": "chooseObjects", "id": "fodder", "quantity": {"kind": "exactly", "value": ONE},
          "candidates": {"kind": "permanents", "where": CREATURE, "controller": YOU}}
SACRIFICE = {"kind": "sacrificePermanent", "bindPowerAs": "sacrificedPower",
             "permanent": {"kind": "chosenObject", "id": "fodder"}}
RAZE: dict[str, Any] = {  # as an additional cost, sacrifice a creature; destroy target creature
    "name": "Raze", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "additionalCosts": [SACRIFICE], "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}, FODDER]},
        "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "target"}}]}]}
ALTAR: dict[str, Any] = {  # sacrifice a creature: you gain 1 life
    "name": "Altar", "typeLine": "Artifact", "manaCost": "{2}", "rules": [{
        "kind": "activatedAbility", "source": SELF, "costs": [SACRIFICE],
        "declaration": {"kind": "castingDeclaration", "decisions": [FODDER]},
        "effects": [{"kind": "gainLife", "amount": ONE, "player": YOU}]}]}


HURL: dict[str, Any] = {  # as an additional cost, sacrifice a creature; damage equal to its power to target player
    "name": "Hurl", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "additionalCosts": [SACRIFICE], "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "players"}}, FODDER]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "decisionResult", "decisionId": "sacrificedPower"},
                     "recipient": {"kind": "chosenTarget", "id": "target"}, "source": SELF}]}]}


def _marking(net: Any, **more: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Drainer": 1, "creatures:me": 1, "perms:me": 2, "bf:opponent:Bear": 1,
                    "creatures:opponent": 1, "perms:opponent": 1, "hand:me": 1, "hand:me:Raze": 1,
                    "mana:me": 1, "mana:me:B": 1, **more})
    return marking


def _razes(net: Any) -> list[str]:
    """My casts of Raze on the Bear that sacrifice the Drainer from the battlefield, untapped."""
    return [t.id for t in net.transitions.values() if t.kind == "cast" and t.card == "Raze"
            and {"bf:me:Drainer"} <= {p for p, _ in t.inputs}
            and "bf:opponent:Bear" in {p for p, _ in (*t.inputs, *t.reads)}]


def test_a_forced_trigger_of_the_cost_resolves_before_the_effect() -> None:
    net = build_petri_net([RAZE] * 5 + [DRAINER] * 10 + [RETURNER] * 5, [BEAR] * 20)
    marking = _marking(net, **{"bf:me:Returner": 1, "enchants:me:Returner:me:Drainer": 1})
    [cast] = _razes(net)
    waiting = net.settle(net.fire(marking, cast))
    # the Aura returned the Drainer, which drained, and the target is still there
    assert waiting["new:me:Drainer"] == 1 and waiting["lifeLost:opponent"] == 2
    assert waiting["bf:opponent:Bear"] == 1 and not waiting.get("gy:me:Raze")
    done = net.resolve_held(waiting)
    assert not done.get("bf:opponent:Bear") and done["gy:opponent:Bear"] == 1 and done["gy:me:Raze"] == 1
    assert not any(v and p.startswith(("held:", "stack:", "trig:", "there:")) for p, v in done.items())
    assert done["creaturesDied:me"] == 1 and done["creaturesDied:opponent"] == 1


def _self_razes(net: Any) -> list[str]:
    """My casts of Raze that sacrifice a Drainer from the battlefield and target a Drainer there."""
    return [t.id for t in net.transitions.values() if t.kind == "cast" and t.card == "Raze"
            and "bf:me:Drainer" in {p for p, _ in t.inputs} and "bf:me:Drainer" in {p for p, _ in t.reads}]


def test_a_spell_whose_target_paid_for_it_does_nothing_to_the_card_that_returned() -> None:
    net = build_petri_net([RAZE] * 5 + [DRAINER] * 10 + [RETURNER] * 5, [BEAR] * 20)
    marking = _marking(net, **{"bf:me:Returner": 1, "enchants:me:Returner:me:Drainer": 1})
    [cast] = _self_razes(net)
    waiting = net.settle(net.fire(marking, cast))
    assert waiting["new:me:Drainer"] == 1  # back on the battlefield, a new object
    done = net.resolve_held(waiting)
    assert done["new:me:Drainer"] == 1 and done["creaturesDied:me"] == 1
    assert done["gy:me:Raze"] == 1 and not done.get("gy:me:Drainer")
    assert not any(v and p.startswith(("held:", "stack:", "trig:", "there:")) for p, v in done.items())


def test_a_spell_paid_with_another_of_its_kind_still_takes_its_target() -> None:
    net = build_petri_net([RAZE] * 5 + [DRAINER] * 10 + [RETURNER] * 5, [BEAR] * 20)
    marking = _marking(net, **{"bf:me:Returner": 1, "enchants:me:Returner:me:Drainer": 1, "bf:me:Drainer": 2,
                               "creatures:me": 2, "perms:me": 3})
    [cast] = _self_razes(net)
    done = net.resolve_held(net.settle(net.fire(marking, cast)))
    assert done["creaturesDied:me"] == 2 and done["gy:me:Raze"] == 1
    assert not any(v and p.startswith(("held:", "stack:", "there:")) for p, v in done.items())


def test_a_trigger_that_asks_is_answered_before_the_effect() -> None:
    from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Landmarks, Node

    net = build_petri_net([RAZE] * 5 + [DRAINER] * 10 + [MOURNER] * 5, [BEAR] * 20)
    [cast] = _razes(net)
    waiting = net.settle(net.fire(_marking(net, **{"bf:me:Mourner": 1}), cast))
    assert waiting["gy:me:Drainer"] == 1 and waiting["trig:me:Mourner:0@Drainer"] == 1
    assert net.resolve_held(waiting) == waiting  # not before my answer
    search = AndOrSearch(net, "me")
    (_, passed), *_ = search.their_children(Node(waiting, mine=False), Landmarks(), frozenset())
    assert passed.mine and passed.marking["bf:opponent:Bear"] == 1
    moves = {steps[-1].transition: child for steps, child in search.my_children(passed)}
    assert set(moves) == {"trigger:me:Mourner:0@Drainer", "trigger:me:Mourner:0@Drainer:declined"}
    copied = moves["trigger:me:Mourner:0@Drainer"]
    assert copied.marking["bf:opponent:Bear"] == 1 and copied.marking["lifeLost:opponent"] == 2
    (_, resolved), *_ = search.their_children(copied, Landmarks(), frozenset())
    assert not resolved.marking.get("bf:opponent:Bear") and resolved.marking["gy:me:Raze"] == 1


def test_an_ability_waits_for_the_triggers_of_its_cost() -> None:
    net = build_petri_net([ALTAR] * 5 + [DRAINER] * 10 + [MOURNER] * 5, [BEAR] * 20)
    marking = _marking(net, **{"bf:me:Mourner": 1, "bf:me:Altar": 1, "perms:me": 3})
    act = next(t.id for t in net.transitions.values() if t.kind == "activate" and t.card == "Altar"
               and "bf:me:Drainer" in {p for p, _ in t.inputs})
    waiting = net.settle(net.fire(marking, act))
    assert not waiting.get("lifeGained:me") and not net.waiting(waiting)
    enabled = {t.kind for t in net.enabled_transitions(waiting)}
    assert "pass" not in enabled
    declined = net.settle(net.fire(waiting, "trigger:me:Mourner:0@Drainer:declined"))
    assert net.resolve_held(declined)["lifeGained:me"] == 1


def test_the_power_of_the_sacrificed_creature_is_the_one_it_had() -> None:
    net = build_petri_net([HURL] * 5 + [DRAINER] * 10 + [MOURNER] * 5, [BEAR] * 20)
    marking = _marking(net, **{"bf:me:Mourner": 1, "hand:me:Raze": 0, "hand:me:Hurl": 1, "boostEot:me:Drainer": 3})
    cast = next(t.id for _, t in sorted(net.transitions.items()) if t.kind == "cast" and t.card == "Hurl"
                and "bf:me:Drainer" in {p for p, _ in t.inputs} and "^self" not in t.id)
    waiting = net.settle(net.fire(marking, cast))
    waiting = net.settle(net.fire(waiting, "trigger:me:Mourner:0@Drainer:declined"))
    waiting["boostEot:me:Drainer"] = 0  # the pump went with the creature
    done = net.resolve_held(waiting)
    assert done["lifeLost:opponent"] == 5 and not any(v and p.startswith("paid:") for p, v in done.items())


def test_a_cost_that_sets_off_nothing_makes_no_waiting_state() -> None:
    net = build_petri_net([RAZE] * 5 + [ALTAR] * 5 + [DRAINER] * 10, [BEAR] * 20)
    assert not net.resolvers and not net.cost_held and not net.cost_asks
    [cast] = _razes(net)
    assert net.settle(net.fire(_marking(net), cast))["gy:opponent:Bear"] == 1


def test_casts_that_resolve_alike_wait_on_one_place() -> None:
    net = build_petri_net([RAZE] * 5 + [DRAINER] * 10 + [MOURNER] * 5, [BEAR] * 20)
    held = {p for t in net.transitions.values() if t.kind == "cast" and t.card == "Raze" for p, _ in t.outputs
            if p.startswith("held:") and p.endswith("@opponent:Bear")}
    assert len(held) == 1  # whatever was sacrificed, and from where
    # the target stays until the spell resolves, an attacker that has dealt its damage too
    for t in net.transitions.values():
        if t.kind == "cast" and t.card == "Raze":
            assert not any(":opponent:" in p for p, _ in t.inputs)
