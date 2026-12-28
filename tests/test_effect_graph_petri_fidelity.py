"""How faithfully the Petri net follows the Engine on primitives read from hand-built IR:
control changes, Auras, conditional enter triggers, sacrifice and discard costs, untaps, pumps,
counters on a target and snow mana."""

from __future__ import annotations

from typing import Any

from test_effect_graph_petri_leaves import BEAR, CONTROLLER, CREATURE, TARGET, creature, spell

from deepdeck_examples.effect_graph.adversarial import Mover
from deepdeck_examples.effect_graph.cast_profile import parse_cost
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking, power_of

SELF = {"kind": "self"}
UNTIL_EOT = {"kind": "untilEndOfCurrentTurn"}
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}


def number(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def activated(costs: list[dict[str, Any]], effects: list[dict[str, Any]], *decisions: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "activatedAbility", "source": SELF, "costs": costs, "effects": effects,
            "declaration": {"kind": "castingDeclaration", "decisions": list(decisions)}}


def choose(decision_id: str, candidates: dict[str, Any], kind: str = "chooseObjects") -> dict[str, Any]:
    return {"kind": kind, "id": decision_id, "candidates": candidates, "minimum": 1, "maximum": 1}


def main_phase(net: Any, **tokens: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"window:instant:me": 1, "window:sorcery:me": 1, **tokens})
    return marking


def test_damage_and_life_where_x_counts_a_land_type_read_that_count_as_it_resolves() -> None:
    x = {"kind": "boundValue", "id": "whereX"}
    drain = {"name": "Drain", "typeLine": "Instant", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            choose("target", {"kind": "permanents", "where": CREATURE}, kind="chooseTargets")]},
        "effects": [{"kind": "bind", "id": "whereX", "value": {"kind": "countPermanents", "player": CONTROLLER,
                                                                "where": {"kind": "subtypeContains", "value": "Swamp"}}},
                    {"kind": "dealDamage", "amount": x, "recipient": TARGET, "source": SELF},
                    {"kind": "gainLife", "amount": x, "player": CONTROLLER}]}]}
    swamp = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
    island = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
    net = build_petri_net([drain, swamp, swamp, swamp, island], [creature("Ox", 3, 3)])
    marking = main_phase(net, **{"hand:me:Drain": 1, "hand:me": 1, "mana:me": 1, "mana:me:B": 1,
                                 "tapped:me:Swamp": 1, "bf:me:Swamp": 1, "bf:me:Island": 1, "lands:me": 3,
                                 "bf:opponent:Ox": 1, "creatures:opponent": 1, "perms:opponent": 1})
    lethal, marked = net.transitions["cast:me:Drain@Ox"], net.transitions["cast:me:Drain@Ox:marked"]
    assert not net.enabled(marking, lethal)  # two Swamps: 2 of the Ox's 3
    after = net.fire(marking, marked.id)
    assert after["dmg:opponent:Ox"] == 2 and after["lifeGained:me"] == 2  # the Island is not counted
    three = {**marking, "bf:me:Swamp": 2, "lands:me": 4}
    assert not net.enabled(three, marked) and net.fire(three, lethal.id)["gy:opponent:Ox"] == 1


def test_a_stolen_creature_keeps_its_live_bonus_and_malus() -> None:
    steal = spell("Borrow", {"kind": "gainControlPermanent", "permanent": TARGET, "duration": UNTIL_EOT})
    net = build_petri_net([steal, MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1,
                                 "boost:opponent:Bear": -1, "tough:opponent:Bear": -1,
                                 "hand:me:Borrow": 1, "hand:me": 1, "mana:me:R": 1, "mana:me": 1})
    after = net.fire(marking, "cast:me:Borrow@Bear")
    assert after["bf:me:stolen:Bear"] == 1
    assert after["boost:me:stolen:Bear"] == -1 and after["tough:me:stolen:Bear"] == -1


