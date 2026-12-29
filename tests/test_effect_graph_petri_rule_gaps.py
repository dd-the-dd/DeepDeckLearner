"""Four rule shapes read from hand-built Engine IR: an enter trigger that adds one mana of any colour,
a split card with fuse (CR 702.102), "target creature loses all abilities and becomes a <colour>
P/T until end of turn" (a derived kind, CR 613), and a creature's own "gains protection from the
colour of your choice" stacked on one copy (CR 702.16)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.prune import prune

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
UNTIL_EOT = {"kind": "untilEndOfCurrentTurn"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def creature(name: str, power: int, cost: str, rules: list[Any] | None = None) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": cost, "power": str(power),
            "toughness": str(power), "rules": rules or []}


def gain(amount: int) -> dict[str, Any]:
    return {"kind": "gainLife", "amount": {"kind": "integer", "value": amount}, "player": YOU}


# -- an enter trigger that adds one mana of any colour

PRISM = {"name": "Prism Land", "typeLine": "Land", "manaCost": "", "rules": [{
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
    "effects": [{"kind": "addMana", "mana": {"kind": "chooseColor"}, "player": YOU}]}]}
EMBER = {"name": "Ember", "typeLine": "Sorcery", "manaCost": "{R}",
         "rules": [{"kind": "spellAbility", "source": SELF, "effects": [gain(3)]}]}


def test_a_land_that_adds_any_colour_as_it_enters_makes_a_red_spell_castable_that_turn() -> None:
    net = build_petri_net([PRISM, EMBER], [creature("Bear", 2, "{1}{G}")])
    assert not net.unclassified.get("enters:addMana:choice")
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Prism Land": 1, "hand:me:Ember": 1, "lib:me": 0, "lib:opponent": 0})
    # the pruner keeps the red spell: the land is the only red source
    assert "cast:me:Ember" in prune(net, [marking]).net.transitions
    marking = net.settle(net.fire(marking, "play:me:Prism Land"))
    assert marking["trig:me:Prism Land:enterMana0"] == 1
    for color in "WUBRG":
        assert net.enabled(marking, net.transitions[f"trigger:me:Prism Land:enterMana0:{color}"])
    marking = net.settle(net.fire(marking, "trigger:me:Prism Land:enterMana0:R"))
    assert marking["mana:me:R"] == 1 and marking["mana:me"] == 1
    marking = net.settle(net.fire(marking, "cast:me:Ember"))
    assert marking["lifeGained:me"] == 3


# -- fuse

THEIR_CREATURES = {"kind": "permanents", "where": CREATURE,
                   "controller": {"kind": "opponentsOf", "player": YOU}}
FUSE = {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "fuse"}}


def half(name: str, cost: str, effect: dict[str, Any]) -> dict[str, Any]:
    """A split card's half with fuse: "<effect> target creature an opponent controls"."""
    return {"name": name, "typeLine": "Instant", "manaCost": cost, "rules": [
        {"kind": "spellAbility", "source": SELF,
         "declaration": {"kind": "castingDeclaration", "decisions": [
             {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1, "candidates": THEIR_CREATURES}]},
         "effects": [{**effect, "permanent": {"id": "target", "kind": "chosenTarget"}}, gain(1)]}, FUSE]}


SPLIT_FUSE = {"name": "Bind // Break", "typeLine": "Instant // Instant", "manaCost": "{W} // {B}", "rules": [
    {"kind": "rulesMarker", "text": "Split card faces.", "splitFaces": [
        half("Bind", "{W}", {"kind": "tapPermanent"}), half("Break", "{B}", {"kind": "destroyPermanent"})]}]}


FUSED = "Bind // Break (fused)"


