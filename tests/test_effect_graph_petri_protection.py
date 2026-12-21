"""Protection from a colour granted by an effect (CR 702.16), read from hand-built Engine IR: a land
whose enter trigger has its controller choose a colour and gives a creature protection from it until
end of turn makes one variant per colour; a creature of that colour can't block the protected one."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
COLOR = "resolutionColor"


def creature(name: str, power: int, cost: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": cost, "power": str(power),
            "toughness": str(power), "rules": []}


def granting_land(quality: Any) -> dict[str, Any]:
    """A land: "when it enters, target creature you control gains protection from <quality> until
    end of turn", the quality "the color of your choice" (a `chooseColor` step) or a fixed colour."""
    effects: list[dict[str, Any]] = [{"kind": "chooseColor", "id": COLOR, "player": YOU}] \
        if isinstance(quality, dict) else []
    effects.append({"kind": "grantAbility", "duration": {"kind": "untilEndOfCurrentTurn"},
                    "object": {"kind": "chosenTarget", "id": "target"},
                    "ability": {"kind": "keywordAbility", "source": SELF,
                                "ability": {"kind": "protection", "from": [quality]}}})
    return {"name": "Shield Land", "typeLine": "Land", "manaCost": "", "rules": [{
        "kind": "triggeredAbility", "source": SELF,
        "event": {"kind": "enterBattlefield", "object": SELF},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "controller": YOU,
                            "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
        "effects": effects}]}


CHOSEN = granting_land({"kind": "chosenColor", "decisionId": COLOR})
GIANT = creature("Giant", 5, "{5}")
SPROUT, DROP = creature("Sprout", 1, "{G}"), creature("Drop", 1, "{U}")


def position(land: dict[str, Any], blocker: str) -> tuple[Any, dict[str, float]]:
    """My X/X creature and the land in hand; the opponent at life X with one untapped 1/1."""
    net = build_petri_net([GIANT, land], [SPROUT, DROP])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Giant": 1, "creatures:me": 1, "perms:me": 1,
                    "hand:me:Shield Land": 1, "hand:me": 1,
                    f"bf:opponent:{blocker}": 1, "creatures:opponent": 1, "perms:opponent": 1,
                    "startLife:opponent": 5, "lib:me": 0, "lib:opponent": 0})
    return net, marking


def test_a_chosen_colour_protection_makes_one_variant_per_colour() -> None:
    net, _ = position(CHOSEN, "Sprout")
    for color in "WUBRG":
        assert ("me", f"Giant+protection:{color}") in net.kinds
        assert f"play:me:Shield Land+protection:{color}@Giant" in net.transitions
    assert not any(key.startswith("grant:") for key in net.unclassified)


def test_a_creature_of_the_protected_colour_cannot_block() -> None:
    net, _ = position(CHOSEN, "Sprout")
    assert net.kinds[("opponent", "Sprout")]["colors"] == frozenset("G")
    assert "block:me:Giant+protection:G:opponent:Sprout" not in net.transitions
    assert "block:me:Giant+protection:U:opponent:Sprout" in net.transitions
    assert "block:me:Giant+protection:G:opponent:Drop" in net.transitions  # a blue blocker still blocks
    assert "block:me:Giant:opponent:Sprout" in net.transitions


def test_protection_from_the_blockers_colour_wins_and_a_blocker_of_another_colour_holds() -> None:
    net, marking = position(CHOSEN, "Sprout")
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
    net, marking = position(granting_land("red"), "Sprout")  # a fixed colour the blocker has not
    assert ("me", "Giant+protection:R") in net.kinds
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "unproven"  # (no win this turn: a later one may)


def test_a_granted_keyword_ability_the_net_cannot_read_is_counted() -> None:
    net, _ = position(granting_land("Creature"), "Sprout")  # protection from a card type
    assert net.unclassified["grant:protection:chosenTarget"] == 1