def test_an_aura_adds_its_toughness_and_a_creature_grows_per_attachment() -> None:
    aura = {"name": "Plating", "typeLine": "Enchantment — Aura", "manaCost": "{R}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
             "power": number(1), "toughness": number(2)}]}]}
    per_aura = {"kind": "multiply", "left": number(2),
                "right": {"kind": "countPermanents", "where": {"kind": "attachedTo", "object": SELF}}}
    hulk = creature("Hulk", 1, 1, {"kind": "staticAbility", "source": SELF, "modifiers": [
        {"kind": "modifyPowerToughness", "objects": SELF, "power": per_aura, "toughness": per_aura}]})
    net = build_petri_net([aura, hulk, BEAR, MOUNTAIN], [BEAR])
    on_bear = [t for t in net.transitions.values() if t.id.startswith("cast:me:Plating@Bear")]
    assert {(p, w.const) for t in on_bear for p, w in t.outputs if p.startswith(("boost:", "tough:"))} >= \
        {("boost:me:Bear", 1.0), ("tough:me:Bear", 2.0)}
    on_hulk = net.transitions["cast:me:Plating@Hulk"]
    assert ("boost:me:Hulk", 3.0) in {(p, w.const) for p, w in on_hulk.outputs}
    # its enchant filter names no controller: the opponent's creature may wear it too
    off_side = [t for t in net.transitions.values() if t.id.startswith("cast:me:Plating")
                and any(p == "boost:opponent:Bear" for p, _ in t.outputs)]
    assert off_side and all(t.provenance.get("unlikely") for t in off_side)
    # a search for a line leaves those out; following the Engine keeps them
    assert not {t.id for t in off_side} & {t.id for t in Mover(net, "me", relevant=None, own_turn_moves=True,
                                                                likely_only=True).choices}
    assert {t.id for t in off_side} <= {t.id for t in Mover(net, "me", relevant=None, own_turn_moves=True).choices}


def test_an_enter_trigger_that_needs_an_attack_this_turn_is_guarded() -> None:
    raid = {"kind": "compare", "operator": ">=", "right": number(1),
            "left": {"kind": "countEventsThisTurn", "event": "attackerDeclared", "player": CONTROLLER, "where": None}}
    pyro = creature("Pyro", 2, 1, {"kind": "triggeredAbility", "source": SELF, "condition": raid,
                                   "event": {"kind": "enterBattlefield", "object": SELF},
                                   "effects": [{"kind": "loseLife", "amount": number(2),
                                                "player": {"kind": "opponentsOf", "player": CONTROLLER}}]})
    net = build_petri_net([pyro, MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"hand:me:Pyro": 1, "hand:me": 1, "mana:me:R": 1, "mana:me": 1})
    assert not net.enabled(marking, net.transitions["cast:me:Pyro+if"])
    quiet = net.fire(marking, "cast:me:Pyro")
    assert quiet.get("lifeLost:opponent", 0) == marking.get("lifeLost:opponent", 0)
    marking["attacked:me"] = 1
    assert not net.enabled(marking, net.transitions["cast:me:Pyro"])
    loud = net.fire(marking, "cast:me:Pyro+if")
    assert loud["lifeLost:opponent"] - marking.get("lifeLost:opponent", 0) == 2


def test_vigilance_granted_to_each_creature_keeps_the_attackers_untapped() -> None:
    mine = {"kind": "eachPermanent", "player": CONTROLLER, "where": CREATURE}
    rally = {"name": "Rally", "typeLine": "Enchantment", "manaCost": "{W}", "rules": [{
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
        "effects": [{"kind": "modifyPowerToughness", "object": mine, "power": number(2), "toughness": number(1),
                     "duration": UNTIL_EOT},
                    {"kind": "grantKeyword", "keyword": "vigilance", "object": mine, "duration": UNTIL_EOT}]}]}
    wolf = creature("Wolf", 3, 3)
    net = build_petri_net([rally, BEAR, wolf, MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"hand:me": 1, "hand:me:Rally": 1, "mana:me": 1, "mana:me:W": 1,
                                 "bf:me:Bear": 2, "tapped:me:Bear": 1, "creatures:me": 3, "perms:me": 3})
    after = net.fire(marking, "cast:me:Rally")
    assert after.get("bf:me:Bear", 0) == 0 and after["bf:me:Bear+vigilance"] == 2  # each one, tapped or not
    assert after["tapped:me:Bear+vigilance"] == 1
    assert after["boostEot:me:Bear+vigilance"] == 2 and after["toughEot:me:Bear+vigilance"] == 1  # its pump
    assert after.get("bf:me:Wolf+vigilance", 0) == 0  # no Wolf on the battlefield
    assert "vigilance" in net.kinds[("me", "Bear+vigilance")]["keywords"]


def test_a_sacrifice_another_cost_takes_a_creature_even_one_that_just_arrived() -> None:
    sacrifice = {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "fodder"}}
    altar = creature("Altar", 2, 2, activated(
        [sacrifice], [{"kind": "grantKeyword", "keyword": "indestructible", "object": SELF, "duration": UNTIL_EOT}],
        choose("fodder", {"kind": "permanents", "where": CREATURE, "controller": CONTROLLER, "excludeSource": True})))
    net = build_petri_net([altar, BEAR], [BEAR])
    names = [t for t in net.transitions if t.startswith("act:me:Altar:0")]
    assert "act:me:Altar:0~Bear@new" in names and not any("~Altar" in t for t in names)
    marking = main_phase(net, **{"bf:me:Altar": 1, "new:me:Bear": 1, "creatures:me": 2, "perms:me": 2})
    after = net.fire(marking, "act:me:Altar:0~Bear@new")
    assert after["creatures:me"] == 1 and after["perms:me"] == 1 and after["gy:me"] == 1
    assert after.get("new:me:Bear", 0) == 0