def test_a_split_card_with_fuse_has_one_cast_with_both_halves_costs_and_effects() -> None:
    net = build_petri_net([SPLIT_FUSE], [creature("Bear", 2, "{1}{G}"), creature("Wolf", 3, "{2}{G}")])
    fused = {tid: t for tid, t in net.transitions.items() if tid.startswith(f"cast:me:{FUSED}")}
    # each half has its own target: the cast takes the first half's (a creature tapped), then
    # the second half's is a choice of its own right after (a creature destroyed)
    assert set(fused) == {f"cast:me:{FUSED}@Bear", f"cast:me:{FUSED}@Wolf"}
    assert all(t.provenance["fused"] == "Bind // Break" for t in fused.values())  # the planner's fused cast
    choice = f"trig:me:{FUSED}:fuse1"
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bind // Break": 1, "mana:me": 2, "mana:me:W": 1, "mana:me:B": 1,
                    "bf:opponent:Bear": 1, "bf:opponent:Wolf": 1, "creatures:opponent": 2, "perms:opponent": 2})
    t = fused[f"cast:me:{FUSED}@Bear"]
    assert {("mana:me:W", 1.0), ("mana:me:B", 1.0)} <= {(p, w.value({})) for p, w in t.inputs}
    cast = net.settle(net.fire(marking, t))
    assert cast["tapped:opponent:Bear"] == 1 and cast[choice] == 1
    # nothing else (no pass) before the second half's target is chosen
    assert not any(u.kind == "pass" for u in net.enabled_transitions(cast))
    assert net.enabled(cast, net.transitions[f"trigger:me:{FUSED}:fuse1@Bear:tapped"])  # the same one may be chosen
    marking = net.settle(net.fire(cast, f"trigger:me:{FUSED}:fuse1@Wolf"))
    assert marking["tapped:opponent:Bear"] == 1 and marking.get("bf:opponent:Wolf", 0) == 0
    assert marking.get(choice, 0) == 0
    assert marking["lifeGained:me"] == 2  # both halves' life
    assert marking["gy:me:Bind // Break"] == 1 and marking.get("hand:me", 0) == 0  # one card, used once
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bind // Break": 1, "mana:me": 1, "mana:me:W": 1,
                    "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1})
    assert not any(net.enabled(marking, t) for t in fused.values())  # one half's mana is not enough


def test_a_fused_spell_s_moves_grow_with_the_sum_of_its_halves_targets_not_their_product() -> None:
    counts = []
    for n in (2, 4, 8):
        foes = [creature(f"Foe{i}", 1 + i, f"{{{1 + i}}}") for i in range(n)]
        net = build_petri_net([SPLIT_FUSE], foes)
        casts = [tid for tid in net.transitions if tid.startswith(f"cast:me:{FUSED}")]
        choices = [tid for tid in net.transitions if tid.startswith(f"trigger:me:{FUSED}:fuse1")]
        assert len(casts) == n  # the first half: one per target
        counts.append(len(casts) + len(choices))
    # linear in the targets: doubling the creatures doubles the moves, give or take the no-target one
    assert counts[2] - counts[1] == 2 * (counts[1] - counts[0])
    assert counts[2] <= 8 * 7  # (untapped, tapped, new, attacking, blocking ...: one per state of a target)


def test_the_second_half_of_a_fused_spell_has_a_way_out_when_its_target_is_gone() -> None:
    net = build_petri_net([SPLIT_FUSE], [creature("Bear", 2, "{1}{G}")])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bind // Break": 1, "mana:me": 2, "mana:me:W": 1, "mana:me:B": 1,
                    "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1})
    cast = net.settle(net.fire(marking, f"cast:me:{FUSED}@Bear"))
    none = net.transitions[f"trigger:me:{FUSED}:fuse1~none"]
    assert not net.enabled(cast, none)  # the tapped Bear is still a target: it must take it
    gone = {**cast, "tapped:opponent:Bear": 0}
    assert net.enabled(gone, none)
    assert net.settle(net.fire(gone, none)).get(f"trig:me:{FUSED}:fuse1", 0) == 0


# -- protection from a colour of my choice, stacked on one creature

COLOR = "resolutionColor"
WARD_KNIGHT = creature("Ward Knight", 2, "{1}{W}", [{
    "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{W}"}],
    "declaration": {"kind": "castingDeclaration", "decisions": []},
    "effects": [{"kind": "chooseColor", "id": COLOR, "player": YOU},
                {"kind": "grantAbility", "duration": UNTIL_EOT, "object": SELF,
                 "ability": {"kind": "keywordAbility", "source": SELF, "ability": {
                     "kind": "protection", "from": [{"kind": "chosenColor", "decisionId": COLOR}]}}}]}])
SPROUT, EMBERLING = creature("Sprout", 1, "{G}"), creature("Emberling", 1, "{R}")


