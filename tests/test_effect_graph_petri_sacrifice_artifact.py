"""A cost that sacrifices an artifact of its controller's takes one: no artifact, no activation;
read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ROCK: dict[str, Any] = {"name": "Rock", "typeLine": "Artifact", "types": ["Artifact"], "manaCost": "{1}", "rules": []}
LAND: dict[str, Any] = {"name": "Field", "typeLine": "Land", "types": ["Land"], "manaCost": "", "rules": []}
EATER: dict[str, Any] = {  # sacrifice an artifact: this creature gets +2/+2 until end of turn
    "name": "Eater", "typeLine": "Creature — Gremlin", "types": ["Creature"], "manaCost": "{1}{R}",
    "power": "1", "toughness": "3",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost0"}}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseObjects", "id": "cost0", "quantity": {"kind": "exactly",
                                                                        "value": {"kind": "integer", "value": 1}},
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Artifact"},
                                   "controller": {"kind": "controllerOf", "object": SELF}}}]},
               "effects": [{"kind": "modifyPowerToughness", "object": SELF, "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}]}],
}


def test_sacrificing_an_artifact_takes_one_and_stops_when_none_is_left() -> None:
    net = build_petri_net([EATER] * 8 + [ROCK] * 6 + [LAND] * 6, [LAND] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Eater": 1, "bf:me:Rock": 1, "bf:me:Field": 3, "creatures:me": 1, "artifacts:me": 1,
                    "lands:me": 3, "perms:me": 5})
    ready = [t for t in net.enabled_transitions(marking) if t.card == "Eater" and t.kind == "activate"]
    assert ready and all(t.provenance.get("sacrifices") == "Rock" for t in ready)
    after = net.fire(marking, ready[0])
    assert after.get("bf:me:Rock", 0) == 0 and after["gy:me:Rock"] == 1 and after["perms:me"] == 4
    assert after.get("artifacts:me", 0) == 0 and after["bf:me:Field"] == 3
    assert not [t for t in net.enabled_transitions(after) if t.card == "Eater" and t.kind == "activate"]


GOLEM: dict[str, Any] = {"name": "Golem", "typeLine": "Artifact Creature — Golem", "types": ["Artifact", "Creature"],
                         "manaCost": "{3}", "power": "3", "toughness": "3", "rules": []}
VAULT: dict[str, Any] = {"name": "Vault", "typeLine": "Artifact Land", "types": ["Artifact", "Land"], "manaCost": "",
                         "rules": []}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "types": ["Creature"], "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}


def paid(net: Any, marking: dict[str, float], card: str) -> dict[str, dict[str, float]]:
    """What each move of `card` that sacrifices a permanent leaves, by the permanent."""
    return {str(t.provenance["sacrifices"]): net.fire(marking, t) for t in net.enabled_transitions(marking)
            if t.card == card and "sacrifices" in t.provenance}


def test_a_cost_offers_the_creatures_and_the_other_permanents_it_accepts() -> None:
    net = build_petri_net([EATER] * 8 + [ROCK, GOLEM, VAULT] * 4 + [LAND, BEAR] * 4, [LAND] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Eater": 1, "bf:me:Rock": 1, "bf:me:Golem": 1, "bf:me:Vault": 1, "bf:me:Field": 1,
                    "bf:me:Bear": 1, "creatures:me": 3, "artifacts:me": 3, "lands:me": 2, "perms:me": 6})
    after = paid(net, marking, "Eater")
    assert set(after) == {"Rock", "Golem", "Vault"}  # not the land nor the creature that are no artifacts
    assert all(m["perms:me"] == 5 for m in after.values())
    assert after["Golem"]["creatures:me"] == 2 and after["Rock"]["creatures:me"] == 3
    assert after["Vault"]["lands:me"] == 1 and after["Rock"]["lands:me"] == 2


def test_a_spells_cost_offers_them_too_and_a_creature_cost_only_creatures() -> None:
    def spell(name: str, *types: str) -> dict[str, Any]:
        where = {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": t} for t in types]}
        return {"name": name, "typeLine": "Sorcery", "types": ["Sorcery"], "manaCost": "{0}", "rules": [{
            "kind": "spellAbility", "source": SELF, "declaration": {
                "kind": "castingDeclaration",
                "decisions": [{"kind": "chooseObjects", "id": "cost0",
                               "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}},
                               "candidates": {"kind": "permanents", "where": where,
                                              "controller": {"kind": "controllerOf", "object": SELF}}}],
                "additionalCosts": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost0"}}]},
            "effects": [{"kind": "drawCards", "player": {"kind": "controllerOf", "object": SELF},
                         "count": {"kind": "integer", "value": 2}}]}]}

    net = build_petri_net([spell("Trade", "Artifact", "Creature"), spell("Rite", "Creature"), spell("Scrap", "Artifact")] * 4
                          + [ROCK, BEAR, LAND] * 4, [LAND] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 3, "hand:me:Trade": 1, "hand:me:Rite": 1, "hand:me:Scrap": 1, "bf:me:Rock": 1, "bf:me:Bear": 1,
                    "bf:me:Field": 1, "creatures:me": 1, "artifacts:me": 1, "lands:me": 1, "perms:me": 3})
    trade, rite = paid(net, marking, "Trade"), paid(net, marking, "Rite")
    assert set(trade) == {"Rock", "Bear"} and set(rite) == {"Bear"} and set(paid(net, marking, "Scrap")) == {"Rock"}
    assert [trade[k]["perms:me"] for k in ("Rock", "Bear")] == [2, 2]
    assert trade["Rock"]["creatures:me"] == 1 and trade["Bear"].get("creatures:me", 0) == 0


def test_the_moves_a_cost_adds_are_two_a_noncreature_card() -> None:
    # for each move the Eater has (one per size it may have): 5 with the Golem, one per zone it may be
    # in, and 2 more for each of the Rock and the Vault (untapped, tapped)
    def moves(*cards: dict[str, Any]) -> int:
        net = build_petri_net([EATER, *cards] * 4, [LAND] * 20)
        return sum(t.kind == "activate" and t.card == "Eater" for t in net.transitions.values())

    assert 5 * moves(GOLEM, ROCK, VAULT) == 9 * moves(GOLEM) > 0