def test_a_discard_cost_discards_one_named_card() -> None:
    discard = {"kind": "discardCard", "card": {"kind": "chosenObject", "id": "pitch"}}
    key = {"name": "Key", "typeLine": "Artifact", "manaCost": "{1}", "rules": [activated(
        [{"kind": "tap", "object": SELF}, discard],
        [{"kind": "grantKeyword", "keyword": "cantBeBlocked", "object": TARGET, "duration": UNTIL_EOT}],
        choose("pitch", {"kind": "cards", "zone": {"kind": "hand", "player": CONTROLLER}}),
        choose("target", {"kind": "permanents", "where": CREATURE}, kind="chooseTargets"))]}
    net = build_petri_net([key, BEAR, MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"bf:me:Key": 1, "hand:me:Mountain": 1, "hand:me": 1, "perms:me": 1})
    after = net.fire(marking, "act:me:Key:0-Mountain")
    assert after.get("hand:me", 0) == 0 and after.get("hand:me:Mountain", 0) == 0
    assert after["gy:me"] == 1 and after["gy:me:Mountain"] == 1


def test_a_mill_cost_mills_the_top_card_and_needs_a_library() -> None:
    brew = {"name": "Brew", "typeLine": "Enchantment", "manaCost": "{B}", "rules": [activated(
        [{"kind": "payMana", "manaCost": "{B}"}, {"kind": "millCards", "count": number(1)},
         {"kind": "sacrificePermanent", "permanent": SELF}],
        [{"kind": "destroyPermanent", "permanent": TARGET}],
        choose("target", {"kind": "permanents", "where": CREATURE}, kind="chooseTargets"))]}
    net = build_petri_net([brew, MOUNTAIN], [BEAR])
    ready = {"bf:me:Brew": 1, "perms:me": 1, "mana:me": 1, "mana:me:B": 1,
             "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1}
    marking = main_phase(net, **ready, **{"lib:me": 3, "lib:me:Mountain": 3})
    after = net.fire(marking, "act:me:Brew:0@Bear")
    assert after["lib:me"] == 2 and after["libOut:me"] == marking.get("libOut:me", 0) + 1
    assert after["gy:me"] == marking.get("gy:me", 0) + 2  # the milled card and the sacrificed source
    # a library of Mountains only: the milled card is a Mountain
    assert after["lib:me:Mountain"] == 2 and after["gy:me:Mountain"] == 1
    mixed = net.fire(main_phase(net, **ready, **{"lib:me": 3, "lib:me:Mountain": 2, "lib:me:Brew": 1}),
                     "act:me:Brew:0@Bear")
    assert mixed["lib:me:Mountain"] == 2 and mixed.get("gy:me:Mountain", 0) == 0  # which card: not known
    empty = main_phase(net, **ready, **{"lib:me": 0})
    assert not net.enabled(empty, net.transitions["act:me:Brew:0@Bear"])  # no card to mill


def test_an_untap_ability_readies_a_land_and_a_self_pump_stays_on_its_creature() -> None:
    sculptor = creature("Sculptor", 2, 2, activated(
        [{"kind": "tap", "object": SELF}],
        [{"kind": "untapPermanent", "permanent": {"kind": "chosenTarget", "id": "land"}}],
        choose("land", {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Land"}},
               kind="chooseTargets")))
    mare = creature("Mare", 0, 5, activated(
        [{"kind": "payMana", "manaCost": "{1}{S}"}],
        [{"kind": "modifyPowerToughness", "object": SELF, "power": number(2), "toughness": number(-2),
          "duration": UNTIL_EOT}]))
    net = build_petri_net([sculptor, mare, MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"bf:me:Sculptor": 1, "tapped:me:Mountain": 1})
    after = net.fire(marking, "act:me:Sculptor:0^Mountain")
    assert after["bf:me:Mountain"] == 1 and after.get("tapped:me:Mountain", 0) == 0
    pump = net.transitions["act:me:Mare:0"]
    outputs = {p: w.const for p, w in pump.outputs}
    assert outputs == {"boostEot:me:Mare": 2.0, "toughEot:me:Mare": -2.0}  # no token, no side-wide pump
    assert pump.generic is not None and pump.generic[1].const == 2.0  # {S} is one more mana
    assert parse_cost("{1}{S}")["total"] == 2


def test_an_untap_ability_reaches_what_it_names_and_nothing_else() -> None:
    tap: dict[str, Any] = {"kind": "tap", "object": SELF}
    artifact: dict[str, Any] = {"kind": "cardTypeContains", "value": "Artifact"}
    rock = {"name": "Rock", "typeLine": "Artifact", "manaCost": "{2}", "rules": [
        {"kind": "manaAbility", "source": SELF, "costs": [tap],
         "effects": [{"kind": "addMana", "mana": "{C}{C}{C}", "player": CONTROLLER}]},
        activated([{"kind": "payMana", "manaCost": "{4}"}], [{"kind": "untapPermanent", "permanent": SELF}])]}
    key = {"name": "Key", "typeLine": "Artifact", "manaCost": "{1}", "rules": [activated(
        [{"kind": "payMana", "manaCost": "{1}"}, tap],
        [{"kind": "untapPermanent", "permanent": {"kind": "chosenTarget", "id": "other"}}],
        choose("other", {"kind": "permanents", "where": artifact, "excludeSource": True}, kind="chooseTargets"))]}
    net = build_petri_net([rock, key, BEAR, MOUNTAIN], [BEAR])
    untaps = {t.id: t.provenance["untaps"] for t in net.transitions.values()
              if "untaps" in t.provenance and "@gen" not in t.id}
    # the rock untaps itself, never a land; the key another artifact, never a creature or a land
    assert untaps == {"act:me:Rock:1": "Rock", "act:me:Key:0^Rock": "Rock", "act:me:Key:0^Key": "Key"}
    ready = main_phase(net, **{"bf:me:Key": 1, "tapped:me:Rock": 1, "mana:me:R": 1, "mana:me": 1})
    after = net.fire(ready, "act:me:Key:0^Rock")
    assert after["bf:me:Rock"] == 1 and after["tapped:me:Key"] == 1 and not after.get("tapped:me:Rock")
    assert not net.enabled(ready, net.transitions["act:me:Key:0^Key"])  # it does not untap itself


def test_counters_and_an_untap_on_one_target_take_the_same_permanent() -> None:
    target: dict[str, Any] = {"kind": "chosenTarget", "id": "one"}
    artifact: dict[str, Any] = {"kind": "cardTypeContains", "value": "Artifact"}
    captain = {"name": "Captain", "typeLine": "Artifact", "manaCost": "{3}", "rules": [activated(
        [{"kind": "payMana", "manaCost": "{0}"}],
        [{"kind": "untapPermanent", "permanent": target},
         {"kind": "conditional", "else": [], "condition": {"kind": "objectMatchesFilter", "object": target, "where": {
             "kind": "and", "operands": [artifact, CREATURE]}},
          "then": [{"kind": "putCounters", "counter": "+1/+1", "count": number(1), "permanent": target}]}],
        choose("one", {"kind": "permanents", "where": {"kind": "or", "operands": [artifact, CREATURE]}},
               kind="chooseTargets"))]}
    golem = {**creature("Golem", 2, 2), "typeLine": "Artifact Creature — Golem"}
    net = build_petri_net([captain, golem, BEAR, MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"bf:me:Captain": 1, "tapped:me:Golem": 1, "tapped:me:Bear": 1})
    grown = net.fire(marking, "act:me:Captain:0#me:Golem@tapped")
    assert grown["bf:me:Golem"] == 1 and grown["boost:me:Golem"] == 1 and grown["tapped:me:Bear"] == 1
    plain = net.fire(marking, "act:me:Captain:0#unmet^Bear")
    assert plain["bf:me:Bear"] == 1 and not plain.get("boost:me:Bear") and plain["tapped:me:Golem"] == 1
    assert "act:me:Captain:0#unmet^Golem" not in net.transitions  # it would take the counter
    assert not any("#me:Golem" in t and "^" in t for t in net.transitions)


def test_counters_on_a_target_change_that_creatures_power_and_toughness() -> None:
    god = creature("Scorpion", 6, 5, activated(
        [{"kind": "payMana", "manaCost": "{1}"}],
        [{"kind": "putCounters", "counter": "-1/-1", "count": number(1),
          "permanent": {"kind": "chosenTarget", "id": "victim"}}],
        choose("victim", {"kind": "permanents", "where": CREATURE, "excludeSource": True}, kind="chooseTargets")))
    net = build_petri_net([god, MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"bf:me:Scorpion": 1, "bf:opponent:Bear": 1, "mana:me:R": 1, "mana:me": 1})
    after = net.fire(marking, "act:me:Scorpion:0#opponent:Bear")
    assert after["boost:opponent:Bear"] == -1 and after["tough:opponent:Bear"] == -1
    assert not any(t.endswith("#me:Scorpion") for t in net.transitions)


def test_an_ability_with_x_in_its_cost_has_one_activation_per_x_paid_in_its_colour() -> None:
    x = {"kind": "decisionResult", "decisionId": "xValue"}
    rule = {**activated([{"kind": "payMana", "manaCost": "{X}"}],
                        [{"kind": "dealDamage", "amount": x, "recipient": {"kind": "eachPlayer"}, "source": SELF}],
                        {"kind": "chooseNumber", "id": "xValue", "minimum": 0}),
            "xManaRestriction": {"amount": x, "mana": "B"}}
    net = build_petri_net([creature("Vermin", 1, 1, rule), MOUNTAIN], [BEAR])
    assert {"act:me:Vermin:0:n1", "act:me:Vermin:0:n3"} <= set(net.transitions)
    # X = 0 takes and makes nothing: a free move back to the same position (a cycle), left out
    assert "act:me:Vermin:0:n0" not in net.transitions
    marking = main_phase(net, **{"bf:me:Vermin": 1, "creatures:me": 1, "perms:me": 1})
    assert not net.enabled({**marking, "mana:me": 2, "mana:me:R": 2}, net.transitions["act:me:Vermin:0:n2"])
    after = net.fire({**marking, "mana:me": 2, "mana:me:B": 2}, "act:me:Vermin:0:n2")  # black only
    assert after["lifeLost:opponent"] == 2 and after["lifeLost:me"] == 2 and after.get("mana:me", 0) == 0
    # the X paid is the move's `x`: the Engine's option with that `xValue` (the follower's choice)
    assert net.transitions["act:me:Vermin:0:n2"].provenance["x"] == 2


def test_a_trigger_that_gives_its_creature_two_keywords_moves_it_once_from_where_it_is() -> None:
    died = {"kind": "permanentDied", "player": {"kind": "opponentsOf", "player": CONTROLLER}, "where": CREATURE}
    hound = creature("Hound", 2, 1, {"kind": "triggeredAbility", "source": SELF, "event": died, "effects": [
        {"kind": "modifyPowerToughness", "object": SELF, "power": number(2), "toughness": number(0),
         "duration": UNTIL_EOT},
        {"kind": "grantKeyword", "keyword": "firstStrike", "object": SELF, "duration": UNTIL_EOT},
        {"kind": "grantKeyword", "keyword": "haste", "object": SELF, "duration": UNTIL_EOT}]})
    net = build_petri_net([hound, MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"trig:me:Hound:0": 1, "creatures:me": 1, "perms:me": 1})
    # just arrived: first strike, then haste readies the same creature
    after = net.fire({**marking, "new:me:Hound": 1}, "trigger:me:Hound:0+firstStrike@Hound@new+haste")
    assert after["bf:me:Hound+firstStrike"] == 1 and after.get("new:me:Hound", 0) == 0
    assert after["boostEot:me:Hound+firstStrike"] == 2
    # tapped: it gets first strike and stays tapped; haste changes nothing
    after = net.fire({**marking, "tapped:me:Hound": 1}, "trigger:me:Hound:0+firstStrike@Hound@tapped+haste")
    assert after["tapped:me:Hound+firstStrike"] == 1 and after.get("bf:me:Hound+firstStrike", 0) == 0


def test_an_optional_trigger_may_be_declined_and_a_granted_keyword_takes_the_pump_along() -> None:
    discard_for_power = {"kind": "optionalPayCostPerformEffects", "player": CONTROLLER, "declineEffects": [],
                         "cost": {"kind": "discardCard", "where": None},
                         "effects": [{"kind": "modifyPowerToughness", "object": SELF, "power": number(3),
                                      "toughness": number(0), "duration": UNTIL_EOT}]}
    raider = creature("Raider", 1, 2, {"kind": "triggeredAbility", "source": SELF, "effects": [discard_for_power],
                                       "event": {"kind": "stepBegan", "player": CONTROLLER, "step": "beginCombat"}})
    berserker = creature("Berserker", 3, 2, activated(
        [{"kind": "payMana", "manaCost": "{1}"}],
        [{"kind": "modifyPowerToughness", "object": SELF, "power": number(1), "toughness": number(0),
          "duration": UNTIL_EOT},
         {"kind": "grantKeyword", "keyword": "menace", "object": SELF, "duration": UNTIL_EOT}]))
    net = build_petri_net([raider, berserker, MOUNTAIN], [BEAR])
    declined = net.transitions["trigger:me:Raider:0:declined"]
    assert [p for p, _ in declined.inputs] == ["trig:me:Raider:0"] and not declined.outputs
    grant = next(t for t in net.transitions.values() if t.id.startswith("act:me:Berserker:0+menace"))
    outputs = {p: w for p, w in grant.outputs}
    assert outputs["boostEot:me:Berserker+menace"].const == 1.0 and "boostEot:me:Berserker" not in outputs
    # its lasting bonus stays on the base kind and the derived kind reads it
    info = net.kinds[("me", "Berserker+menace")]
    assert power_of("me", "Berserker+menace", info).value({"boost:me:Berserker": 2}) == 5.0
    assert not any(p.startswith(("boost:", "tough:")) for p, _ in grant.outputs)


def test_an_equipment_that_sacrifices_what_it_leaves_takes_that_creature_as_it_moves() -> None:
    attached = {"kind": "attachedPermanent", "attachment": SELF}
    graft = {"name": "Graft", "typeLine": "Artifact — Equipment", "manaCost": "{2}", "rules": [
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": attached, "power": number(2), "toughness": number(2)}]},
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentUnattached", "object": SELF},
         "effects": [{"kind": "sacrificePermanent", "permanent": {"kind": "triggeringPermanent"}}]},
        {"kind": "keywordAbility", "source": SELF,
         "ability": {"kind": "equip", "costs": [{"kind": "payMana", "manaCost": "{2}"}]}}]}
    net = build_petri_net([graft, BEAR, creature("Elk", 1, 1), MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"bf:me:Graft": 1, "carry:me:Graft:Bear": 1, "boost:me:Bear": 2, "tough:me:Bear": 2,
                                 "bf:me:Bear": 1, "bf:me:Elk": 1, "creatures:me": 2, "perms:me": 3,
                                 "mana:me": 2, "mana:me:R": 2})
    marking = net.fire(marking, "equip:me:Graft")
    assert "attach:me:Graft:Bear>Elk" not in net.transitions  # leaving the Bear always sacrifices it
    after = net.fire(marking, "attach:me:Graft:Bear:sacrificed>Elk")
    assert after["gy:me:Bear"] == 1 and after.get("bf:me:Bear", 0) == 0 and after["creatures:me"] == 1
    assert after["carry:me:Graft:Elk"] == 1 and after["boost:me:Elk"] == 2


def test_a_spell_that_untaps_chosen_lands_readies_that_many() -> None:
    lands = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Land"}}
    snap = {"name": "Snap", "typeLine": "Instant", "manaCost": "{1}", "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "choosePermanents", "id": "lands", "candidates": lands, "minimum": number(0),
             "maximum": number(2), "player": CONTROLLER},
            {"kind": "untapPermanents", "objects": {"kind": "decisionResult", "decisionId": "lands"}}]}]}
    net = build_petri_net([snap, MOUNTAIN], [BEAR])
    assert ("untapLands:me", 2.0) in {(p, w.const) for p, w in net.transitions["cast:me:Snap"].outputs}
    marking = main_phase(net, **{"untapLands:me": 2, "tapped:me:Mountain": 3})
    once = net.fire(marking, "untapLand:me:Mountain")
    twice = net.fire(once, "untapLand:me:Mountain")
    assert twice["bf:me:Mountain"] == 2 and twice["tapped:me:Mountain"] == 1
    assert not net.enabled(twice, net.transitions["untapLand:me:Mountain"])


