"""A card a permanent exiled until it leaves, which its controller may cast while it stays in exile:
at its normal timing, for its cost paid with mana of any type, under the caster's control and still
its owner's. Invented cards, hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def _enters(where: dict[str, Any], *effects: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
            "declaration": {"kind": "castingDeclaration", "decisions": [
                {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                 "candidates": {"kind": "permanents", "excludeSource": True, "where": where}}]},
            "effects": list(effects)}


def _keeper(**changed: Any) -> dict[str, Any]:
    """When it enters, exile target creature until it leaves; you may cast that card meanwhile."""
    action = {"kind": "cast", "card": {"kind": "boundObject", "id": "exiled"}, "normalCostsApply": True,
              "normalTimingApplies": True, "spendManaAsAnyType": True, **changed}
    return {"name": "Keeper", "typeLine": "Enchantment", "manaCost": "{W}", "rules": [_enters(
        CREATURE,
        {"kind": "exilePermanent", "bind": "exiled", "until": {"kind": "sourceLeavesBattlefield"},
         "permanent": {"kind": "chosenTarget", "id": "target"}},
        {"kind": "grantPermission", "action": action, "duration": {"kind": "whileInExile"}, "player": YOU})]}


WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
SLAY: dict[str, Any] = {"name": "Slay", "typeLine": "Instant", "manaCost": "{B}", "rules": [{
    "kind": "spellAbility", "source": SELF, "declaration": _enters(CREATURE)["declaration"],
    "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "target"}}]}]}
HUNTER: dict[str, Any] = {  # flash; when it enters, destroy target attacking creature
    "name": "Hunter", "typeLine": "Creature — Scout", "manaCost": "{1}{G}{G}", "power": "1", "toughness": "1",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "flash"}},
              _enters({"kind": "and", "operands": [CREATURE, {"kind": "isAttacking"}]},
                      {"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "target"}})]}


def _casts(net: Any, side: str, card: str) -> list[Any]:
    return [t for t in net.transitions.values() if t.kind == "cast" and t.side == side and t.card == card
            and t.provenance.get("fromExile")]


def _held(net: Any, side: str, owner: str, card: str, *, step: str, active: str) -> dict[str, float]:
    marking = initial_marking(net, active=active, step=step)
    marking.update({f"held:{side}:Keeper:{owner}:{card}": 1, f"exile:{owner}": 1, f"bf:{side}:Keeper": 1,
                    f"perms:{side}": 1, f"mana:{side}": 3, f"mana:{side}:W": 3})
    return marking


@pytest.mark.parametrize("side", ["me", "opponent"])
def test_the_exiled_creature_is_cast_under_its_casters_control(side: str) -> None:
    owner = "opponent" if side == "me" else "me"
    decks = ([_keeper()] * 8, [WOLF] * 8 + [SLAY] * 4)
    net = build_petri_net(*(decks if side == "me" else decks[::-1]))
    marking = _held(net, side, owner, "Wolf", step="main1", active=side)
    cast = next(t for t in _casts(net, side, "Wolf") if net.enabled(marking, t))  # white mana pays the green
    after = net.settle(net.fire(marking, cast))
    assert not after.get(f"held:{side}:Keeper:{owner}:Wolf") and not after.get(f"exile:{owner}")
    assert after[f"new:{side}:stolen:Wolf"] == 1 and after[f"creatures:{side}"] == 1
    assert not after.get(f"new:{side}:Wolf") and after[f"mana:{side}"] == 1
    # the source leaves: the card, cast since, does not come back
    left = net.settle({**after, f"bf:{side}:Keeper": 0})
    assert not left.get(f"creatures:{owner}")
    # it dies: to its owner's graveyard
    deaths = [t for t in net.transitions.values() if t.kind == "cast" and t.card == "Slay" and t.side == owner
              and any(p == f"new:{side}:stolen:Wolf" for p, _ in t.inputs)]
    assert deaths
    for t in deaths:
        gained = {p for p, _ in t.outputs}
        assert {f"gy:{owner}:Wolf", f"gy:{owner}"} <= gained and not gained & {f"gy:{side}:Wolf", f"gy:{side}"}


def test_a_borrowed_creature_sacrificed_as_a_cost_goes_to_its_owners_graveyard() -> None:
    watcher = {"name": "Watcher", "typeLine": "Enchantment", "manaCost": "{1}", "rules": [{
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "where": CREATURE},
        "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": YOU}]}]}
    feast = {"name": "Feast", "typeLine": "Instant", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "gainLife", "amount": {"kind": "integer", "value": 3}, "player": YOU}],
        "declaration": {"kind": "castingDeclaration", "additionalCosts": [
            {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost"}}], "decisions": [
                {"kind": "chooseObjects", "id": "cost", "minimum": 1, "maximum": 1,
                 "candidates": {"kind": "permanents", "controller": YOU, "where": CREATURE}}]}}]}
    for others in ([], [watcher] * 4):  # done at once, then waiting for the trigger its cost sets off
        net = build_petri_net([*[_keeper()] * 8, *[feast] * 4, *others], [WOLF] * 8)
        gone = [t for t in net.transitions.values() if t.kind == "cast" and t.card == "Feast"
                and any(":stolen:Wolf" in p for p, _ in t.inputs)]
        assert gone and any(t.id.endswith("~cast") for t in gone) is bool(others)
        for t in gone:
            filled = {p for p, _ in t.outputs}
            assert {"gy:opponent:Wolf", "gy:opponent"} <= filled and "gy:me:Wolf" not in filled


class _Stub(Agent):
    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


def test_the_agent_casts_the_copy_the_plan_casts() -> None:
    """One Wolf of theirs in exile under my Keeper, one in my hand: the Engine lists a cast of each, told
    apart by `castSourceZone`."""
    net = build_petri_net([_keeper()] * 4 + [WOLF] * 4, [WOLF] * 8)
    options = [{"id": f"cast:{card}:0", "kind": "castSpell", "playerId": "seat-1", "cardInstanceId": card,
                "label": "Cast Wolf", "decisions": {"castSourceZone": zone, "manaPayment": {}}}
               for card, zone in (("theirs", "exile"), ("mine", "hand"))]

    def zones(card: str, zone: str, definition: dict[str, Any], seat: str) -> dict[str, Any]:
        return {zone: [{"instanceId": card, "owner": seat, "controller": seat, "definition": definition}]}

    empty: dict[str, Any] = {"life": 20, "library": [], "hand": [], "battlefield": [], "graveyard": [], "exile": []}
    exiled = [move.id for move in _casts(net, "me", "Wolf")]
    held = [t.id for t in net.transitions.values() if t.kind == "cast" and t.side == "me" and t.card == "Wolf"
            and not t.provenance.get("fromExile")]
    assert exiled and held
    for order in (options, options[::-1]):
        game = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [], "players": [
            {**empty, "id": "seat-1", **zones("mine", "hand", WOLF, "seat-1"),
             **zones("keeper", "battlefield", _keeper(), "seat-1")},
            {**empty, "id": "seat-2", **zones("theirs", "exile", WOLF, "seat-2")}]}
        decision = Decision("d", "seat-1", {"id": "d", "kind": "priority", "options": order, "playerId": "seat-1"},
                            Game(game, "seat-1"))
        agent = AdversarialPlannerAgent(_Stub())
        for moves, wanted in ((exiled, "cast:theirs:0"), (held, "cast:mine:0")):
            for move in moves:
                assert [a.id for a in agent._matching(decision, net, Step(move))] == [wanted], move


def test_a_creature_is_not_cast_on_the_other_players_turn() -> None:
    net = build_petri_net([_keeper()] * 8, [WOLF] * 8)
    marking = _held(net, "me", "opponent", "Wolf", step="main1", active="opponent")
    assert not any(net.enabled(marking, t) for t in _casts(net, "me", "Wolf"))


def test_its_own_colours_are_needed_when_the_permission_says_nothing_of_mana() -> None:
    net = build_petri_net([_keeper(spendManaAsAnyType=False)] * 8, [WOLF] * 8)
    marking = _held(net, "me", "opponent", "Wolf", step="main1", active="me")
    assert _casts(net, "me", "Wolf") and not any(net.enabled(marking, t) for t in _casts(net, "me", "Wolf"))


def test_no_cast_without_the_permission() -> None:
    net = build_petri_net([_keeper(normalCostsApply=False)] * 8, [WOLF] * 8)
    assert not _casts(net, "me", "Wolf")


@pytest.mark.parametrize("owner", ["me", "opponent"])
def test_the_opponent_casts_it_in_combat_and_its_enter_trigger_takes_my_attacker(owner: str) -> None:
    decks = {"me": [WOLF] * 8, "opponent": [_keeper()] * 8}
    decks[owner] = [*decks[owner], *[HUNTER] * 4]
    net = build_petri_net(decks["me"], decks["opponent"])
    marking = _held(net, "opponent", owner, "Hunter", step="declareAttackers", active="me")
    marking.update({"atk:me:Wolf": 1, "creatures:me": 1, "perms:me": 1})
    answers = [t for t in _casts(net, "opponent", "Hunter") if net.enabled(marking, t)]
    assert answers
    taken = [m for m in (net.settle(net.fire(marking, t)) for t in answers) if not m.get("atk:me:Wolf")]
    assert taken and taken[0]["gy:me:Wolf"] == 1 and taken[0]["creatures:opponent"] == 1
    assert taken[0].get(f"new:opponent:{'stolen:' if owner == 'me' else ''}Hunter") == 1
