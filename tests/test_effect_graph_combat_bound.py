"""The combat bound (`combat_bound.py`) and its three uses in the proof search (`damage_through.py`).

Small hand-built combats (synthetic test cards). One test per block primitive the bound reads,
each against the net's own combat played out (`guaranteed_damage`); the positions where it must
abstain, the triggers a block feeds and the moves on a blocked attacker; then the search: my lines ordered by the damage they get through, a proof asked the
strongest blocks first, the gate before a proof is reported or played. Everything is off by
default: `test_search_golden.py` pins that nothing moved.
"""

from __future__ import annotations

import asyncio
import pickle
from typing import Any

import pytest
from deepdeck_agent import Decision, Game
from test_effect_graph_petri_block_rules import BAIT, LURE
from test_effect_graph_petri_combat import creature, setup, to_step
from test_effect_graph_petri_infect_grants import TRAITOR
from test_net_adversary import FINISH, ME, THEM, Stub, attack, card
from test_search_golden import CASES

from deepdeck_examples.effect_graph.adversarial import AdversarialResult, AndOrSearch
from deepdeck_examples.effect_graph.combat_bound import (
    CombatModel,
    blocker_cap,
    cant_block,
    evasion,
    first_strikes,
    join,
    joins,
    menace,
    single_block,
    trample,
    unblocked,
)
from deepdeck_examples.effect_graph.components import (
    ATTACK_ORDERS,
    BLOCK_ORDERS,
    PROOF_GATES,
    REPLY_ORDERS,
    SEARCHES,
)
from deepdeck_examples.effect_graph.petri import (
    Guard,
    PetriNet,
    Transition,
    build_petri_net,
    const,
    initial_marking,
    sorcery_window,
)
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

Board = dict[str, tuple[dict[str, Any], int]]

OX, PUP, BEAR, WALL = creature("Ox", 5, 5), creature("Pup", 1, 1), creature("Bear", 2, 2), creature("Wall", 0, 4)
RHINO = creature("Rhino", 7, 7, "trample")
LONER = creature("Loner", 7, 7, "trample", "maxOneBlocker")
DRAKE, SPIDER = creature("Drake", 3, 3, "flying"), creature("Spider", 1, 3, "reach")
ROGUE = creature("Rogue", 4, 4, "menace")
DEFENCE: Board = {"Bear": (BEAR, 2), "Wall": (WALL, 1)}


def at_blocks(mine: Board, theirs: Board, life: int = 20) -> tuple[PetriNet, dict[str, float]]:
    """Every creature of `mine` attacks; the opponent, at `life`, is about to declare blocks."""
    net, marking = setup(mine, theirs)
    marking["startLife:opponent"] = life
    for name, (_, count) in mine.items():
        for _ in range(count):
            marking = net.fire(marking, f"attack:me:{name}")
    return net, to_step(net, marking, "declareBlockers")


def main1(mine: Board, theirs: Board, life: int) -> tuple[PetriNet, dict[str, float]]:
    """My first main phase, these creatures untapped, the opponent at `life`."""
    net = build_petri_net([c for c, _ in mine.values()], [c for c, _ in theirs.values()])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for side, board in (("me", mine), ("opponent", theirs)):
        for name, (_, count) in board.items():
            marking[f"bf:{side}:{name}"] = count
            for total in (f"creatures:{side}", f"perms:{side}"):
                marking[total] = marking.get(total, 0) + count
    marking["startLife:opponent"] = life
    return net, marking


def bound(net: PetriNet, marking: dict[str, float]) -> tuple[float | None, float | None]:
    """(the bound, the net's own least damage over every declaration played out)."""
    search = AndOrSearch(net, "me")
    return search.least_through(marking), search.guaranteed_damage(marking)


def blockers(transitions: list[Transition]) -> set[str]:
    return {t.id.split(":")[4].removesuffix("#help") for t in transitions}


def moves(result: AdversarialResult) -> list[str]:
    return [s.transition for steps, side in result.line if side == "me" for s in steps]


# -- one primitive, one test ----------------------------------------------------------------------


def test_unblocked_an_attacker_deals_its_power() -> None:
    net, marking = at_blocks({"Ox": (OX, 1), "Pup": (PUP, 1)}, {})
    weights = unblocked(net, "me", "Ox")
    assert not isinstance(weights, str) and [w.value(marking) for w in weights] == [5.0]
    assert CombatModel(net, "me").damage_through(marking) == 6.0
    assert bound(net, marking) == (6.0, 6.0)  # nothing to block with


def test_single_block_one_creature_stops_one_attacker() -> None:
    net, marking = at_blocks({"Ox": (OX, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 1)})
    block = net.transitions["block:me:Ox:opponent:Bear"]
    assert single_block(block) and not menace(block) and not join(block)
    assert CombatModel(net, "me").damage_through(net.fire(marking, block)) == 1.0
    assert bound(net, marking) == (1.0, 1.0)  # the Bear takes the Ox, the Pup gets through


def test_evasion_a_flier_is_blocked_by_reach_only() -> None:
    net, marking = at_blocks({"Drake": (DRAKE, 1), "Ox": (OX, 1)}, {"Bear": (BEAR, 1), "Spider": (SPIDER, 1)})
    assert blockers(evasion(net, "me", "Drake")) == {"Spider"}  # no block of the Drake by a Bear
    assert {"Bear", "Spider"} <= blockers(evasion(net, "me", "Ox"))
    assert bound(net, marking) == (0.0, 0.0)  # the Spider on the Drake, the Bear on the Ox
    net, marking = at_blocks({"Drake": (DRAKE, 1), "Ox": (OX, 1)}, {"Bear": (BEAR, 2)})
    assert bound(net, marking) == (3.0, 3.0)  # nothing reaches the Drake


