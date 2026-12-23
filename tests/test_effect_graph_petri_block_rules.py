"""Blocks in the Petri net: trample over several blockers (CR 702.19c) and attackers that must be
blocked if able (CR 509.1c)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Landmarks, Node
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ON_BATTLEFIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}


def creature(name: str, power: int, toughness: int, *keywords: str, granted: tuple[str, ...] = ()) -> dict[str, Any]:
    """A creature with keyword abilities and keywords its own static ability grants it."""
    rules: list[dict[str, Any]] = [{"kind": "keywordAbility", "ability": {"kind": k}, "source": SELF}
                                   for k in keywords]
    rules += [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD,
               "modifiers": [{"kind": "grantKeyword", "keyword": k, "objects": SELF}]} for k in granted]
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": rules}


TRAMPLER = creature("Trampler", 10, 10, "trample")
BIG, SMALL = creature("Big", 1, 4), creature("Small", 1, 3)


def board(net: Any, mine: dict[str, int], theirs: dict[str, int], *, step: str = "main1",
          their_life: int = 20) -> dict[str, float]:
    marking = initial_marking(net, active="me", step=step)
    for side, cards in (("me", mine), ("opponent", theirs)):
        for name, count in cards.items():
            marking[f"bf:{side}:{name}"] = count
        marking[f"creatures:{side}"] = sum(cards.values())
        marking[f"perms:{side}"] = sum(cards.values())
    marking["attacks:me"] = sum(mine.values())
    marking["startLife:opponent"] = their_life
    return marking


def to_step(net: Any, marking: dict[str, float], step: str) -> dict[str, float]:
    for _ in range(200):
        marking = net.settle(marking)
        if marking.get(f"phase:me:{step}"):
            return marking
        marking = net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "pass"))
    raise AssertionError(step)


def damage(net: Any, marking: dict[str, float]) -> dict[str, float]:
    # through the first-strike step when it happens (a first or double striker in combat)
    return net.settle(to_step(net, marking, "combatDamage"))


def double_block(*assigned: str) -> tuple[Any, dict[str, float]]:
    """The 10/10 trampler blocked by a 4-toughness creature, a 3-toughness one helping, the
    damage assigned (lethal) to `assigned`; the opponent at 6."""
    net = build_petri_net([TRAMPLER], [BIG, SMALL])
    marking = board(net, {"Trampler": 1}, {"Big": 1, "Small": 1}, step="declareAttackers", their_life=6)
    marking = to_step(net, net.fire(marking, "attack:me:Trampler"), "declareBlockers")
    marking = net.fire(marking, "block:me:Trampler:opponent:Big")
    marking = net.fire(marking, "block:me:Trampler:opponent:Small#help")
    for b in assigned:
        marking = net.fire(marking, f"assign:me:Trampler:opponent:{b}:lethal")
    return net, damage(net, marking)


def test_trample_over_two_blockers_needs_lethal_damage_for_both() -> None:
    for assigned in ((), ("Big", "Small"), ("Small", "Big")):
        _, marking = double_block(*assigned)
        assert marking.get("lifeLost:opponent") == 3, assigned
        assert not marking.get("Lost:opponent") and not marking.get("Victory:me")


def test_trample_waits_for_every_blocker_to_be_assigned_lethal_damage() -> None:
    _, marking = double_block("Small")  # the first blocker was assigned nothing
    assert not marking.get("lifeLost:opponent")


def test_trample_over_one_blocker_sends_the_rest() -> None:
    net = build_petri_net([TRAMPLER], [BIG])
    marking = board(net, {"Trampler": 1}, {"Big": 1}, step="declareAttackers", their_life=6)
    marking = to_step(net, net.fire(marking, "attack:me:Trampler"), "declareBlockers")
    marking = damage(net, net.fire(marking, "block:me:Trampler:opponent:Big"))
    assert marking.get("lifeLost:opponent") == 6
    assert marking.get("Lost:opponent") == 1


def test_a_trample_lethal_only_through_one_blocker_is_not_proven() -> None:
    net = build_petri_net([TRAMPLER], [BIG, SMALL])
    marking = board(net, {"Trampler": 1}, {"Big": 1, "Small": 1}, their_life=6)
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status != "proven"
    net = build_petri_net([TRAMPLER], [BIG])
    marking = board(net, {"Trampler": 1}, {"Big": 1}, their_life=6)
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "proven"


LURE = creature("Lure", 2, 2, granted=("mustBeBlockedIfAble",))
FLYING_LURE = creature("FlyingLure", 2, 2, "flying", granted=("mustBeBlockedIfAble",))
GROUND = creature("Ground", 1, 1)


def at_blocks(attacker: dict[str, Any], blockers: dict[str, int]) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([attacker], [GROUND])
    marking = board(net, {attacker["name"]: 1}, blockers, step="declareAttackers")
    return net, to_step(net, net.fire(marking, f"attack:me:{attacker['name']}"), "declareBlockers")


def test_a_lure_attacker_with_a_legal_blocker_must_be_blocked() -> None:
    net, marking = at_blocks(LURE, {"Ground": 1})
    assert "mustBeBlockedIfAble" in net.kinds[("me", "Lure")]["keywords"]
    passing = net.transitions["pass:me:declareBlockers"]
    assert not net.enabled(marking, passing)
    assert net.enabled(net.fire(marking, "block:me:Lure:opponent:Ground"), passing)


def test_a_lure_attacker_with_no_legal_blocker_needs_no_block() -> None:
    net, marking = at_blocks(FLYING_LURE, {"Ground": 1})  # a ground creature can't block a flyer
    assert net.enabled(marking, net.transitions["pass:me:declareBlockers"])
    net, marking = at_blocks(LURE, {"Ground": 0})  # no creature left to block it
    assert net.enabled(marking, net.transitions["pass:me:declareBlockers"])


def test_the_search_offers_no_declaration_that_leaves_a_lure_attacker_unblocked() -> None:
    net, marking = at_blocks(LURE, {"Ground": 1})
    search = AndOrSearch(net, "me")
    node = Node(marking, mine=False, blocks_ok=True)
    answers = search.their_children(node, Landmarks(), frozenset())
    assert answers and all(child.marking.get("atk:me:Lure", 0) == 0 for _, child in answers)


def test_trample_counts_the_damage_already_marked_on_the_blocker() -> None:
    trampler, blocker = creature("Trampler", 6, 6, "trample"), creature("Blocker", 1, 2)
    net = build_petri_net([trampler], [blocker])
    marking = board(net, {"Trampler": 1}, {"Blocker": 1}, step="declareAttackers")
    marking = to_step(net, net.fire(marking, "attack:me:Trampler"), "declareBlockers")
    marking = net.fire(marking, "block:me:Trampler:opponent:Blocker")
    marking["dmg:opponent:Blocker"] = 1  # one damage marked earlier this turn
    assert damage(net, marking).get("lifeLost:opponent") == 5


def test_a_double_strike_trampler_strikes_once_per_damage_step() -> None:
    event = {"kind": "combatDamageToPlayer", "source": SELF}
    striker = creature("Striker", 4, 4, "doubleStrike", "trample")
    striker["rules"].append({"kind": "triggeredAbility", "source": SELF, "event": event, "effects": [
        {"kind": "gainLife", "amount": {"kind": "integer", "value": 1},
         "player": {"kind": "controllerOf", "object": SELF}}]})
    net = build_petri_net([striker], [creature("Chump", 1, 1)])
    marking = board(net, {"Striker": 1}, {"Chump": 1}, step="declareAttackers")
    marking = to_step(net, net.fire(marking, "attack:me:Striker"), "declareBlockers")
    marking = net.fire(marking, "block:me:Striker:opponent:Chump")
    marking = net.settle(to_step(net, marking, "firstStrikeDamage"))
    assert marking.get("lifeLost:opponent") == 3  # power less the blocker's lethal 1
    assert marking.get("gy:opponent:Chump") == 1  # it died in the first-strike step
    marking = net.settle(to_step(net, marking, "combatDamage"))
    assert marking.get("lifeLost:opponent") == 3 + 4  # the dead blocker absorbs nothing
    assert marking.get("lifeGained:me") == 2  # the trigger once per damage step


BAIT = creature("Bait", 2, 2, granted=("allMustBlockIfAble",))
BLOCKED_BY = {"kind": "eventPattern", "lemma": "block", "subject": {"role": "attacker", "object": SELF},
              "counterpart": {"role": "blocker", "where": {"kind": "cardTypeContains", "value": "Creature"}}}
BLOCKER_DRAWS = {"kind": "triggeredAbility", "source": SELF, "event": BLOCKED_BY, "effects": [
    {"kind": "drawCards", "count": {"kind": "integer", "value": 1},
     "player": {"kind": "controllerOf", "object": {"kind": "combatCounterpart"}}}]}


def test_every_creature_able_to_block_an_all_must_block_attacker_blocks_it() -> None:
    net, marking = at_blocks(BAIT, {"Ground": 3})
    passing = net.transitions["pass:me:declareBlockers"]
    assert not net.enabled(marking, passing)
    marking = net.fire(marking, "block:me:Bait:opponent:Ground")
    for _ in range(2):
        assert not net.enabled(marking, passing)  # an untapped creature able to block it is left
        marking = net.fire(marking, "block:me:Bait:opponent:Ground#help")
    assert marking.get("blocking:opponent:Ground") == 3 and net.enabled(marking, passing)


def test_the_search_offers_only_declarations_where_all_able_creatures_block() -> None:
    net, marking = at_blocks(BAIT, {"Ground": 3})
    answers = AndOrSearch(net, "me").their_children(Node(marking, mine=False, blocks_ok=True), Landmarks(), frozenset())
    assert answers and all(child.marking.get("blocking:opponent:Ground") == 3 for _, child in answers)


def test_a_creature_that_must_block_one_attacker_blocks_no_other() -> None:
    other = creature("Other", 3, 3)
    blocks = ["block:me:Other:opponent:Ground", "block:me:Other:opponent:Bird"]
    # (bait, whether a ground creature may still block the other attacker, whether a flier may)
    for bait, ground, bird in ((BAIT, False, False), (creature("Bait", 2, 2, granted=("mustBeBlockedIfAble",)), True, True),
                               (creature("Bait", 2, 2, "flying", granted=("allMustBlockIfAble",)), True, False)):
        net = build_petri_net([bait, other], [GROUND, creature("Bird", 1, 1, "flying")])
        marking = board(net, {"Bait": 1, "Other": 1}, {"Ground": 1, "Bird": 1}, step="declareAttackers")
        marking = net.fire(marking, "attack:me:Other")
        alone = to_step(net, marking, "declareBlockers")
        assert all(net.enabled(alone, net.transitions[t]) for t in blocks)  # the Bait stays home
        both = to_step(net, net.fire(marking, "attack:me:Bait"), "declareBlockers")
        assert [net.enabled(both, net.transitions[t]) for t in blocks] == [ground, bird]
        both = net.fire(both, "block:me:Bait:opponent:Bird")
        assert net.enabled(both, net.transitions[blocks[0]]) is ground  # blocked, it still asks for the others


def test_becoming_blocked_by_each_creature_draws_a_card_for_the_blocker_controller() -> None:
    bait = {**BAIT, "rules": [*BAIT["rules"], BLOCKER_DRAWS]}
    net, marking = at_blocks(bait, {"Ground": 3})
    assert not net.unclassified.get("trigger:eventPattern")
    marking = net.fire(marking, "block:me:Bait:opponent:Ground")
    for _ in range(2):
        marking = net.fire(marking, "block:me:Bait:opponent:Ground#help")
    trigger = next(t for t in net.transitions.values() if t.kind == "trigger" and t.card == "Bait")
    assert marking.get(trigger.inputs[0][0]) == 3  # one per blocking creature
    for _ in range(3):
        marking = net.fire(marking, trigger.id)
    assert marking.get("drawReq:opponent") == 3 and not marking.get("drawReq:me")
