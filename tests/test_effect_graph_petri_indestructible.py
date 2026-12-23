"""An indestructible permanent is not destroyed, by an effect or by lethal damage (CR 702.12b). What
keeps a permanent from being destroyed and is not read is flagged. Read from hand-built Engine IR."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from deepdeck_examples.effect_graph.block_answers import BlockAnswers
from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
EACH = {"kind": "eachPermanent", "where": CREATURE}
TARGET = {"kind": "chosenTarget", "id": "target"}
UNTIL_EOT = {"kind": "untilEndOfCurrentTurn"}
FLAG = "approxIndestructible"


def _integer(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _keyword(name: str, **more: Any) -> dict[str, Any]:
    return {"kind": "keywordAbility", "source": SELF, "ability": {"kind": name, **more}}


def _creature(name: str, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "types": ["Creature"], "manaCost": "{1}{G}", "power": "2",
            "toughness": "2", "rules": list(rules)}


def _spell(name: str, *effects: dict[str, Any], targets: bool = False) -> dict[str, Any]:
    chosen = {"declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": CREATURE}}]}} if targets else {}
    return {"name": name, "typeLine": "Instant", "types": ["Instant"], "manaCost": "{W}",
            "rules": [{"kind": "spellAbility", "source": SELF, "effects": list(effects), **chosen}]}


def _grant(target: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "grantKeyword", "keyword": "indestructible", "object": target, "duration": UNTIL_EOT}


BEAR = _creature("Bear")
RELIC = _creature("Relic", _keyword("indestructible"))
VENOM = _creature("Venom", _keyword("deathtouch"))
BLIGHT = _creature("Blight", _keyword("infect"))
LORD = _creature("Lord", {"kind": "staticAbility", "source": SELF, "modifiers": [
    {"kind": "grantKeyword", "keyword": "indestructible",
     "objects": {"kind": "permanents", "controller": YOU, "where": CREATURE, "excludeSource": True}}]})
SMITE = _spell("Smite", {"kind": "destroyPermanent", "permanent": TARGET}, targets=True)
BANISH = _spell("Banish", {"kind": "exilePermanent", "permanent": TARGET}, targets=True)
BOLT = _spell("Bolt", {"kind": "dealDamage", "amount": _integer(3), "recipient": TARGET}, targets=True)
WITHER = _spell("Wither", {"kind": "modifyPowerToughness", "object": TARGET, "power": _integer(-2),
                           "toughness": _integer(-2), "duration": UNTIL_EOT}, targets=True)
BURN = _spell("Burn", {"kind": "dealDamage", "amount": _integer(3), "recipient": EACH})
GUARD = _spell("Guard", _grant(TARGET), targets=True)
RALLY = _spell("Rally", _grant({**EACH, "player": YOU}))
SHELL = {"name": "Shell", "typeLine": "Enchantment — Aura", "manaCost": "{W}", "rules": [
    _keyword("enchant", where=CREATURE), {"kind": "staticAbility", "source": SELF, "modifiers": [
        {"kind": "grantKeyword", "keyword": "indestructible",
         "objects": {"kind": "attachedPermanent", "attachment": SELF}}]}]}


def _board(net: Any, step: str = "main1", **places: int) -> dict[str, float]:
    marking = initial_marking(net, active="me", step=step)
    for side in ("me", "opponent"):
        marking[f"mana:{side}"] = marking[f"mana:{side}:W"] = 1
        marking[f"perms:{side}"] = marking[f"creatures:{side}"] = 0
    for place, n in places.items():
        zone, side, *_ = place.split("__")
        marking[place.replace("__", ":")] = n
        if zone in {"bf", "blocking", "tapped"}:
            marking[f"perms:{side}"] += n
            marking[f"creatures:{side}"] += n
        elif zone == "hand":
            marking[f"hand:{side}"] = marking.get(f"hand:{side}", 0) + n
    return marking


def _outcomes(net: Any, marking: dict[str, float], side: str, card: str, target: str) -> list[dict[str, float]]:
    """The positions after each cast of `card` on `target` that may be made there."""
    return [net.settle(net.fire(marking, t.id)) for t in net.transitions.values()
            if t.kind == "cast" and t.side == side and t.card == card and net.enabled(marking, t)
            and (t.provenance.get("target") == target or t.provenance.get("kind") == target)]


@pytest.mark.parametrize("caster", ["me", "opponent"])
@pytest.mark.parametrize(("spell", "survives"), [(SMITE, True), (BOLT, True), (BANISH, False), (WITHER, False)],
                         ids=lambda x: x["name"] if isinstance(x, dict) else str(x))
def test_a_spell_on_an_indestructible_creature(spell: dict[str, Any], survives: bool, caster: str) -> None:
    holder = "opponent" if caster == "me" else "me"
    decks = {caster: [spell] * 10 + [BEAR] * 10, holder: [RELIC] * 10 + [BEAR] * 10}
    net = build_petri_net(decks["me"], decks["opponent"])
    for target, stays in (("Relic", survives), ("Bear", False)):
        board = _board(net, **{f"bf__{holder}__{target}": 1, f"hand__{caster}__{spell['name']}": 1})
        found = _outcomes(net, board, caster, spell["name"], target)
        assert found
        for after in found:
            assert after.get(f"bf:{holder}:{target}", 0) == after.get(f"perms:{holder}", 0) == stays
            assert not any(v for p, v in after.items() if p.startswith("approx"))


def test_damage_to_each_leaves_it() -> None:
    net = build_petri_net([BURN] * 20, [RELIC] * 10 + [BEAR] * 10)
    board = _board(net, bf__opponent__Relic=2, bf__opponent__Bear=2, hand__me__Burn=1)
    after = net.settle(net.fire(board, "cast:me:Burn"))
    assert after["bf:opponent:Relic"] == 2 and after["gy:opponent:Bear"] == 2 and not after.get("swept:opponent:Relic")


@pytest.mark.parametrize(("attacker", "dies"), [(BEAR, False), (VENOM, False), (BLIGHT, True)],
                         ids=lambda x: x["name"] if isinstance(x, dict) else str(x))
def test_in_combat_only_minus_counters_kill_it(attacker: dict[str, Any], dies: bool) -> None:
    net = build_petri_net([attacker] * 20, [RELIC] * 20)
    name = attacker["name"]
    marking = _board(net, "declareBlockers", bf__opponent__Relic=1)
    marking.update({f"atk:me:{name}": 1, "perms:me": 1, "creatures:me": 1})
    marking = net.settle(net.fire(marking, f"block:me:{name}:opponent:Relic"))
    for step in ("declareBlockers", "combatDamage", "endCombat"):
        marking = net.settle(net.fire(marking, f"pass:me:{step}"))
    assert marking.get("bf:opponent:Relic", 0) == (not dies) and marking.get("gy:opponent:Relic", 0) == dies
    assert marking["gy:me"] == 1  # the attacker, a 2/2, died of it


def test_it_gains_it_until_end_of_turn() -> None:
    net = build_petri_net([GUARD] * 5 + [RALLY] * 5 + [BEAR] * 10, [BURN] * 20)
    for card, bears in (("Guard", 1), ("Rally", 2)):
        board = _board(net, **{"bf__me__Bear": 2, f"hand__me__{card}": 1, "hand__opponent__Burn": 1})
        t = "cast:me:Rally" if card == "Rally" else next(
            t.id for t in net.transitions.values() if t.card == "Guard" and t.provenance.get("kind") == "Bear"
            and net.enabled(board, t))
        given = net.settle(net.fire(board, t))
        assert given["bf:me:Bear+indestructible"] == bears
        after = net.settle(net.fire(given, "cast:opponent:Burn"))
        assert after["creatures:me"] == bears and after.get("gy:me:Bear", 0) == 2 - bears


def test_an_aura_gives_it() -> None:
    net = build_petri_net([SMITE] * 20, [SHELL] * 5 + [BEAR] * 10)
    worn = next(kind for (q, kind), info in net.kinds.items() if q == "opponent" and "indestructible" in info["keywords"])
    board = _board(net, **{f"bf__opponent__{worn}": 1, "hand__me__Smite": 1})
    assert [a[f"bf:opponent:{worn}"] for a in _outcomes(net, board, "me", "Smite", worn)] == [1]


def test_a_static_on_others_is_flagged_while_its_source_is_in_play() -> None:
    net = build_petri_net([SMITE] * 20, [LORD] * 10 + [BEAR] * 10)
    for lord in (0, 1):
        board = _board(net, bf__opponent__Bear=1, bf__opponent__Lord=lord, hand__me__Smite=1)
        found = _outcomes(net, board, "me", "Smite", "Bear")
        assert found and all(after.get(FLAG, 0) == lord for after in found)


def test_what_the_opponent_does_unread_is_flagged() -> None:
    counter = _spell("Bubble", {"kind": "putCounters", "counter": "shield", "count": _integer(1), "permanent": TARGET},
                     targets=True)
    net = build_petri_net([BEAR] * 20, [GUARD] * 5 + [counter] * 5 + [BEAR] * 10)
    assert all(any(p == FLAG for p, _ in t.outputs) for t in net.transitions.values()
               if t.kind == "cast" and t.side == "opponent" and t.card == "Bubble")
    # on its blocker: a block is kept by kind
    fighting = _board(net, "declareBlockers", blocking__opponent__Bear=1, hand__opponent__Guard=1)
    assert [a.get(FLAG) for a in _outcomes(net, fighting, "opponent", "Guard", "Bear")] == [1]
    resting = _board(net, bf__opponent__Bear=1, hand__opponent__Guard=1)
    assert [a.get(FLAG, 0) for a in _outcomes(net, resting, "opponent", "Guard", "Bear")] == [0]


def test_what_the_engine_shows_and_the_kind_has_not_is_flagged() -> None:
    net = build_petri_net([SMITE] * 20, [BEAR] * 10 + [RELIC] * 10)

    def flag(card: dict[str, Any], keywords: list[str], **counters: int) -> float:
        shown = {"definition": card, "instanceId": "it", "tapped": False, "counters": counters}
        me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [], "battlefield": []}
        observation = {"players": [me, {**me, "id": "p2", "battlefield": [shown]}], "activePlayer": 0,
                       "step": "precombatMain", "turnNumber": 3,
                       "calculatedStats": {"it": {"currentPower": 2, "currentToughness": 2, "keywords": keywords}}}
        return marking_from_decision(net, {"playerId": "p1", "observation": observation}).get(FLAG, 0)

    assert flag(BEAR, []) == 0 and flag(RELIC, ["indestructible"]) == 0
    assert flag(BEAR, ["indestructible"]) == 1 and flag(BEAR, [], shield=1) == 1


def test_a_block_by_or_of_it_is_no_trade() -> None:
    net = build_petri_net([BEAR] * 10 + [RELIC] * 10, [BEAR] * 10 + [RELIC] * 10)
    trade = {(a, b): BlockAnswers._block_trade(SimpleNamespace(net=net), net.transitions[f"block:me:{a}:opponent:{b}"])  # type: ignore[arg-type]
             for a in ("Bear", "Relic") for b in ("Bear", "Relic")}
    assert trade == {("Bear", "Bear"): 1, ("Bear", "Relic"): 2, ("Relic", "Bear"): 0, ("Relic", "Relic"): 1}


def test_a_creature_that_cant_be_regenerated_dies() -> None:
    mend = _spell("Mend", {"kind": "installRegenerationShield", "object": TARGET, "duration": UNTIL_EOT}, targets=True)
    rout = _spell("Rout", {"kind": "destroyPermanent", "permanent": TARGET, "cannotRegenerate": True}, targets=True)
    net = build_petri_net([mend] * 10 + [BEAR] * 10, [rout] * 10 + [SMITE] * 10)
    for card, dies in (("Rout", 1), ("Smite", 0)):
        board = _board(net, **{"bf__me__Bear": 1, "shield__me__Bear": 1, f"hand__opponent__{card}": 1})
        found = _outcomes(net, board, "opponent", card, "Bear")
        assert found and all(after.get("gy:me:Bear", 0) == dies for after in found)


HUSK = _creature("Husk", {  # sacrifice another creature: this gains indestructible until end of turn
    "kind": "activatedAbility", "source": SELF,
    "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "food"}}],
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"id": "food", "kind": "chooseObjects", "quantity": {"kind": "exactly", "value": _integer(1)},
         "candidates": {"kind": "permanents", "excludeSource": True, "controller": YOU, "where": CREATURE}}]},
    "effects": [_grant(SELF)]})


@pytest.mark.parametrize("side", ["me", "opponent"])
def test_a_creature_that_gives_it_to_itself(side: str) -> None:
    decks = {side: [HUSK] * 10 + [BEAR] * 10, "opponent" if side == "me" else "me": [BEAR] * 20}
    net = build_petri_net(decks["me"], decks["opponent"])

    def fed(place: str) -> list[dict[str, float]]:
        board = _board(net, **{f"bf__{side}__Bear": 1})
        board.update({place: 1, f"perms:{side}": 2, f"creatures:{side}": 2})
        return [net.settle(net.fire(board, t.id)) for t in net.transitions.values()
                if t.kind == "activate" and t.card == "Husk" and net.enabled(board, t)]

    for zone in ("bf", "tapped", "new"):
        assert [after[f"{zone}:{side}:Husk+indestructible"] for after in fed(f"{zone}:{side}:Husk")] == [1]
    for zone in ("atk", "blocking"):  # it keeps its kind in combat: theirs may live where the net has it die
        after, = fed(f"{zone}:{side}:Husk")
        assert after[f"{zone}:{side}:Husk"] == 1 and after.get(FLAG, 0) == (side == "opponent")
        after, = fed(f"{zone}:{side}:Husk+indestructible")
        assert after[f"{zone}:{side}:Husk+indestructible"] == 1 and not after.get(FLAG)