def test_the_lands_a_spell_untaps_are_all_chosen_as_it_resolves() -> None:
    lands = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Land"}}
    snap = {"name": "Snap", "typeLine": "Instant", "manaCost": "{1}", "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "choosePermanents", "id": "lands", "candidates": lands, "minimum": number(0),
             "maximum": number(2), "player": CONTROLLER},
            {"kind": "untapPermanents", "objects": {"kind": "decisionResult", "decisionId": "lands"}}]}]}
    net = build_petri_net([snap, MOUNTAIN], [BEAR])
    marking = main_phase(net, **{"hand:me:Snap": 1, "hand:me": 1, "mana:me": 1, "mana:me:R": 1,
                                 "tapped:me:Mountain": 1, "lands:me": 1})
    once = net.fire(net.fire(marking, "cast:me:Snap"), "untapLand:me:Mountain")
    assert once["untapLands:me"] == 1 and once["bf:me:Mountain"] == 1
    # the token left waits for no land tapped later: the other moves wait for the choice to end
    enabled = {t.id for t in net.enabled_transitions(once)}
    assert "mana:me:Mountain:type:R" not in enabled and "untapLands:me:done" in enabled
    tapped = net.fire(net.fire(once, "untapLands:me:done"), "mana:me:Mountain:type:R")
    assert not tapped.get("untapLands:me") and tapped["tapped:me:Mountain"] == 1
    assert not net.enabled(tapped, net.transitions["untapLand:me:Mountain"])