def test_menace_needs_two_blockers() -> None:
    net, marking = at_blocks({"Rogue": (ROGUE, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 2)})
    first = evasion(net, "me", "Rogue")
    assert first and all(menace(t) and not single_block(t) for t in first)
    assert bound(net, marking) == (1.0, 1.0)  # both Bears on the Rogue
    net, marking = at_blocks({"Rogue": (ROGUE, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 1)})
    assert bound(net, marking) == (4.0, 4.0)  # one Bear cannot block it: it takes the Pup


def test_join_more_creatures_on_one_attacker() -> None:
    net, marking = at_blocks({"Ox": (OX, 1)}, {"Bear": (BEAR, 2)})
    helpers = joins(net, "me", "Ox")
    assert "Bear" in blockers(helpers) and all(join(t) and not single_block(t) for t in helpers)
    model = CombatModel(net, "me")
    assert model.attackers["atk:me:Ox"].unknown is None
    # a second blocker stops nothing more of a creature without trample: the strongest
    # declarations never add it
    assert all(len(ids) == 1 for _, ids in model.strongest(marking, 4))


def test_trample_goes_over_the_sum_of_the_blockers_toughness() -> None:
    net, marking = at_blocks({"Rhino": (RHINO, 1)}, {"Bear": (BEAR, 2)})
    excess = trample(net, "me", "Rhino")
    assert not isinstance(excess, str) and excess
    one = net.fire(marking, "block:me:Rhino:opponent:Bear")
    two = net.fire(one, "block:me:Rhino:opponent:Bear#help")
    model = CombatModel(net, "me")
    assert [model.damage_through(m) for m in (marking, one, two)] == [7.0, 5.0, 3.0]
    assert bound(net, marking) == (3.0, 3.0)
    net, marking = at_blocks({"Rhino": (RHINO, 1)}, DEFENCE)
    assert bound(net, marking) == (0.0, 0.0)  # 2 + 2 + 4 of toughness in front of 7 power


def test_blocker_cap_a_trampler_one_creature_may_block_faces_the_toughest() -> None:
    net, marking = at_blocks({"Loner": (LONER, 1)}, DEFENCE)
    assert joins(net, "me", "Loner") == []  # the static form: the net has no join for it
    assert bound(net, marking) == (3.0, 3.0)  # 7 power less the Wall's 4, the toughest legal blocker
    search = AndOrSearch(net, "me")
    assert [s.transition for s in (search.strongest_block_sets(marking, 1) or [])[0][0]] == \
        ["block:me:Loner:opponent:Wall"]


def test_blocker_cap_given_by_a_counter_closes_the_joins_while_it_is_there() -> None:
    # the conditional form: each join of the attacker is guarded on the kind's counter place
    net, marking = at_blocks({"Rhino": (RHINO, 1)}, DEFENCE)
    cap = Guard(net.place("ctr:me:Rhino", "rule", "me"), "<=", const(0))
    assert blocker_cap(cap) and not cant_block(cap)
    for t in joins(net, "me", "Rhino"):
        t.guards.append(cap)
    search = AndOrSearch(net, "me")
    assert search._combat_model().abstains(marking) is None
    assert search.least_through(marking) == 0.0  # no counter: all three block it
    countered = {**marking, "ctr:me:Rhino": 1.0}
    assert (search.least_through(countered), search.guaranteed_damage(countered)) == (3.0, 3.0)


def test_cant_block_a_creature_that_cannot_block_for_now() -> None:
    net, marking = at_blocks({"Ox": (OX, 1)}, {"Wall": (WALL, 1)})
    ban = Guard(net.place("pacified:opponent:Wall", "rule", "opponent"), "<=", const(0), "prohibition")
    assert cant_block(ban) and not blocker_cap(ban)
    net.transitions["block:me:Ox:opponent:Wall"].guards.append(ban)
    search = AndOrSearch(net, "me")
    assert search._combat_model().abstains(marking) is None
    assert search.least_through(marking) == 0.0
    held = {**marking, "pacified:opponent:Wall": 1.0}
    assert (search.least_through(held), search.guaranteed_damage(held)) == (5.0, 5.0)


# -- first strike and double strike: who deals damage, and when --------------------------------------


KNIGHT, TWIN = creature("Knight", 2, 2, "firstStrike"), creature("Twin", 2, 2, "doubleStrike")
DUELIST = creature("Duelist", 2, 2, "firstStrike")
SLAYER, FENCER = creature("Slayer", 8, 1, "firstStrike"), creature("Fencer", 4, 1, "firstStrike")
HYDRA = creature("Hydra", 7, 7, "trample", "doubleStrike")


