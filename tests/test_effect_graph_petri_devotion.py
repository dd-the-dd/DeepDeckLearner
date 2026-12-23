"""Devotion (CR 700.5) from hand-built Engine IR: "add X mana of any one colour, where X is
your devotion to that colour", and "each opponent loses X life, where X is your devotion to
black; you gain life equal to the life lost", counting the creature as it enters."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
LOTUS: dict[str, Any] = {
    "name": "Lotus", "typeLine": "Legendary Artifact", "manaCost": "{4}", "rules": [
        {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}], "effects": [
            {"kind": "addMana", "player": YOU,
             "mana": {"kind": "chooseColor", "amount": {"kind": "devotionToChosenColor", "player": YOU}}}]}]}
MERCHANT: dict[str, Any] = {
    "name": "Merchant", "typeLine": "Creature — Zombie", "manaCost": "{3}{B}{B}", "power": "2", "toughness": "4",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [
                   {"kind": "bind", "id": "whereX", "value": {"kind": "devotion", "colors": ["Black"], "player": YOU}},
                   {"kind": "loseLife", "bind": "lost", "amount": {"kind": "boundValue", "id": "whereX"},
                    "player": {"kind": "opponentsOf", "player": YOU}},
                   {"kind": "gainLife", "amount": {"kind": "boundValue", "id": "lost"}, "player": YOU}]}]}
SHADE: dict[str, Any] = {"name": "Shade", "typeLine": "Creature — Shade", "manaCost": "{B/G}{B}", "power": "1",
                         "toughness": "1", "rules": []}


def _net() -> Any:
    return build_petri_net([LOTUS] * 4 + [MERCHANT] * 8 + [SHADE] * 8, [SHADE] * 20)


def test_the_lotus_adds_the_devotion_to_the_colour_chosen() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Lotus": 1, "bf:me:Shade": 2, "tapped:me:Merchant": 1})  # 2 + 2 + 2
    added = net.fire(marking, "mana:me:Lotus:0:B")
    assert added["mana:me:B"] == 6 and added["mana:me"] == 6
    assert net.fire(marking, "mana:me:Lotus:0:G")["mana:me:G"] == 2  # the hybrid symbols only


def test_the_merchant_drains_its_devotion_with_itself_counted() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Shade": 1, "hand:me": 1, "hand:me:Merchant": 1, "mana:me": 5, "mana:me:B": 5})
    entered = net.fire(marking, "cast:me:Merchant")
    assert entered["lifeLost:opponent"] == 4 and entered["lifeGained:me"] == 4  # Shade 2, Merchant 2


def _aura(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Enchantment — Aura", "manaCost": "{B}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {
            "kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
             "power": {"kind": "integer", "value": power}, "toughness": {"kind": "integer", "value": toughness}}]}]}


def _casts_on(net: Any, name: str, side: str) -> list[Any]:
    return [t for t in net.transitions.values() if t.id.startswith(f"cast:me:{name}@")
            and any(p.startswith(f"enchants:me:{name}:{side}:") for p, _ in t.outputs)]


def test_an_aura_the_net_counts_may_go_on_either_side() -> None:
    from deepdeck_examples.effect_graph.mover import Mover

    # a malus is meant for the opponent's creature; devotion counts the Aura wherever it is
    for aura, others, reason in ((_aura("Wane", -1, -1), [MERCHANT] * 8, "count"), (_aura("Spite", 2, -1), [], "bonus"),
                                 (_aura("Wane", -1, -1), [], None)):
        net = build_petri_net([aura] * 4 + others + [SHADE] * 8, [SHADE] * 20)
        mine = [t for t in _casts_on(net, aura["name"], "me") if t.provenance["enchants"] == "Shade"]
        assert mine and {t.provenance.get("last") for t in mine} == {reason}
        assert {bool(t.provenance.get("unlikely")) for t in mine} == {reason is None}
        offered = {t.id for t in Mover(net, "me", relevant=None, own_turn_moves=True, likely_only=True).choices}
        assert {t.id in offered for t in mine} == {reason is not None}
        assert not any("last" in t.provenance for t in _casts_on(net, aura["name"], "opponent"))


def test_the_payment_searched_first_keeps_the_source_that_will_make_the_most() -> None:
    from deepdeck_examples.effect_graph.mover import Mover

    swamp = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
    net = build_petri_net([LOTUS] * 4 + [MERCHANT] * 8 + [SHADE] * 8 + [swamp] * 20, [SHADE] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Shade": 1, "creatures:me": 1, "bf:me:Lotus": 1, "bf:me:Swamp": 6, "lands:me": 6,
                    "perms:me": 8, "hand:me": 2, "hand:me:Merchant": 2})
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    [after] = [child for steps, child in mover.moves(net.settle(marking), greedy_only=True)
               if steps[-1].transition == "cast:me:Merchant"]
    # five lands pay: the Lotus makes 4 with the Merchant there, and the second one can be cast
    assert after["bf:me:Lotus"] == 1 and after["bf:me:Swamp"] == 1
    assert any(steps[-1].transition == "cast:me:Merchant" for steps, _ in mover.moves(after))


def test_the_payment_searched_first_counts_the_sources_left_once_the_move_is_made() -> None:
    from deepdeck_examples.effect_graph.mover import Mover, Step
    from deepdeck_examples.effect_graph.petri_net import PetriNet, Transition, const

    net = PetriNet(("me", "you"))
    for land, colour, n in (("Grove", "G", 1), ("Mire", "B", 1), ("Pearl", "G", 2)):
        net.add(Transition(f"mana:me:{land}", "mana", "me", inputs=[(f"bf:me:{land}", const(1))],
                           outputs=[(f"mana:me:{colour}", const(n)), ("mana:me", const(n))]))
    net.add(Transition("cast:me:Vine", "cast", "me", card="Vine", outputs=[("bf:me:Vine", const(1))],
                       inputs=[("hand:me:Vine", const(1)), ("mana:me:G", const(1)), ("mana:me", const(1))]))
    # one gives up a Grove as it is cast, the other brings a Pearl and turns the Mires left into Pearls
    net.add(Transition("cast:me:Rite", "cast", "me", card="Rite", outputs=[("gy:me:Rite", const(1))],
                       inputs=[("hand:me:Rite", const(1)), ("bf:me:Grove", const(1)), ("mana:me", const(1))]))
    net.add(Transition("cast:me:Trade", "cast", "me", card="Trade", outputs=[("bf:me:Pearl", const(1))],
                       inputs=[("hand:me:Trade", const(1)), ("mana:me", const(1))], transfers=[("bf:me:Mire", "bf:me:Pearl")]))
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    grove, mire = [Step("mana:me:Grove")], [Step("mana:me:Mire")]
    marking = {"hand:me:Vine": 1.0, "hand:me:Rite": 1.0, "hand:me:Trade": 1.0, "bf:me:Grove": 2.0, "bf:me:Mire": 1.0}
    # tapping a Grove for the Rite leaves none; the Mire leaves one
    assert mover.scarce_first(marking, [grove, mire], net.transitions["cast:me:Rite"]) == mire
    # two Pearls (4 green) when the Grove is tapped; a Grove and a Pearl (3) when the Mire is
    assert mover.scarce_first({**marking, "bf:me:Grove": 1.0}, [mire, grove], net.transitions["cast:me:Trade"]) == grove