def test_a_spell_that_returns_x_chosen_cards_pays_x_and_returns_them_all() -> None:
    x = {"kind": "decisionResult", "decisionId": "xValue"}
    recall = {"name": "Recall", "typeLine": "Sorcery", "manaCost": "{X}{W}{W}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [{
            "kind": "chooseTargets", "id": "picked", "minimum": x, "maximum": x,
            "candidates": {"kind": "cards", "where": CREATURE,
                           "zone": {"kind": "graveyard", "player": CONTROLLER}}}]},
        "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "picked"},
                     "to": {"kind": "battlefield", "player": CONTROLLER, "tapped": False}}]}]}
    net = build_petri_net([recall, creature("Elk", 2, 2), creature("Owl", 1, 1), creature("Owl", 1, 1)], [BEAR])
    casts = {t.id for t in net.transitions.values() if t.card == "Recall"}
    assert {"cast:me:Recall:x1:Elk", "cast:me:Recall:x2:Elk+Owl", "cast:me:Recall:x3:Elk+2xOwl"} <= casts
    assert not any(":x2:2xElk" in t or ":x3:3xOwl" in t for t in casts)  # no more of a card than the deck has
    marking = main_phase(net, **{"hand:me:Recall": 1, "hand:me": 1, "gy:me:Elk": 1, "gy:me:Owl": 1, "gy:me": 2,
                                 "mana:me": 4, "mana:me:W": 4})
    assert not net.enabled({**marking, "mana:me": 3, "mana:me:W": 3}, net.transitions["cast:me:Recall:x2:Elk+Owl"])
    after = net.fire(marking, "cast:me:Recall:x2:Elk+Owl")
    assert after["new:me:Elk"] == 1 and after["new:me:Owl"] == 1 and after.get("mana:me", 0) == 0
    assert after.get("gy:me:Elk", 0) == 0 and after.get("gy:me:Owl", 0) == 0 and after["gy:me"] == 1  # the spell