@pytest.mark.parametrize(("mine", "theirs", "least"), [
    ({"Knight": (KNIGHT, 1)}, {}, 2.0),  # its power, one step earlier
    ({"Knight": (KNIGHT, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 1)}, 1.0),
    ({"Twin": (TWIN, 1)}, {}, 4.0),  # one hit per step
    ({"Twin": (TWIN, 1), "Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, 4.0),  # the Ox is the one to stop
    ({"Ox": (OX, 1), "Pup": (PUP, 1)}, {"Duelist": (DUELIST, 1)}, 1.0),
    ({"Lancer": (creature("Lancer", 6, 6, "trample", "firstStrike"), 1)}, {"Bear": (BEAR, 1)}, 4.0),
])
def test_first_strike_changes_the_step_not_the_damage(mine: Board, theirs: Board, least: float) -> None:
    net, marking = at_blocks(mine, theirs)
    assert bound(net, marking) == (least, least)


@pytest.mark.parametrize(("attacker", "theirs", "least"), [
    (RHINO, {"Duelist": (DUELIST, 1)}, 5.0),  # it survives the 2 and tramples over
    (RHINO, {"Slayer": (SLAYER, 1)}, 0.0),  # dead before it strikes
    (RHINO, {"Fencer": (FENCER, 1)}, 6.0),
    (RHINO, {"Fencer": (FENCER, 2)}, 0.0),  # 4 and 4: together they kill it
    (RHINO, {"Dancer": (creature("Dancer", 4, 4, "doubleStrike"), 1)}, 3.0),  # only its first strike comes first
    (creature("Lancer", 7, 7, "trample", "firstStrike"), {"Slayer": (SLAYER, 1)}, 6.0),  # both strike first
    (HYDRA, {"Slayer": (SLAYER, 1)}, 6.0),  # its first strike lands, its second does not
])
def test_a_first_striker_kills_a_trampler_before_it_strikes(attacker: dict[str, Any], theirs: Board, least: float) -> None:
    net, marking = at_blocks({attacker["name"]: (attacker, 1)}, theirs)
    assert first_strikes(net, "me", attacker["name"])
    assert bound(net, marking) == (least, least)


def test_a_double_strikers_second_strike_is_never_overrated() -> None:
    net, marking = at_blocks({"Hydra": (HYDRA, 1)}, {"Bear": (BEAR, 1)})
    # 5 over the Bear, then 7 once it is dead: the bound counts the Bear's toughness twice
    assert bound(net, marking) == (10.0, 12.0)


def test_tramplers_of_one_kind_share_the_first_strikers_damage_no_bound() -> None:
    net, marking = at_blocks({"Rhino": (RHINO, 2)}, {"Duelist": (DUELIST, 1)})
    assert CombatModel(net, "me").abstains(marking) == "firstStrike:shared"
    net, marking = at_blocks({"Ox": (OX, 2)}, {"Duelist": (DUELIST, 1)})
    assert bound(net, marking) == (5.0, 5.0)  # without trample a blocked one deals nothing either way


# -- a trigger a block feeds ------------------------------------------------------------------------


SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}


def number(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def pump(power: int, toughness: int) -> dict[str, Any]:
    return {"kind": "modifyPowerToughness", "object": SELF, "duration": {"kind": "untilEndOfCurrentTurn"},
            "power": number(power), "toughness": number(toughness)}


def counters(count: int) -> dict[str, Any]:
    return {"kind": "putCounters", "permanent": SELF, "counter": "+1/+1", "count": number(count)}


def on_block(base: dict[str, Any], role: str, *effects: dict[str, Any]) -> dict[str, Any]:
    """`base` with "whenever this blocks" (`role` blocker) or "whenever this becomes blocked"."""
    counterpart = {"role": "attacker"} if role == "blocker" else {"role": "blocker", "oneOrMore": True}
    return {**base, "rules": [*base["rules"], {
        "kind": "triggeredAbility", "source": SELF, "effects": list(effects),
        "event": {"kind": "eventPattern", "lemma": "block", "subject": {"role": role, "object": SELF},
                  "counterpart": counterpart}}]}


BOAR = on_block(creature("Boar", 4, 4, "trample"), "attacker", pump(2, 2))
GAIN = {"kind": "gainLife", "amount": number(3), "player": YOU}


@pytest.mark.parametrize(("mine", "theirs", "least"), [
    (BOAR, WALL, 2.0),  # 4 + 2 over the Wall's 4
    (BOAR, BEAR, 4.0),  # blocked, 6 over 2: no better than no block
    (RHINO, on_block(creature("Turtle", 1, 2), "blocker", pump(0, 3)), 2.0),
    (RHINO, on_block(creature("Grower", 1, 1), "blocker", counters(2)), 4.0),
    (on_block(creature("Shy", 5, 5, "trample"), "attacker", pump(-2, 0)), PUP, 2.0),
    (RHINO, on_block(creature("Riser", 7, 1, "firstStrike"), "blocker", pump(1, 0)), 0.0),
    (on_block(OX, "attacker", {"kind": "loseLife", "amount": number(2),
                               "player": {"kind": "opponentsOf", "player": YOU}}), BEAR, 2.0),
    (on_block(OX, "attacker", GAIN), BEAR, 0.0),  # life of mine: no less damage
    (OX, on_block(creature("Scholar", 1, 1), "blocker",
                  {"kind": "drawCards", "count": number(1), "player": YOU}), 0.0),
])
def test_a_forced_block_trigger_is_read_as_the_net_resolves_it(mine: dict[str, Any], theirs: dict[str, Any],
                                                              least: float) -> None:
    net, marking = at_blocks({mine["name"]: (mine, 1)}, {theirs["name"]: (theirs, 1)})
    assert CombatModel(net, "me").abstains(marking) is None
    assert bound(net, marking) == (least, least)


def test_life_a_block_trigger_gives_the_defender_makes_up_for_damage() -> None:
    net, marking = at_blocks({"Rhino": (RHINO, 1)}, {"Medic": (on_block(PUP | {"name": "Medic"}, "blocker", GAIN), 1)})
    # the net deals 6 over the Medic, and its controller gained 3 before that
    assert bound(net, marking) == (3.0, 6.0)


@pytest.mark.parametrize(("effect", "why"), [
    (pump(-1, -1), "shrink"),
    ({"kind": "optionalAction", "player": YOU, "effects": [GAIN]}, "choice"),
    ({"kind": "noSuchEffect"}, "unread"),
])
def test_a_block_trigger_that_is_not_bounded_gives_no_bound(effect: dict[str, Any], why: str) -> None:
    net, marking = at_blocks({"Odd": (on_block(creature("Odd", 4, 4), "attacker", effect), 1)}, {"Bear": (BEAR, 1)})
    assert CombatModel(net, "me").abstains(marking) == f"blockTrigger:{why}"


@pytest.mark.parametrize(("theirs", "marked", "least"), [
    ({"Wall": (WALL, 1)}, 2, 5.0),  # 7 over the 2 toughness the Wall has left
    ({"Wall": (WALL, 1)}, 0, 3.0),
])
def test_trample_counts_the_damage_already_marked_on_a_blocker(theirs: Board, marked: int, least: float) -> None:
    net, marking = at_blocks({"Rhino": (RHINO, 1)}, theirs)
    marking["dmg:opponent:Wall"] = marked  # a fight or a burn spell before combat
    assert bound(net, marking) == (least, least)


# -- a move on a blocked attacker -------------------------------------------------------------------


def test_my_own_ability_on_a_blocked_attacker_is_an_option() -> None:
    # its source may be blocked as it is activated: the net has a variant that reads it so
    for effect in (pump(1, 1), {"kind": "installRegenerationShield", "object": SELF,
                                "duration": {"kind": "untilEndOfCurrentTurn"}}):
        stoker = creature("Stoker", 3, 3, "trample")
        stoker["rules"].append({"kind": "activatedAbility", "source": SELF, "effects": [effect],
                                "costs": [{"kind": "payMana", "manaCost": "{1}"}]})
        net, marking = at_blocks({"Stoker": (stoker, 1)}, {"Bear": (BEAR, 1)})
        assert any(place == "blockedKind:me:Stoker" for t in net.transitions.values() if t.kind == "activate"
                   for place, _ in t.reads)
        assert bound(net, marking) == (1.0, 1.0)


def test_a_move_that_writes_nothing_the_damage_reads_is_no_obstacle() -> None:
    net, marking = at_blocks({"Ox": (OX, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 1)})
    net.add(Transition("toast", "activate", "opponent", reads=[("blockedKind:me:Ox", const(1))],
                       outputs=[("lifeGained:opponent", const(3))]))
    assert bound(net, marking) == (1.0, 1.0)


def test_an_ability_waiting_on_its_trigger_matters_only_once_it_waits() -> None:
    net, marking = at_blocks({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)})
    waiting = net.place("trig:opponent:Ghost:0", "event", "opponent")
    net.add(Transition("haunt", "trigger", "opponent", inputs=[(waiting, const(1)), ("pair:me:Ox:opponent:Bear", const(1))],
                       outputs=[("gy:me", const(1))]))
    model = CombatModel(net, "me")
    assert model.abstains(marking) is None
    assert model.abstains({**marking, waiting: 1.0}) == "blockedEffect:pending"


@pytest.mark.parametrize(("mine", "theirs"), [
    ({"Ox": (OX, 2), "Pup": (PUP, 2)}, {"Bear": (BEAR, 2), "Wall": (WALL, 1)}),
    ({"Rhino": (RHINO, 1), "Drake": (DRAKE, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 2), "Spider": (SPIDER, 1)}),
    ({"Rogue": (ROGUE, 1), "Rhino": (RHINO, 1)}, {"Bear": (BEAR, 3), "Wall": (WALL, 1)}),
    ({"Loner": (LONER, 1), "Drake": (DRAKE, 1), "Rogue": (ROGUE, 1)}, {"Wall": (WALL, 2), "Spider": (SPIDER, 1)}),
])
def test_the_primitives_compose(mine: Board, theirs: Board) -> None:
    # several primitives in one combat: the bound is the net's own least damage
    net, marking = at_blocks(mine, theirs)
    found, exact = bound(net, marking)
    assert found is not None and found == exact


def test_the_strongest_declarations_come_least_damage_first_and_are_the_nets() -> None:
    net, marking = at_blocks({"Rhino": (RHINO, 1), "Pup": (PUP, 1)}, DEFENCE)
    search = AndOrSearch(net, "me")
    model = search._combat_model()
    ranked = model.strongest(marking, 6)
    assert [through for through, _ in ranked] == sorted(through for through, _ in ranked)
    every = {tuple(sorted(s.transition for s in steps)) for steps, _ in
             search._every_block_set(marking, search._blocks, limit=4096) or []}
    assert every and all(tuple(sorted(ids)) in every for _, ids in ranked)  # an order, never a new block
    sets = search.strongest_block_sets(marking, 6) or []
    for (through, _), (_, child) in zip(ranked, sets, strict=True):
        dealt = search._hurt(search._combat_outcome(child)[0]) - search._hurt(marking)
        assert dealt == through  # what the net deals once the declaration is played out


# -- an unknown primitive: no bound ---------------------------------------------------------------


def _with_guard(net: PetriNet) -> None:
    net.transitions["block:me:Ox:opponent:Bear"].guards.append(Guard("moon:opponent", ">=", const(1)))


def _with_trigger(net: PetriNet) -> None:
    net.transitions["block:me:Ox:opponent:Bear"].outputs.append((net.place("onBlock:opponent", "rule", "opponent"), const(1)))


def _with_removal(net: PetriNet) -> None:
    net.add(Transition("ambush", "activate", "opponent", inputs=[("pair:me:Ox:opponent:Bear", const(1))],
                       outputs=[("exile:me", const(1))]))


def _with_shrink(net: PetriNet) -> None:
    net.add(Transition("curse", "activate", "opponent", reads=[("blockedKind:me:Ox", const(1))],
                       outputs=[("boostEot:me:Ox", const(1))]))


def _with_unread(net: PetriNet) -> None:
    net.add(Transition("fog", "activate", "opponent", reads=[("blockedKind:me:Ox", const(1))]))


def _with_both(net: PetriNet) -> None:
    net.transitions["hit:me:Ox:combatDamage"].outputs.append(("poison:opponent", const(1)))


def _always(net: PetriNet) -> None:
    """A guard of a shape the bound does not read, always true: the game is the same."""
    for t in net.transitions.values():
        if t.kind == "block":
            t.guards.append(Guard("moon:opponent", "<=", const(0)))


CLERIC, MEDIC = creature("Cleric", 1, 1, "lifelink"), creature("Medic", 3, 2, "lifelink", "firstStrike")


@pytest.mark.parametrize(("mine", "theirs", "least"), [
    ({"Ox": (OX, 1), "Pup": (PUP, 1)}, {"Cleric": (CLERIC, 1)}, 0.0),  # on the Ox: 1 dealt, 1 gained
    ({"Ox": (OX, 1)}, {"Cleric": (CLERIC, 2)}, -2.0),  # the second one joins for the life it gains
    ({"Ox": (OX, 1), "Pup": (PUP, 1)}, {"Medic": (MEDIC, 1)}, -2.0),  # gained a step earlier
    ({"Rhino": (RHINO, 1)}, {"Cleric": (CLERIC, 1)}, 5.0),  # 6 over it
    ({"Knight": (KNIGHT, 1), "Pup": (PUP, 1)}, {"Medic": (MEDIC, 1)}, -2.0),  # all in one step, then the Pup
    ({"Drake": (DRAKE, 1)}, {"Cleric": (CLERIC, 1)}, 3.0),  # no block, no life
])
def test_a_blocker_with_lifelink_gives_back_what_it_deals(mine: Board, theirs: Board, least: float) -> None:
    net, marking = at_blocks(mine, theirs)
    search = AndOrSearch(net, "me")
    assert search.least_through(marking) == least
    declared = min([marking, *(child for _, child in search.strongest_block_sets(marking, 1) or [])],
                   key=search._combat_model().damage_through)
    end = search._combat_outcome(declared)[0]  # and the net's own combat ends there
    assert end.get("lifeLost:opponent", 0.0) - end.get("lifeGained:opponent", 0.0) == least


# -- infect: damage to a player is poison counters, ten of them lose the game


RAT, ADDER = creature("Rat", 2, 2, "infect"), creature("Adder", 3, 3, "infect", "firstStrike")
VIPER, HYDRA = creature("Viper", 2, 2, "infect", "doubleStrike"), creature("Hydra", 7, 7, "infect", "trample")


@pytest.mark.parametrize(("mine", "theirs", "dealt"), [
    ({"Rat": (RAT, 2)}, {}, (0.0, 4.0)),
    ({"Rat": (RAT, 1), "Ox": (OX, 1)}, {}, (5.0, 2.0)),  # they never add up
    ({"Rat": (RAT, 1)}, {"Bear": (BEAR, 1)}, (0.0, 0.0)),
    ({"Viper": (VIPER, 1)}, {}, (0.0, 4.0)),
    ({"Hydra": (HYDRA, 1)}, {"Wall": (WALL, 1)}, (0.0, 3.0)),
    ({"Hydra": (HYDRA, 1)}, {"Cleric": (CLERIC, 1)}, (-1.0, 6.0)),  # life gained makes up for no poison
    ({"Hydra": (HYDRA, 1)}, {"Slayer": (SLAYER, 1)}, (0.0, 0.0)),  # it dies before it strikes
    ({"Adder": (ADDER, 1), "Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, (5.0, 0.0)),  # the Bear on the Adder: 3 of 10 is nearer
])
def test_infect_counts_toward_poison_as_the_net_deals_it(mine: Board, theirs: Board, dealt: tuple[float, float]) -> None:
    net, marking = at_blocks(mine, theirs)
    search = AndOrSearch(net, "me")
    model = search._combat_model()
    best = model.least(marking)
    assert model.abstains(marking) is None and best is not None
    for tid in best[1]:
        marking = net.fire(marking, tid)
    assert model.dealt(marking) == dealt
    end = search._combat_outcome(marking)[0]
    assert (end.get("lifeLost:opponent", 0.0) - end.get("lifeGained:opponent", 0.0), end.get("poison:opponent", 0.0)) == dealt


def test_the_defender_blocks_for_the_total_that_would_kill_it() -> None:
    net, marking = at_blocks({"Rat": (RAT, 1), "Ox": (OX, 1)}, {"Bear": (BEAR, 1)})
    model = AndOrSearch(net, "me")._combat_model()
    # at 20 life, 2 poison of 10 is as near as 4 life of 20: it blocks the Ox
    assert model.least(marking) == (4.0, ("block:me:Ox:opponent:Bear",))
    # with 8 counters already, the Rat is lethal: it blocks the Rat and takes 5
    assert model.least({**marking, "poison:opponent": 8.0}) == (5.0, ("block:me:Rat:opponent:Bear",))
    # both lethal: no block saves it
    both = {**marking, "poison:opponent": 8.0, "startLife:opponent": 5.0}
    found = model.least(both)
    assert found is not None and found[0] >= model.left(both).life


def test_two_blocks_are_found_when_either_attacker_alone_is_lethal() -> None:
    net, marking = at_blocks({"Rat": (RAT, 1), "Ox": (OX, 1)}, {"Bear": (BEAR, 2)}, life=5)
    marking["poison:opponent"] = 8.0
    best = AndOrSearch(net, "me")._combat_model().least(marking)
    assert best is not None and best[0] == 0.0 and len(best[1]) == 2


def test_counters_already_there_make_an_infect_attack_worth_the_whole_total() -> None:
    net, marking = main1({"Rat": (RAT, 1)}, {}, 20)
    search = AndOrSearch(net, "me")
    assert search.attack_value(marking) == 0.2
    assert search.attack_value({**marking, "poison:opponent": 8.0}) == 1.0


MARTYR = creature("Martyr", 2, 2, "firstStrike")
MARTYR["rules"].append({"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
                        "effects": [GAIN]})


@pytest.mark.parametrize(("mine", "theirs", "change", "primitive"), [
    ({"Martyr": (MARTYR, 1)}, {"Bear": (BEAR, 1)}, None, "firstStrike:death"),
    ({"Knight": (KNIGHT, 1)}, {"Cleric": (CLERIC, 1)}, None, "lifelink"),
    ({"Adder": (ADDER, 1)}, {"Cleric": (CLERIC, 1)}, None, "lifelink"),  # it may kill it before it gains
    ({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, _with_both, "mixed"),
    ({"Adder": (ADDER, 1), "Traitor": (TRAITOR, 1)}, {"Bear": (BEAR, 1)}, None, "firstStrike:hit"),
    ({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, _with_guard, "guard:moon"),
    ({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, _with_trigger, "blockTrigger"),
    ({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, _with_removal, "blockedEffect:removed"),
    ({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, _with_shrink, "blockedEffect:boostEot"),
    ({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, _with_unread, "blockedEffect:unread"),
])
def test_an_unknown_primitive_gives_no_bound(mine: Board, theirs: Board, change: Any, primitive: str) -> None:
    net, marking = at_blocks(mine, theirs)
    if change is not None:
        change(net)
    search = AndOrSearch(net, "me")
    assert search._combat_model().abstains(marking) == primitive
    assert search.least_through(marking) is None and search.strongest_block_sets(marking, 3) is None
    assert search.attack_value(marking) is None
    assert search.bound_abstained[primitive] == 3  # counted each time, under its name


def test_creatures_that_all_must_block_one_attacker_leave_the_others_alone() -> None:
    net, marking = at_blocks({"Bait": (BAIT, 1), "Ox": (OX, 1)}, {"Bear": (BEAR, 2)})
    search = AndOrSearch(net, "me")
    assert search.least_through(marking) == 5.0  # both Bears on the Bait, nobody left for the Ox
    declared = search.strongest_block_sets(marking, 1)
    assert declared is not None  # and the net deals it
    assert search._combat_outcome(declared[0][1])[0]["lifeLost:opponent"] == 5.0
    model = search._combat_model()
    assert model.unmet(marking) == {"atk:me:Bait"}
    ranked = model.strongest(marking, 8)
    assert ranked and all(ids == ("block:me:Bait:opponent:Bear", "block:me:Bait:opponent:Bear#help") for _, ids in ranked)


def test_an_attacker_that_must_be_blocked_is_in_every_declaration_listed() -> None:
    net, marking = at_blocks({"Lure": (LURE, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 2)})
    model = AndOrSearch(net, "me")._combat_model()
    ranked = model.strongest(marking, 8)
    assert ranked[0][0] == 0.0 and model.least(marking) == ranked[0]
    assert all("block:me:Lure:opponent:Bear" in ids for _, ids in ranked)


def test_a_block_requirement_nothing_obeys_gives_no_bound() -> None:
    net, marking = at_blocks({"Ox": (OX, 1)}, {})
    search = AndOrSearch(net, "me")
    search._must_block = [Guard("atk:me:Ox", "<=", const(0))]
    assert search.least_through(marking) is None and search.strongest_block_sets(marking, 3) is None
    assert search.bound_abstained == {"mustBlock": 2}


def test_only_the_attacking_kinds_are_asked() -> None:
    # the Rat stays home: its infect is not in this combat
    net, marking = at_blocks({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)})
    net2, marking2 = setup({"Ox": (OX, 1), "Rat": (creature("Rat", 1, 1, "infect"), 1)}, {"Bear": (BEAR, 1)})
    marking2 = to_step(net2, net2.fire(marking2, "attack:me:Ox"), "declareBlockers")
    assert AndOrSearch(net2, "me").least_through(marking2) == AndOrSearch(net, "me").least_through(marking) == 0.0


def all_on(search: AndOrSearch) -> AndOrSearch:
    return PROOF_GATES["top-k"](REPLY_ORDERS["strongest"](ATTACK_ORDERS["guaranteed-damage"](search)))


def summary(result: AdversarialResult) -> tuple[str, int, bool | None, list[str]]:
    return result.status, result.nodes, result.verified, moves(result)


def test_where_the_bound_abstains_the_search_is_todays() -> None:
    mine: Board = {"Knight": (creature("Knight", 6, 6, "firstStrike", "trample"), 1)}
    results = []
    for on in (False, True):
        net, marking = main1(mine, DEFENCE, 3)
        _always(net)
        search = AndOrSearch(net, "me")
        search.max_block_sets = 2  # the natural blocks only: the gate and the strongest replies have work
        if on:
            all_on(search)
        results.append(search.prove(marking, max_nodes=3000, max_seconds=60))
    assert summary(results[0]) == summary(results[1])
    assert results[1].verify["boundAbstained"].keys() == {"guard:moon"}
    assert "gateRejected" not in results[1].verify and "boundAbstained" not in results[0].verify


def test_where_the_analysis_has_nothing_to_say_nothing_changes() -> None:
    # an Ox into a Bear at 20 life: no evasion, no trample, the one block stops everything
    results = []
    for on in (False, True):
        net, marking = main1({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, 20)
        search = all_on(AndOrSearch(net, "me")) if on else AndOrSearch(net, "me")
        assert search.attack_value(marking) == 0.0
        results.append(search.prove(marking, max_nodes=3000, max_seconds=60))
    assert summary(results[0]) == summary(results[1])
    assert results[0].verify == results[1].verify == {} and results[0].disproofs == results[1].disproofs


@pytest.mark.parametrize("case", [c for c in CASES if not c.startswith("crank")])
def test_the_golden_positions_keep_their_verdicts_with_everything_on(case: str) -> None:
    build, max_nodes = CASES[case]
    results = []
    for on in (False, True):
        net, marking, holdings = build()
        search = SEARCHES["pn-andor"](net, "me")
        search.accelerate = False
        search.holdings = holdings
        if on:
            all_on(search)
        results.append(search.prove(marking, max_nodes=max_nodes, max_seconds=600))
    assert (results[0].status, results[0].verified) == (results[1].status, results[1].verified)
    assert results[1].verify.get("gateRejected", 0) == 0


# -- my lines: more damage through first ----------------------------------------------------------


def two_plans(order: str) -> tuple[AndOrSearch, dict[str, float]]:
    """An Ox and a 3/3 trampler into two 0/4 Walls, the opponent at 6, and fuel for one of two
    pumps: `sink` puts +6 on the Ox (a Wall still stops all of it), `surge` +7 on the trampler
    (6 get through whatever they block). Without blocks either plan is lethal."""
    net, marking = main1({"Ox": (OX, 1), "Rhino": (creature("Rhino", 3, 3, "trample"), 1)}, {"Wall": (WALL, 2)}, 6)
    for name, kind, amount in (("sink", "Ox", 6), ("surge", "Rhino", 7)):
        net.add(Transition(name, "activate", "me", card=name.title(), label=name,
                           inputs=[("fuel:me", const(1))], reads=[(sorcery_window("me"), const(1))],
                           outputs=[(f"boostEot:me:{kind}", const(amount))]))
    marking["fuel:me"] = 1
    return ATTACK_ORDERS[order](AndOrSearch(net, "me")), marking


def test_guaranteed_damage_is_the_share_of_life_an_all_out_attack_takes() -> None:
    search, marking = two_plans("guaranteed-damage")
    assert search.attack_value(marking) == 0.0  # each Wall stops one attacker
    after = {name: search.net.settle(search.net.fire(marking, name)) for name in ("sink", "surge")}
    assert search.attack_value(after["sink"]) == 0.0
    assert search.attack_value(after["surge"]) == 1.0  # 6 of 6: capped at 1
    search.net.transitions["surge"].outputs[0] = ("boostEot:me:Rhino", const(4))
    search._attack_values.clear()
    assert search.attack_value(search.net.settle(search.net.fire(marking, "surge"))) == 0.5  # 3 of 6


def test_the_winning_plan_is_tried_before_the_mana_sink() -> None:
    tried = {}
    for order in ("relaxed", "guaranteed-damage"):
        search, marking = two_plans(order)
        result = search.prove(marking, max_nodes=3000, max_seconds=60)
        assert result.status == "proven" and result.verified and moves(result)[0] == "surge"
        children = {steps[0].transition: child for steps, child in result.root.children or []}
        tried[order] = (children["sink"].children is not None, result.nodes)
    # the relaxed h cannot tell the plans apart (no block in its world) and goes down the sink
    # first; with the bound the sink is never expanded
    assert tried["relaxed"][0] and not tried["guaranteed-damage"][0]
    assert tried["guaranteed-damage"][1] < tried["relaxed"][1]


def test_the_first_proof_number_is_h_discounted_never_under_one() -> None:
    search, marking = two_plans("guaranteed-damage")
    plain, _ = two_plans("relaxed")
    result = search.prove(marking, max_nodes=4, max_seconds=60)
    other = plain.prove(marking, max_nodes=4, max_seconds=60)
    sink = next(child for steps, child in result.root.children or [] if steps[0].transition == "sink")
    same = next(child for steps, child in other.root.children or [] if steps[0].transition == "sink")
    assert sink.evaluated and sink.pn == sink.h_me == same.h_me  # nothing through: h as it is
    surge = next(child for steps, child in result.root.children or [] if steps[0].transition == "surge")
    assert surge.pn == 1.0 and (surge.h_me or 0) > 1


# -- a proof against the strongest blocks ---------------------------------------------------------


def false_proof(**settings: Any) -> tuple[AndOrSearch, dict[str, float]]:
    """A 7/7 trampler into two Bears and a 0/4 Wall, the opponent at 3. The search takes the
    natural blocks only (`max_block_sets` 2: one blocker each): against them 3 or more always get
    through, a proof. All three on the trampler stop everything."""
    net, marking = main1({"Rhino": (RHINO, 1)}, DEFENCE, 3)
    search = AndOrSearch(net, "me")
    search.max_block_sets = 2
    for name, value in settings.items():
        setattr(search, name, value)
    return search, marking


TRIPLE = {"block:me:Rhino:opponent:Bear", "block:me:Rhino:opponent:Bear#help", "block:me:Rhino:opponent:Wall#help",
          "block:me:Rhino:opponent:Wall"}


def test_the_natural_blocks_alone_give_a_false_proof() -> None:
    search, marking = false_proof(verify_proofs=False)
    result = search.prove(marking, max_nodes=3000, max_seconds=60)
    assert result.status == "proven" and "attack:me:Rhino" in moves(result) and not search.sound(result.root)
    assert result.verify == {}


@pytest.mark.parametrize("block_order", ["declared", "best-first"])
def test_the_gate_rejects_it_at_the_strongest_reply(block_order: str) -> None:
    search, marking = false_proof(verify_proofs=False, proof_gate=3, block_order=block_order)
    result = search.prove(marking, max_nodes=3000, max_seconds=60)
    assert result.status != "proven" and result.line == []
    assert result.verify["gateRejected"] == 1 and result.verify["gateRanks"] == {1: 1}
    assert result.verify["gateChecked"] == 1
    assert search.gated_most_proving_move(result.root) is None  # nothing left to play as "closest to a proof"
    # the reply that beat it is in the tree: every blocker on the trampler
    replies = [{s.transition for s in steps} for node in search._table.values() if node.blocks_ok
               for steps, _ in node.children or []]
    assert any(reply and reply <= TRIPLE and len(reply) == 3 for reply in replies)


def test_the_gate_holds_a_proof_found_at_the_deadline() -> None:
    # no time left for the verification: without the gate the false proof is what `prove` reports
    search, marking = false_proof(proof_gate=0)
    search.verify_passes = 0
    assert search.prove(marking, max_nodes=3000, max_seconds=60).status == "proven"
    search, marking = false_proof(proof_gate=3)
    search.verify_passes = 0
    result = search.prove(marking, max_nodes=3000, max_seconds=60)
    assert result.status != "proven" and result.verify["gateRanks"] == {1: 1}


def test_the_gate_at_the_commit_does_not_play_the_first_move_of_a_rejected_proof() -> None:
    search, marking = false_proof(verify_proofs=False)
    result = search.prove(marking, max_nodes=3000, max_seconds=60)
    root = result.root
    assert root is not None and root.proven
    first = search.most_proving_move(root)
    assert first is not None and first[1].proven  # the false proof's first move, as the agent would play it
    search.proof_gate = 3
    assert search.gated_most_proving_move(root) is None
    assert not root.proven and not first[1].proven  # back to unproven: the search has the reply to answer
    assert search.gate_counts() == {"gateChecked": 1, "gateRejected": 1, "gateRanks": {1: 1}}
    assert search.prove(marking, max_nodes=3000, max_seconds=60, resume=True).status != "proven"


def test_a_true_proof_passes_the_gate() -> None:
    # at 3 life a trampler only one creature may block wins whatever they do
    net, marking = main1({"Loner": (LONER, 1)}, DEFENCE, 3)
    search = AndOrSearch(net, "me")
    search.max_block_sets, search.proof_gate = 1, 3
    result = search.prove(marking, max_nodes=3000, max_seconds=60)
    assert result.status == "proven" and result.verified is True
    assert result.verify["gateRejected"] == 0 and result.verify["gateChecked"] >= 1
    move = search.gated_most_proving_move(result.root)
    assert move is not None and move[1].proven


@pytest.mark.parametrize("block_order", ["declared", "best-first"])
def test_the_verification_meets_the_strongest_reply_first(block_order: str) -> None:
    results = {}
    for order in ("walk", "strongest"):
        search, marking = false_proof(reply_order=order, block_order=block_order)
        search.verify_block_sets = 2  # past it the declarations are walked in chunks
        results[order] = search.prove(marking, max_nodes=3000, max_seconds=60)
    assert results["walk"].status == results["strongest"].status != "proven"  # an order: the verdict is the same
    assert results["strongest"].verify["added"] >= 1 and results["strongest"].verify["walked"] == 0
    assert results["strongest"].verify["passes"] <= results["walk"].verify["passes"]


def test_no_declaration_is_dropped_by_the_order() -> None:
    # a true proof under `strongest`: verified only once the walk met every declaration
    net, marking = main1({"Loner": (LONER, 1)}, DEFENCE, 3)
    walked = {}
    for order in ("walk", "strongest"):
        search = REPLY_ORDERS[order](AndOrSearch(net, "me"))
        search.max_block_sets, search.verify_block_sets = 1, 1
        result = search.prove(marking, max_nodes=3000, max_seconds=60)
        assert result.status == "proven" and result.verified is True
        walked[order] = result.verify["walked"]
    assert walked["strongest"] == walked["walk"] > 0


# -- the switches ---------------------------------------------------------------------------------


def test_everything_is_off_by_default_and_the_environment_turns_it_on(monkeypatch: pytest.MonkeyPatch) -> None:
    net, _ = main1({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, 20)
    for name in ("DEEPDECK_ATTACK_ORDER", "DEEPDECK_REPLY_ORDER", "DEEPDECK_PROOF_GATE"):
        monkeypatch.delenv(name, raising=False)
    search = AndOrSearch(net, "me")
    assert (search.attack_order, search.reply_order, search.proof_gate) == ("relaxed", "walk", 0)
    monkeypatch.setenv("DEEPDECK_ATTACK_ORDER", "guaranteed-damage")
    monkeypatch.setenv("DEEPDECK_REPLY_ORDER", "strongest")
    monkeypatch.setenv("DEEPDECK_PROOF_GATE", "2")
    search = AndOrSearch(net, "me")
    assert (search.attack_order, search.reply_order, search.proof_gate) == ("guaranteed-damage", "strongest", 2)
    monkeypatch.setenv("DEEPDECK_ATTACK_ORDER", "no such order")
    monkeypatch.setenv("DEEPDECK_REPLY_ORDER", "")
    monkeypatch.setenv("DEEPDECK_PROOF_GATE", "on")
    search = AndOrSearch(net, "me")
    assert (search.attack_order, search.reply_order, search.proof_gate) == ("relaxed", "walk", 3)


def test_the_registries_set_the_switches() -> None:
    net, _ = main1({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, 20)
    search = all_on(BLOCK_ORDERS["best-first"](AndOrSearch(net, "me")))
    assert (search.attack_order, search.reply_order, search.proof_gate) == ("guaranteed-damage", "strongest", 3)
    assert PROOF_GATES["top-k"](search, k=5).proof_gate == 5
    assert REPLY_ORDERS["strongest"](search, count=2).strongest_replies == 2
    PROOF_GATES["none"](REPLY_ORDERS["walk"](ATTACK_ORDERS["relaxed"](search)))
    assert (search.attack_order, search.reply_order, search.proof_gate) == ("relaxed", "walk", 0)


def test_what_goes_to_a_worker_survives_pickling() -> None:
    search, marking = false_proof(verify_proofs=False, proof_gate=3, attack_order="guaranteed-damage",
                                  reply_order="strongest")
    job = {"attack_order": search.attack_order, "reply_order": search.reply_order, "proof_gate": search.proof_gate}
    assert pickle.loads(pickle.dumps(job)) == job
    verify = search.prove(marking, max_nodes=3000, max_seconds=60).verify
    assert pickle.loads(pickle.dumps(verify)) == verify and verify["gateRejected"] == 1


# -- the agent ------------------------------------------------------------------------------------


def test_the_agent_sets_the_switches_and_counts_the_gate() -> None:
    agent = AdversarialPlannerAgent(Stub(), first_pns_ms=20000, pns_ms=20000, carry_tree=True, play_most_proving=True,
                                   attack_order="guaranteed-damage", reply_order="strongest", proof_gate=3)
    agent.use_deck([{**RHINO, "quantity": 1}])
    mine = [card("r1", RHINO, ME)]
    theirs = [card("b1", BEAR, THEM), card("b2", BEAR, THEM), card("w1", WALL, THEM)]
    raw = {"turnNumber": 3, "step": "declareAttackers", "activePlayer": 0, "combat": {"attackers": []},
           "players": [{"id": ME, "life": 20, "library": [], "hand": [], "battlefield": mine, "graveyard": [],
                        "landPlaysRemaining": 0},
                       {"id": THEM, "life": 3, "libraryCount": 40, "handCount": 0, "battlefield": theirs,
                        "graveyard": []}]}
    options = [FINISH, attack("r1", "Rhino")]
    decision = Decision("d", ME, {"id": "d", "kind": "attackers", "options": options, "playerId": ME}, Game(raw, ME))
    search = agent._searcher(decision)[1]
    search.max_block_sets = 2  # the natural blocks only, as on a board with many blockers
    response = asyncio.run(agent.make_decision(decision))
    assert (search.attack_order, search.reply_order, search.proof_gate) == ("guaranteed-damage", "strongest", 3)
    assert agent.counters["gate.rejected"] == 1 and agent.counters["gate.rank.1"] == 1
    assert agent.counters["gate.checked"] == 1 and agent.counters["pns.proven"] == 0
    assert response.action_id == "finish"  # not the false proof's attack: Playbook v2's move
