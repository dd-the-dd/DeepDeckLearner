"""Combat in the v2 Petri net: creature kinds, attacks, blocks, strikes, deaths."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.relaxed import Relaxation


def creature(name: str, power: int, toughness: int, *keywords: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness),
            "rules": [{"kind": "keywordAbility", "ability": {"kind": k}, "source": {"kind": "self"}} for k in keywords]}


def setup(mine: dict[str, tuple[dict[str, Any], int]], theirs: dict[str, tuple[dict[str, Any], int]]) -> tuple[
        Any, dict[str, float]]:
    """A net of both lists and a marking at my declare-attackers step, these creatures untapped."""
    net = build_petri_net([c for c, _ in mine.values()], [c for c, _ in theirs.values()] or [creature("X", 0, 1)])
    marking = initial_marking(net, active="me", step="declareAttackers")
    for side, board in (("me", mine), ("opponent", theirs)):
        for name, (_, count) in board.items():
            marking[f"bf:{side}:{name}"] = count
            marking[f"creatures:{side}"] = marking.get(f"creatures:{side}", 0) + count
    marking["attacks:me"] = marking.get("creatures:me", 0)
    return net, marking


def to_step(net: Any, marking: dict[str, float], step: str, player: str = "me") -> dict[str, float]:
    for _ in range(200):
        marking = net.settle(marking)
        if marking.get(f"phase:{player}:{step}"):
            return marking
        marking = net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "pass"))
    raise AssertionError(step)


def fight(net: Any, marking: dict[str, float], attacker: str, blockers: str | None) -> dict[str, float]:
    """Attack with one `attacker`, block it with `blockers` (or not), play both damage steps."""
    marking = net.fire(marking, f"attack:me:{attacker}")
    marking = to_step(net, marking, "declareBlockers")
    if blockers:
        marking = net.fire(marking, f"block:me:{attacker}:opponent:{blockers}")
    for step in ("firstStrikeDamage", "combatDamage"):
        # damage is urgent: settling deals all of a step's damage, then the deaths
        marking = net.settle(to_step(net, marking, step))
    return marking


def test_flying_needs_flying_or_reach_to_block() -> None:
    net, _ = setup({"Bird": (creature("Bird", 2, 2, "flying"), 1)},
                   {"Bear": (creature("Bear", 2, 2), 1), "Spider": (creature("Spider", 1, 3, "reach"), 1),
                    "Drake": (creature("Drake", 2, 2, "flying"), 1)})
    assert "block:me:Bird:opponent:Bear" not in net.transitions
    assert "block:me:Bird:opponent:Spider" in net.transitions
    assert "block:me:Bird:opponent:Drake" in net.transitions


def test_menace_needs_two_blockers() -> None:
    brute = creature("Brute", 3, 3, "menace")
    bear = creature("Bear", 2, 2)
    net, marking = setup({"Brute": (brute, 1)}, {"Bear": (bear, 1)})
    assert "block:me:Brute:opponent:Bear" not in net.transitions
    marking = to_step(net, net.fire(marking, "attack:me:Brute"), "declareBlockers")
    assert not net.enabled(marking, net.transitions["block:me:Brute:opponent:Bear+Bear"])
    marking["bf:opponent:Bear"] = 2
    marking = net.fire(marking, "block:me:Brute:opponent:Bear+Bear")
    assert marking["blocking:opponent:Bear"] == 2


def test_trample_sends_the_excess_to_the_player() -> None:
    net, marking = setup({"Wurm": (creature("Wurm", 5, 5, "trample"), 1)}, {"Bear": (creature("Bear", 2, 2), 1)})
    marking = fight(net, marking, "Wurm", "Bear")
    assert marking["lifeLost:opponent"] == 3
    assert marking["gy:opponent:Bear"] == 1 and not marking.get("blocking:opponent:Bear")
    assert marking["dmg:me:Wurm"] == 2  # the bear struck back


def test_an_unlisted_creature_dies_as_a_count_only() -> None:
    net, marking = setup({"Wurm": (creature("Wurm", 5, 5), 1)}, {"Bear": (creature("Bear", 2, 2), 0)})
    marking["bf:opponent:unlisted"] = marking["creatures:opponent"] = 1
    marking = fight(net, marking, "Wurm", "unlisted")
    assert marking["gy:opponent"] == 1 and "gy:opponent:unlisted" not in net.places
    assert net.transitions["die:opponent:unlisted:blocking"].card is None


def test_deathtouch_makes_any_damage_lethal() -> None:
    net, marking = setup({"Snake": (creature("Snake", 1, 1, "deathtouch"), 1)},
                         {"Giant": (creature("Giant", 5, 5), 1)})
    marking = fight(net, marking, "Snake", "Giant")
    assert marking["gy:opponent:Giant"] == 1 and marking["gy:me:Snake"] == 1


def test_lifelink_adds_to_life_gained() -> None:
    net, marking = setup({"Cleric": (creature("Cleric", 3, 3, "lifelink"), 1)}, {})
    marking = fight(net, marking, "Cleric", None)
    assert marking["lifeLost:opponent"] == 3 and marking["lifeGained:me"] == 3


def test_first_strike_kills_before_the_blocker_strikes() -> None:
    net, marking = setup({"Knight": (creature("Knight", 2, 2, "firstStrike"), 1)},
                         {"Bear": (creature("Bear", 2, 2), 1)})
    marking = fight(net, marking, "Knight", "Bear")
    assert marking["gy:opponent:Bear"] == 1
    assert not marking.get("dmg:me:Knight") and not marking.get("gy:me:Knight")


def test_damage_wears_off_in_cleanup_and_vigilance_stays_untapped() -> None:
    net, marking = setup({"Ox": (creature("Ox", 1, 4, "vigilance"), 1), "Bull": (creature("Bull", 1, 4), 1)},
                         {"Bear": (creature("Bear", 2, 2), 2)})
    marking = net.fire(marking, "attack:me:Ox")
    marking = fight(net, marking, "Bull", None)  # both unblocked: both hit
    assert marking["lifeLost:opponent"] == 2
    marking = to_step(net, marking, "main2")
    assert marking["bf:me:Ox"] == 1 and marking["tapped:me:Bull"] == 1  # vigilance
    marking["dmg:me:Ox"] = 2
    marking = to_step(net, marking, "untap", "opponent")
    assert not marking.get("dmg:me:Ox")  # cleanup removed the damage


def test_a_swarm_of_fifty_is_one_attack_kind() -> None:
    net, marking = setup({"Goblin": (creature("Goblin", 1, 1), 50)}, {})
    assert [t for t in net.transitions if t.startswith("attack:me:")] == ["attack:me:Goblin", "attack:me:unlisted"]
    for _ in range(50):
        marking = net.fire(marking, "attack:me:Goblin")
    assert marking["atk:me:Goblin"] == 50
    result = Relaxation(net, "me").evaluate(initial_marking(net, active="me", step="declareAttackers") | {
        "bf:me:Goblin": 50, "creatures:me": 50, "attacks:me": 50})
    assert result.plan["attack:me:Goblin"] == 20  # twenty goblins are enough...
    assert result.actions == 4  # ...in one attack and one hit: attack, hit, the loss, the claim
    assert result.layers < 10


def test_h_ignores_the_opponents_potential_blockers() -> None:
    bear = creature("Bear", 2, 2)
    wall = creature("Wall", 0, 8, "reach")
    alone, open_board = setup({"Bear": (bear, 3)}, {"Wall": (wall, 0)})
    walled, guarded = setup({"Bear": (bear, 3)}, {"Wall": (wall, 5)})
    for budgets in (True, False):
        a = Relaxation(alone, "me", budgets=budgets).evaluate(open_board)
        b = Relaxation(walled, "me", budgets=budgets).evaluate(guarded)
        assert (a.h, a.hmax) == (b.h, b.hmax)


def _with_trigger(card: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    rule = {"kind": "triggeredAbility", "source": {"kind": "self"}, "event": event,
            "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1},
                         "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}
    return {**card, "rules": [*card["rules"], rule]}


def test_a_creatures_own_attack_trigger_fires_when_it_attacks() -> None:
    raider = _with_trigger(creature("Raider", 2, 2), {"kind": "declaredAttacker", "object": {"kind": "self"}})
    net, marking = setup({"Raider": (raider, 1), "Bear": (creature("Bear", 2, 2), 1)}, {})
    assert net.fire(marking, "attack:me:Bear").get("trig:me:Raider:0", 0) == 0  # another attacker: no trigger
    assert net.fire(marking, "attack:me:Raider")["trig:me:Raider:0"] == 1


def test_combat_damage_to_a_player_triggers_once_per_hit() -> None:
    event = {"kind": "combatDamageToPlayer", "source": {"kind": "self"}}
    thief = _with_trigger(creature("Thief", 2, 2), event)
    net, marking = setup({"Thief": (thief, 1)}, {"Wall": (creature("Wall", 0, 4), 1)})
    assert fight(net, marking, "Thief", None)["lifeGained:me"] == 1  # the trigger resolved on its own
    assert fight(net, marking, "Thief", "Wall").get("lifeGained:me", 0) == 0  # blocked: no damage to the player
    striker = _with_trigger(creature("Striker", 2, 2, "doubleStrike"), event)
    net, marking = setup({"Striker": (striker, 1)}, {})
    assert fight(net, marking, "Striker", None)["lifeGained:me"] == 2  # one per combat damage step
    trampler = _with_trigger(creature("Trampler", 6, 6, "trample"), event)
    net, marking = setup({"Trampler": (trampler, 1)}, {"Wall": (creature("Wall", 0, 4), 1)})
    assert fight(net, marking, "Trampler", "Wall")["lifeGained:me"] == 1