def test_a_cast_needs_its_pips_and_its_generic_mana() -> None:
    rage = {"name": "Rage", "typeLine": "Sorcery", "manaCost": "{1}{R}", "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "loseLife", "amount": number(1), "player": {"kind": "opponentsOf", "player": CONTROLLER}}]}]}
    net = build_petri_net([rage, MOUNTAIN], [BEAR])
    cast = net.transitions["cast:me:Rage"]
    one = main_phase(net, **{"hand:me:Rage": 1, "hand:me": 1, "mana:me:R": 1, "mana:me": 1})
    assert not net.enabled(one, cast)  # the R pip leaves nothing for {1}
    two = main_phase(net, **{"hand:me:Rage": 1, "hand:me": 1, "mana:me:R": 2, "mana:me": 2})
    assert net.enabled(two, cast) and net.fire(two, cast).get("mana:me", 0) == 0


def test_a_discard_fires_a_discard_trigger_that_shrinks_each_opposing_creature() -> None:
    opponents = {"kind": "opponentsOf", "player": CONTROLLER}
    fiend = creature("Fiend", 5, 4, {
        "kind": "triggeredAbility", "source": SELF,
        "event": {"kind": "playerDiscardedCard", "excludeSource": True, "player": CONTROLLER},
        "effects": [{"kind": "putCounters", "counter": "-1/-1", "count": number(1),
                     "permanent": {"kind": "eachPermanent", "player": opponents, "where": CREATURE}}]})
    wolf = creature("Wolf", 3, 3)
    pitch = {"kind": "discardCard", "card": {"kind": "chosenObject", "id": "pitch"}}
    brew = {"name": "Brew", "typeLine": "Enchantment", "manaCost": "{B}", "rules": [activated(
        [{"kind": "payMana", "manaCost": "{B}"}, pitch, {"kind": "sacrificePermanent", "permanent": SELF}],
        [{"kind": "gainLife", "amount": number(1), "player": CONTROLLER}],
        choose("pitch", {"kind": "cards", "zone": {"kind": "hand", "player": CONTROLLER}}))]}
    net = build_petri_net([fiend, brew, MOUNTAIN], [BEAR, wolf])
    marking = main_phase(net, **{"bf:me:Fiend": 1, "bf:me:Brew": 1, "creatures:me": 1, "perms:me": 2,
                                 "hand:me": 1, "hand:me:Mountain": 1, "mana:me": 1, "mana:me:B": 1,
                                 "bf:opponent:Bear": 2, "creatures:opponent": 2, "perms:opponent": 2})
    after = net.fire(marking, "act:me:Brew:0-Mountain")
    assert after["discarded:me"] == 1 and after["trig:me:Fiend:0"] == 1  # one card discarded, one Fiend
    after = net.fire(after, "trigger:me:Fiend:0")
    assert after.get("counters:me", 0) == marking.get("counters:me", 0)  # the counters are not the player's
    assert after["boost:opponent:Bear"] == -1 and after["tough:opponent:Bear"] == -1  # both Bears
    assert after.get("boost:opponent:Wolf", 0) == 0  # no Wolf on the battlefield: none to shrink


def test_a_regenerated_creature_is_tapped_and_leaves_combat_instead_of_dying() -> None:
    def instant(name: str, effect: dict[str, Any]) -> dict[str, Any]:
        return {"name": name, "typeLine": "Instant", "manaCost": "{B}", "rules": [{
            "kind": "spellAbility", "source": SELF, "effects": [effect], "declaration": {
                "kind": "castingDeclaration", "decisions": [choose("target", {"kind": "permanents", "where": CREATURE},
                                                                 kind="chooseTargets")]}}]}
    mend = instant("Mend", {"kind": "installRegenerationShield", "object": TARGET, "duration": UNTIL_EOT})
    blade = instant("Blade", {"kind": "destroyPermanent", "permanent": TARGET})
    net = build_petri_net([mend, blade, creature("Wurm", 6, 6), MOUNTAIN], [BEAR])
    # a blocked attacker sits in its pair place (`marking_from_decision`)
    fight = {"blocking:opponent:Bear": 1, "pair:me:Wurm:opponent:Bear": 1, "blockedKind:me:Wurm": 1,
             "owedA:me:Wurm:opponent:Bear": 1, "owedB:me:Wurm:opponent:Bear:Bear": 1, "dmg:me:Wurm": 2,
             "creatures:me": 1, "perms:me": 1, "creatures:opponent": 1, "perms:opponent": 1}
    marking = main_phase(net, **fight, **{"hand:me": 2, "hand:me:Mend": 1, "hand:me:Blade": 1,
                                          "mana:me": 2, "mana:me:B": 2})
    shielded = net.fire(marking, "cast:me:Mend#shield:me:Wurm@opponent@Bear")  # on the blocked attacker
    assert shielded["shield:me:Wurm"] == 1
    assert not net.enabled({**shielded, "bf:me:Wurm": 1}, net.transitions["cast:me:Blade@Wurm:mine"])  # shield first
    after = net.fire(shielded, "cast:me:Blade@Wurm:regenerated@opponent@Bear")
    assert after["tapped:me:Wurm"] == 1 and after["creatures:me"] == 1
    assert after.get("shield:me:Wurm", 0) == 0 and after.get("dmg:me:Wurm", 0) == 0
    for owed in ("pair:me:Wurm:opponent:Bear", "owedA:me:Wurm:opponent:Bear", "owedB:me:Wurm:opponent:Bear:Bear"):
        assert after.get(owed, 0) == 0  # out of combat: it deals and takes no combat damage
    assert after.get("blocking:opponent:Bear", 0) == 0 and after["bf:opponent:Bear"] == 1  # its blocker stays, unblocking
    assert after.get("gy:me:Wurm", 0) == 0


def test_a_destroy_aimed_at_an_artifact_takes_an_artifact_creature_and_no_other() -> None:
    artifact = {"kind": "cardTypeContains", "value": "Artifact"}
    smasher = creature("Smasher", 2, 1, activated(
        [{"kind": "payMana", "manaCost": "{R}"}, {"kind": "sacrificePermanent", "permanent": SELF}],
        [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "targetPermanent"}}],
        {**choose("targetPermanent", {"kind": "permanents", "where": artifact}, kind="chooseTargets")}))
    golem = {**creature("Golem", 4, 4), "typeLine": "Artifact Creature — Golem"}
    net = build_petri_net([smasher, MOUNTAIN], [golem, BEAR])
    aimed = {str(t.provenance.get("target")) for t in net.transitions.values() if t.card == "Smasher"}
    assert "Golem" in aimed and "Bear" not in aimed
    move = next(t for t in net.transitions.values()
                if t.card == "Smasher" and t.provenance.get("target") == "Golem" and "~" not in t.id
                and any(p == "bf:opponent:Golem" for p, _ in t.inputs) and any(p == "bf:me:Smasher" for p, _ in t.inputs))
    marking = main_phase(net, **{"bf:me:Smasher": 1, "creatures:me": 1, "perms:me": 1, "mana:me": 1, "mana:me:R": 1,
                                 "bf:opponent:Golem": 1, "creatures:opponent": 1, "artifacts:opponent": 1,
                                 "perms:opponent": 1})
    after = net.fire(marking, move.id)
    assert after["gy:opponent:Golem"] == 1 and after.get("artifacts:opponent", 0) == 0
    assert after["gy:me:Smasher"] == 1
    # a tapped target (it attacked on its controller's turn), from a source that just arrived
    late = next(t for t in net.transitions.values()
                if t.card == "Smasher" and {"tapped:opponent:Golem", "new:me:Smasher"} <= {p for p, _ in t.inputs})
    marking = {**marking, "bf:opponent:Golem": 0, "tapped:opponent:Golem": 1, "bf:me:Smasher": 0, "new:me:Smasher": 1}
    assert net.fire(marking, late.id)["gy:opponent:Golem"] == 1