def test_a_creature_gains_a_second_protection_colour_on_one_copy() -> None:
    net = build_petri_net([WARD_KNIGHT], [SPROUT, EMBERLING])
    assert net.kinds[("me", "Ward Knight+protection:R+protection:G")]["keywords"] == frozenset({"protection:RG"})
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Ward Knight": 1, "creatures:me": 1, "perms:me": 1, "mana:me": 2, "mana:me:W": 2,
                    "lib:me": 0, "lib:opponent": 0})
    first = net.settle(net.fire(marking, "act:me:Ward Knight:0+protection:G@Ward Knight"))
    assert first["bf:me:Ward Knight+protection:G"] == 1
    # the second activation reads the creature in its derived kind: another colour joins the first
    second = [t for t in net.enabled_transitions(first) if t.provenance.get("grant") == "protection:R"]
    assert [t.id for t in second] == ["act:me:Ward Knight:0+protection:R@Ward Knight+protection:G"]
    both = net.settle(net.fire(first, second[0]))
    assert both.get("bf:me:Ward Knight+protection:G", 0) == 0
    assert both["bf:me:Ward Knight+protection:R+protection:G"] == 1
    # neither a green nor a red creature blocks it; each blocks it with one colour of the two
    stacked = "Ward Knight+protection:R+protection:G"
    assert not {f"block:me:{stacked}:opponent:Sprout", f"block:me:{stacked}:opponent:Emberling"} & set(net.transitions)
    assert "block:me:Ward Knight+protection:G:opponent:Emberling" in net.transitions
    assert "block:me:Ward Knight+protection:R:opponent:Sprout" in net.transitions


# -- "target creature loses all abilities and becomes a red 0/1 until end of turn"

HEX_TARGET = {"kind": "chosenTarget", "id": "target"}
HEX = {"name": "Hex", "typeLine": "Instant", "manaCost": "{U}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": CREATURE}}]},
    "effects": [{"kind": "installLoseAllAbilities", "object": HEX_TARGET, "duration": UNTIL_EOT},
                {"kind": "setColors", "object": HEX_TARGET, "colors": ["R"], "duration": UNTIL_EOT},
                {"kind": "setBasePowerToughness", "object": HEX_TARGET, "duration": UNTIL_EOT,
                 "power": {"kind": "integer", "value": 0}, "toughness": {"kind": "integer", "value": 1}}]}]}
RED_WARD = creature("Red Ward", 5, "{5}", [{"kind": "keywordAbility", "source": SELF,
                                          "ability": {"kind": "protection", "from": ["red"]}}])
REACHER = creature("Reacher", 1, "{G}", [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "reach"}}])


def test_a_creature_that_becomes_red_can_no_longer_block_a_creature_with_protection_from_red() -> None:
    net = build_petri_net([RED_WARD, HEX], [REACHER, EMBERLING])
    assert not net.unclassified.get("edge:targets:creatures")
    blank = "Reacher+blank:R:0/1"
    info = net.kinds[("opponent", blank)]
    assert (info["power"], info["toughness"], info["keywords"], info["colors"]) == (0.0, 1.0, frozenset(), frozenset("R"))
    assert info["base"] == "Reacher"  # its own kind again at end of turn
    assert "block:me:Red Ward:opponent:Reacher" in net.transitions
    assert "block:me:Red Ward:opponent:Emberling" not in net.transitions
    assert f"block:me:Red Ward:opponent:{blank}" not in net.transitions
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Red Ward": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Hex": 1,
                    "mana:me": 1, "mana:me:U": 1, "bf:opponent:Reacher": 1, "bf:opponent:Emberling": 1,
                    "creatures:opponent": 2, "perms:opponent": 2, "startLife:opponent": 5, "lib:me": 0, "lib:opponent": 0})
    hexed = net.settle(net.fire(marking, "cast:me:Hex@Reacher"))
    assert hexed.get("bf:opponent:Reacher", 0) == 0 and hexed[f"bf:opponent:{blank}"] == 1
    # its only non-red blocker can't block any more: the attack is lethal
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
    del marking["hand:me:Hex"]
    marking["hand:me"] = 0
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "unproven"  # (no win this turn)


# -- the size of the blank kinds

RAIDER = creature("Raider", 2, "{1}{U}", [{  # "whenever it attacks, target creature defending player
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "declaredAttacker", "object": SELF},  # controls ..."
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": CREATURE, "controller": {"kind": "triggeringPlayer"}}}]},
    "effects": [{"kind": "installLoseAllAbilities", "object": HEX_TARGET, "duration": UNTIL_EOT},
                {"kind": "setBasePowerToughness", "object": HEX_TARGET, "duration": UNTIL_EOT,
                 "power": {"kind": "integer", "value": 0}, "toughness": {"kind": "integer", "value": 1}}]}])
VENOM = {"name": "Venom Gift", "typeLine": "Instant", "manaCost": "{B}", "rules": [{  # deathtouch on my creature
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": CREATURE, "controller": YOU}}]},
    "effects": [{"kind": "grantKeyword", "keyword": "deathtouch", "object": HEX_TARGET, "duration": UNTIL_EOT}]}]}


