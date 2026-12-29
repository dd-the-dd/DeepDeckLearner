"""Mana the Engine does not pay with by itself (a Spirit Guide exiled from the hand) is made first, then the spell is cast."""

from __future__ import annotations

import asyncio
import copy
from typing import Any

import pytest
from deepdeck_agent import Decision
from test_net_adversary import BOLT, ME, MOUNTAIN, Stub
from test_net_tree import tree_agent
from test_net_value import PASS, facing_the_wurm

from deepdeck_examples.effect_graph.petri_builder import build_petri_net

SELF = {"kind": "self"}
GUIDE = {"name": "Guide", "typeLine": "Creature — Ape Spirit", "manaCost": "{2}{R}", "power": "2", "toughness": "2", "rules": [{
    "activationZone": "hand", "kind": "manaAbility", "source": SELF,
    "costs": [{"kind": "exileSource", "object": SELF, "zone": "hand"}],
    "effects": [{"kind": "addMana", "mana": "{R}", "player": {"kind": "controllerOf", "object": SELF}}]}]}
BLAST = {**BOLT, "name": "Blast", "typeLine": "Sorcery", "manaCost": "{1}{R}"}
EXILE = {"id": "exile", "kind": "activateAbility", "cardInstanceId": "g1", "label": "Activate Guide from hand",
         "decisions": {"abilityRuleIndex": 0, "activationSourceZone": "hand", "offBattlefieldActivation": True,
                       "offBattlefieldManaProduced": ["R"], "manaPayment": []}}
CAST = {"id": "cast", "kind": "castSpell", "cardInstanceId": "h1", "label": "Cast Blast from hand"}


class Engine:
    """It pays with permanents and with the mana that floats, never with a card of the hand."""

    def __init__(self, *, floating: bool, refuses: bool = False, why: str = "noLegalAction") -> None:
        self.why = why
        self.offers = {"g1": EXILE} | ({"h1": CAST} if floating and not refuses else {})
        self.asked: list[str] = []

    async def __call__(self, proposal: dict[str, Any]) -> dict[str, Any]:
        card = proposal["cardInstanceId"]
        self.asked.append(card)
        offered = self.offers.get(card)
        return {"id": "x", "kind": "priority", "optionsDeferred": True, "options": [PASS, *([offered] if offered else [])],
                **({"openedCardInstanceId": card} if offered else {"refusal": self.why})}


def position(engine: Engine | None, *, floating: bool) -> Decision:
    """The opponent at 3 life: one Mountain, a Blast of 3 for two mana and a Guide (or the red mana it made)."""
    asked = facing_the_wurm(resolved=False)
    raw = copy.deepcopy(asked.game.raw)
    me = raw["players"][0]
    raw["players"][1]["life"] = 3
    me["hand"] = [{"instanceId": "h1", "definition": {**BLAST}}]
    if floating:
        me["manaPool"] = [{"symbol": "R"}]
        me["exile"] = [{"instanceId": "g1", "definition": {**GUIDE}}]
    else:
        me["hand"].append({"instanceId": "g1", "definition": {**GUIDE}})
    options = [PASS] if engine is not None else [PASS, *([CAST] if floating else [EXILE])]
    asked_raw = {"id": "x", "kind": "priority", "playerId": ME, "options": options, "optionsDeferred": engine is not None}
    return Decision("x", ME, asked_raw, type(asked.game)(raw, ME), engine)


@pytest.mark.parametrize("submits", [True, False])
def test_the_guide_is_exiled_then_the_spell_is_cast(submits: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = tree_agent(Stub(), BLAST, GUIDE, MOUNTAIN)
    first = Engine(floating=False) if submits else None
    assert asyncio.run(agent.make_decision(position(first, floating=False))).action_id == "exile"
    if first is not None:
        assert first.asked[:2] == ["h1", "g1"]  # the spell first: the Engine may pay for it by itself
    # the mana floats: the rest of the same move is played, and nothing is searched again
    assert agent._plan is not None
    monkeypatch.setattr(agent, "_weigh", lambda *a, **k: pytest.fail("searched"))
    then = Engine(floating=True) if submits else None
    assert asyncio.run(agent.make_decision(position(then, floating=True))).action_id == "cast"
    assert then is None or then.asked == ["h1"]


def test_a_move_the_engine_refuses_is_told_with_its_reason() -> None:
    agent = tree_agent(Stub(), BLAST, GUIDE, MOUNTAIN)
    engine = Engine(floating=True, refuses=True)
    assert asyncio.run(agent.make_decision(position(engine, floating=True))).action_id == "pass"
    told: Any = agent.last_decision_explanation
    assert [m["why"] for m in told["netPlan"]["notOffered"]][:1] == ["noLegalAction"]
    assert "g1" not in engine.asked  # no card of the hand is given up for a move that does not plan it


@pytest.mark.parametrize("why", ["illegalTargets", "illegalModes", "illegalChoice"])
def test_no_card_is_given_up_for_a_spell_that_does_not_lack_mana(why: str) -> None:
    agent = tree_agent(Stub(), BLAST, GUIDE, MOUNTAIN)
    engine = Engine(floating=False, why=why)
    assert asyncio.run(agent.make_decision(position(engine, floating=False))).action_id == "pass"
    assert "h1" in engine.asked


def test_a_land_that_counts_its_uses_is_tapped_before_the_spell() -> None:
    """Eumidian Hatchery: "{T}, Pay 1 life: Add {B}. Put a hatchling counter on this land." The Engine does not pay with it."""
    player = {"kind": "controllerOf", "object": SELF}
    one = {"kind": "integer", "value": 1}
    hatchery = {"name": "Hatchery", "typeLine": "Land", "manaCost": "", "rules": [{
        "kind": "manaAbility", "source": SELF,
        "costs": [{"kind": "tap", "object": SELF}, {"kind": "payLife", "player": player, "amount": one}],
        "effects": [{"kind": "addMana", "mana": "{R}", "player": player},
                    {"kind": "putCounters", "counter": "hatchling", "count": one, "permanent": SELF}]}]}
    tap = {"id": "tap", "kind": "activateAbility", "cardInstanceId": "g1", "label": "Tap Hatchery: Pay 1 life, add {R}",
           "decisions": {"abilityRuleIndex": 0, "manaAbility": True, "manaProduced": ["R"]}}
    agent = tree_agent(Stub(), BLAST, hatchery, MOUNTAIN)
    engine = Engine(floating=False)
    engine.offers = {"g1": tap}
    asked = position(engine, floating=False)
    me = asked.game.raw["players"][0]
    me["hand"].pop()
    me["battlefield"].append({"instanceId": "g1", "controller": ME, "definition": {**hatchery}})
    assert asyncio.run(agent.make_decision(asked)).action_id == "tap"
    assert engine.asked[:2] == ["h1", "g1"]


def test_a_card_exiled_for_its_own_ability_is_not_in_the_graveyard() -> None:
    net = build_petri_net([GUIDE, MOUNTAIN], [MOUNTAIN])
    made = {p for p, _ in net.transitions["mana:me:Guide:0"].outputs}
    assert made == {"exile:me", "mana:me", "mana:me:R"}
