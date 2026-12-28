"""A land whose text gives it land types ("This land is every nonbasic land type", Planar Nexus) has them wherever the
net and the readers of cards count or search for a type; "on the battlefield" counts both sides."""

from __future__ import annotations

from typing import Any

import pytest
from test_effect_graph_petri_audit import ME, SELF, _card, _do, _makes, _n, _with

from deepdeck_examples.effect_graph.cast_profile import matches
from deepdeck_examples.effect_graph.graph import build_effect_graph
from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.resources import Resources
from deepdeck_examples.own_subtypes import with_own_subtypes

TYPES = ("Cave", "Desert", "Gate", "Lair", "Locus", "Mine", "Planet", "Power-Plant", "Sphere", "Tower", "Town", "Urza's")
IN_PLAY = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}


def _is(value: str) -> dict[str, Any]:
    return {"kind": "subtypeContains", "value": value}


def _every_type(when: Any = IN_PLAY, objects: Any = SELF) -> dict[str, Any]:
    return {"kind": "staticAbility", "source": SELF, "activeWhile": when,
            "modifiers": [{"kind": "addSubtype", "objects": objects, "subtype": t} for t in TYPES]}


def _controls(value: str) -> dict[str, Any]:
    return {"kind": "compare", "operator": ">=", "right": _n(1), "left": {
        "kind": "countPermanents", "excludeSource": False, "player": ME,
        "where": {"kind": "and", "operands": [_is("Urza's"), _is(value)]}}}


ALL_LOCI = {"kind": "countPermanents", "allPlayers": True, "where": _is("Locus")}
NEXUS = _card("Nexus", "Land", "", _every_type(), _makes("{C}"))
POST = _card("Post", "Land — Locus", "", _makes({"kind": "fixedMana", "symbol": "C", "amount": ALL_LOCI}))
GLIMMER = _card("Glimmer", "Land — Locus", "", {
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
    "effects": [{"kind": "gainLife", "amount": ALL_LOCI, "player": ME}]}, _makes("{C}"))
TOWER = _card("Tower", "Land — Urza's Tower", "", _makes({
    "kind": "conditionalMana", "then": "{C}{C}{C}", "else": "{C}",
    "condition": {"kind": "and", "operands": [_controls("Mine"), _controls("Power-Plant")]}}))


@pytest.fixture(scope="module")
def net() -> Any:
    return build_petri_net([NEXUS, POST, GLIMMER, TOWER], [NEXUS, POST])


@pytest.mark.parametrize(("mine", "theirs", "tapped", "made"), [(0, 0, 0, 1), (1, 0, 0, 2), (2, 1, 0, 4), (0, 1, 1, 3)])
def test_a_land_of_every_nonbasic_type_is_a_locus(net: Any, mine: int, theirs: int, tapped: int, made: int) -> None:
    marking = _with(net, {}, bf__me__Post=1, bf__me__Nexus=mine, bf__opponent__Nexus=theirs, tapped__me__Nexus=tapped)
    move = next(t.id for t in net.transitions.values() if t.kind == "mana" and t.side == "me" and t.card == "Post")
    assert _do(net, marking, move)["mana:me:C"] == made


def test_life_for_each_locus_counts_both_sides_and_the_land_itself(net: Any) -> None:
    marking = _with(net, {"hand": ["Glimmer"]}, bf__me__Nexus=1, tapped__me__Post=1, bf__opponent__Post=1, landDrops__me=1)
    assert _do(net, marking, "play:me:Glimmer")["lifeGained:me"] == 4


@pytest.mark.parametrize(("nexus", "made"), [(0, 1), (1, 3)])
def test_a_land_of_every_nonbasic_type_completes_the_urza_lands(net: Any, nexus: int, made: int) -> None:
    marking = _with(net, {}, bf__me__Tower=1, bf__me__Nexus=nexus)
    ways = [t for t in net.transitions.values()
            if t.kind == "mana" and t.side == "me" and t.card == "Tower" and net.enabled(marking, t)]
    assert max(net.fire(marking, t.id)["mana:me:C"] for t in ways) == made


def test_the_types_are_read_in_every_zone_and_only_the_cards_own() -> None:
    raw = [NEXUS, {"name": "Copy", "definition": NEXUS}]
    for card in raw:
        assert all(matches(card, _is(t)) for t in TYPES)
        assert not matches(card, _is("Island"))
    assert with_own_subtypes(NEXUS)["typeLine"] == "Land — " + " ".join(TYPES)
    assert with_own_subtypes(with_own_subtypes(NEXUS)) == with_own_subtypes(NEXUS)
    assert next(iter(build_effect_graph([NEXUS])["cards"]))["typeLine"].endswith("Urza's")
    others = _card("Yavimaya", "Land", "", _every_type(objects={"kind": "permanents"}))
    sometimes = _card("Sometimes", "Land", "", _every_type(when={"kind": "compare"}))
    for card in (others, sometimes, POST):
        assert with_own_subtypes(card) is card


def test_what_a_position_can_pay_counts_the_loci_and_the_land_that_adds_one() -> None:
    big = _card("Big", "Creature — Eldrazi", "{6}", power="4", toughness="4")
    plain = _card("Plain", "Land", "", _makes("{C}"))
    net = build_petri_net([NEXUS, POST, TOWER, plain, big], [plain])
    resources = Resources(net)
    post, tower = resources.sources["me"]["Post"][0], resources.sources["me"]["Tower"]
    assert [post.at(_with(net, {}, bf__me__Post=1, bf__me__Nexus=n)) for n in (0, 1, 2)] == [1, 2, 3]
    assert {s.at(_with(net, {})) for s in tower} == {1, 3}

    def worth(hand: str, **places: float) -> float:
        return resources.cards(_with(net, {"hand": [hand, "Big"]}, landDrops__me=1, **places), "me")

    assert worth("Nexus", bf__me__Post=2) > worth("Plain", bf__me__Post=2) + 0.1
    assert worth("Nexus", bf__me__Tower=1) > worth("Plain", bf__me__Tower=1)
    assert worth("Nexus", bf__me__Plain=1) == pytest.approx(worth("Plain", bf__me__Plain=1))