def test_an_attack_trigger_that_blanks_a_creature_makes_one_blank_kind_per_defending_creature() -> None:
    for n in (2, 6):
        foes = [creature(f"Foe{i}", 1 + i, f"{{{1 + i}}}") for i in range(n)]
        net = build_petri_net([RAIDER, VENOM], [*foes, VENOM])
        blanks = {(q, k) for (q, k), info in net.kinds.items() if info.get("blank")}
        # one per defending creature: none of my own (not the defending player's), none blanked
        # again, none from the kind it gained deathtouch in (it loses that too), none gaining
        # deathtouch once blank (a blank kind derives no other)
        assert blanks == {("opponent", f"Foe{i}+blank::0/1") for i in range(n)}
        assert ("opponent", "Foe0+deathtouch") in net.kinds
        assert not [k for _, k in net.kinds if "+blank" in k and not k.endswith("+blank::0/1")]
        assert len(net.kinds) <= 3 * (n + 1) + 4  # each creature: its kind, +deathtouch, +blank; the unlisted
        info = net.kinds[("opponent", "Foe1+blank::0/1")]
        assert info["base"] == "Foe1" and "Foe1+deathtouch" in info["parents"]
        # blanked by my attack: it may block this turn, never attack
        assert "attack:opponent:Foe1+blank::0/1" not in net.transitions
        assert not [t for t in net.transitions if t.startswith("hit:opponent:Foe1+blank")]
        assert "block:me:Raider:opponent:Foe1+blank::0/1" in net.transitions
        assert "die:opponent:Foe1+blank::0/1:blocking" in net.transitions
        # no target variant on an attacking defender, and the deathtouch kind becomes the same blank
        trigger = [t for t in net.transitions.values() if t.kind == "trigger" and t.card == "Raider"]
        assert trigger and not [t for t in trigger if "@atk" in t.id]
        assert any(("bf:opponent:Foe1+deathtouch", 1.0) in [(p, w.value({})) for p, w in t.inputs] and
                   ("bf:opponent:Foe1+blank::0/1", 1.0) in [(p, w.value({})) for p, w in t.outputs] for t in trigger)


GIFT_WARD = {"name": "Ward Gift", "typeLine": "Instant", "manaCost": "{W}", "rules": [{  # "target creature you
    "kind": "spellAbility", "source": SELF,  # control gains protection from the colour of your choice"
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": CREATURE, "controller": YOU}}]},
    "effects": [{"kind": "chooseColor", "id": COLOR, "player": YOU},
                {"kind": "grantAbility", "duration": UNTIL_EOT, "object": HEX_TARGET,
                 "ability": {"kind": "keywordAbility", "source": SELF, "ability": {
                     "kind": "protection", "from": [{"kind": "chosenColor", "decisionId": COLOR}]}}}]}]}


def test_chosen_protections_granted_to_another_creature_stack_to_a_bounded_number_of_colours() -> None:
    net = build_petri_net([GIFT_WARD, WARD_KNIGHT, SPROUT], [EMBERLING])
    for (_, kind), info in net.kinds.items():
        colors = {c for k in info["keywords"] if k.startswith("protection:") for c in k[len("protection:"):]}
        assert len(colors) <= 2, kind  # `STACKED_PROTECTIONS`
    sprouts = [k for q, k in net.kinds if q == "me" and k.startswith("Sprout")]
    assert len(sprouts) <= 1 + 5 + 10  # the kind, one colour, two colours


def smite(name: str) -> dict[str, Any]:
    """A sorcery: "destroy target creature"."""
    return {"name": name, "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [{"kind": "destroyPermanent", "permanent": HEX_TARGET}]}]}


TAPPER = creature("Tapper", 2, "{1}{W}", [{
    "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "tapSelf"}, {"kind": "payMana", "manaCost": "{W}"}],
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1, "candidates": {"kind": "permanents", "where": CREATURE}}]},
    "effects": [{"kind": "tapPermanent", "permanent": HEX_TARGET}]}])


def test_a_creature_blanked_by_an_attack_trigger_is_blank_only_in_the_attacker_s_turn() -> None:
    net = build_petri_net([RAIDER, smite("My Smite")], [TAPPER, smite("Their Smite")])
    blank = "Tapper+blank::0/1"
    assert net.kinds[("opponent", blank)]["turnOf"] == "me"
    # my sorcery after combat may destroy it; the opponent's (another turn) never sees it
    assert any(t.startswith("cast:me:My Smite@") and blank in t for t in net.transitions)
    assert not [t for t in net.transitions if t.startswith("cast:opponent:Their Smite@") and blank in t]
    # it lost its abilities: no activation from it
    assert not [t for t, m in net.transitions.items() if m.kind == "activate" and m.provenance.get("sourceKind") == blank]
    assert any(m.kind == "activate" and m.card == "Tapper" for m in net.transitions.values())
