"""The net-vs-Engine comparator, proven on hand-built IR and hand-built Engine observations:
it reports nothing when the net and the Engine agree, and flags an injected mistranslation on
the right quantity, transition and IR primitive."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from test_effect_graph_petri_leaves import MARTYR, ZAP

from deepdeck_examples.effect_graph import comparator as C
from deepdeck_examples.effect_graph.petri import build_petri_net, const

CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
DRAIN = {"name": "Drain", "typeLine": "Sorcery", "manaCost": "{R}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 3},
                 "player": {"kind": "opponentsOf", "player": CONTROLLER}}]}]}
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}


def card(name: str, definition: dict[str, Any], instance: str, **extra: Any) -> dict[str, Any]:
    return {"instanceId": instance, "name": name, "definition": definition, **extra}


def player(pid: str, life: int, **zones: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": pid, "life": life, "library": [], "landPlaysRemaining": 0,
            **{z: zones.get(z, []) for z in ("hand", "battlefield", "graveyard", "exile")}}


def observation(me: dict[str, Any], opponent: dict[str, Any], *, active: int = 0, **extra: Any) -> dict[str, Any]:
    return {"players": [me, opponent], "activePlayer": active, "step": "precombatMain", "stack": [],
            "calculatedStats": {}, **extra}


def drain_step(*, after: bool) -> dict[str, Any]:
    drain = card("Drain", DRAIN, "d1")
    me = player("p1", 20, battlefield=[card("Mountain", MOUNTAIN, "m1", tapped=after)],
                **({"graveyard": [drain]} if after else {"hand": [drain]}))
    return observation(me, player("p2", 17 if after else 20))


def views(net: Any, before: dict[str, Any], after: dict[str, Any]) -> tuple[Any, Any, Any]:
    marking = C.observed_marking(net, before, "p1")
    baseline = (C.view(net, net.settle(marking)), C.observed_view(net, before, "p1", marking=marking))
    return marking, baseline, C.observed_view(net, after, "p1")


def test_net_and_engine_agree_nothing_is_reported() -> None:
    net = build_petri_net([DRAIN, MOUNTAIN], [MOUNTAIN])
    marking, baseline, target = views(net, drain_step(after=False), drain_step(after=True))
    line = ["mana:me:Mountain:type:R", "cast:me:Drain"]
    predicted = marking
    for t in line:
        predicted = net.settle(net.fire(predicted, t))
    assert C.compare(C.view(net, predicted), target, baseline=baseline) == []
    found = C.reach(net, marking, target, baseline=baseline)
    assert found.found and found.path == line and found.closest == []


def test_a_mistranslated_amount_is_flagged_on_its_quantity_transition_and_primitive() -> None:
    net = build_petri_net([DRAIN, MOUNTAIN], [MOUNTAIN])
    cast = net.transitions["cast:me:Drain"]
    # inject the mistranslation: the spell's "lose 3 life" read as 2
    net.transitions[cast.id] = replace(cast, outputs=[(p, const(2) if p == "lifeLost:opponent" else w)
                                                       for p, w in cast.outputs])
    marking, baseline, target = views(net, drain_step(after=False), drain_step(after=True))
    line = ["mana:me:Mountain:type:R", "cast:me:Drain"]
    predicted = marking
    for t in line:
        predicted = net.settle(net.fire(predicted, t))
    found = C.blame(net, line, C.compare(C.view(net, predicted), target, baseline=baseline))
    assert [(d.quantity, d.predicted, d.observed) for d in found] == [("life:opponent", 18.0, 17.0)]
    assert found[0].transition == "cast:me:Drain" and found[0].primitive == "loseLife" and found[0].card == "Drain"
    # and the Engine's step is out of the net's reach: the closest marking diverges there too
    missed = C.reach(net, marking, target, baseline=baseline)
    assert not missed.found
    assert [(d.quantity, d.transition, d.primitive) for d in missed.closest] == \
        [("life:opponent", "cast:me:Drain", "loseLife")]


def dies_step(*, after: bool) -> dict[str, Any]:
    martyr = card("Martyr", MARTYR, "a1")
    me = player("p1", 20, **({"graveyard": [martyr]} if after else {"battlefield": [martyr]}))
    opponent = player("p2", 18 if after else 20, battlefield=[card("Mountain", MOUNTAIN, "m1", tapped=after)],
                      **({"graveyard": [card("Zap", ZAP, "z1")]} if after
                         else {"hand": [{"instanceId": "hidden:1", "name": "Hidden card"}]}))
    return observation(me, opponent, active=1)


def test_a_step_through_a_hidden_card_and_a_dies_trigger_is_reached() -> None:
    net = build_petri_net([MARTYR], [ZAP, MOUNTAIN])
    marking, baseline, target = views(net, dies_step(after=False), dies_step(after=True))
    start = C.complete_hidden(net, marking, target)
    assert start["hand:opponent:Zap"] == 1  # revealed by the step: it was the hidden card
    found = C.reach(net, start, target, baseline=baseline)
    assert found.found
    assert found.path == ["mana:opponent:Mountain:type:R", "cast:opponent:Zap@Martyr"]  # the trigger resolves on its own


def test_a_missing_trigger_makes_the_step_unreachable() -> None:
    net = build_petri_net([MARTYR], [ZAP, MOUNTAIN])
    # inject the mistranslation: the removal no longer signals the dies trigger
    for t_id, t in list(net.transitions.items()):
        net.transitions[t_id] = replace(t, outputs=[(p, w) for p, w in t.outputs if not p.startswith("trig:")])
    marking, baseline, target = views(net, dies_step(after=False), dies_step(after=True))
    missed = C.reach(net, C.complete_hidden(net, marking, target), target, baseline=baseline)
    assert not missed.found and not missed.cut
    assert [d.quantity for d in missed.closest] == ["life:opponent"]
    assert missed.closest[0].transition is None  # no move of the closest line wrote it


def test_engine_primitives_and_unmodeled_state() -> None:
    martyr = card("Martyr", MARTYR, "a1", counters={"+1/+1": 1, "stun": 1}, attachedTo="x")
    seen = observation(player("p1", 20, battlefield=[martyr]), player("p2", 20, graveyard=[card("Zap", ZAP, "z1")]),
                       stack=[{"abilityKind": "activatedAbility", "controller": "p1"}])
    events = [{"kind": "stackObjectStartedResolving", "cardInstanceId": "z1", "detail": {"objectKind": "spell"}},
              {"kind": "stackObjectStartedResolving", "cardInstanceId": "a1",
               "detail": {"objectKind": "triggeredAbility"}},
              {"kind": "attackDeclared", "step": "declareAttackers"}]
    assert C.engine_primitives(seen, events) == ["dealDamage", "event:permanentDied", "loseLife",
                                                 "combat:attackDeclared"]
    assert C.unmodeled(seen) == {"counter:stun": 1, "attachment": 1, "stack:activatedAbility": 1}


def test_live_power_is_compared_as_a_change() -> None:
    net = build_petri_net([MARTYR], [ZAP])
    martyr = card("Martyr", MARTYR, "a1")
    before = observation(player("p1", 20, battlefield=[martyr]), player("p2", 20),
                         calculatedStats={"a1": {"currentPower": 3, "currentToughness": 3}})  # an anthem
    marking = C.observed_marking(net, before, "p1")
    baseline = (C.view(net, marking), C.observed_view(net, before, "p1", marking=marking))
    assert baseline[0]["power:me"] == 3 and baseline[1]["power:me"] == 3  # the net reads the live power
    assert C.compare(C.view(net, marking), baseline[1], baseline=baseline) == []
    pumped = observation(player("p1", 20, battlefield=[martyr]), player("p2", 20),
                         calculatedStats={"a1": {"currentPower": 5, "currentToughness": 3}})
    found = C.compare(C.view(net, marking), C.observed_view(net, pumped, "p1"), baseline=baseline)
    assert [(d.quantity, d.predicted, d.observed) for d in found] == [("power:me", 0.0, 2.0)]


def test_a_power_below_zero_counts_as_zero_on_both_sides() -> None:
    net = build_petri_net([MARTYR], [ZAP])
    shrunk = observation(player("p1", 20, battlefield=[card("Martyr", MARTYR, "a1")]), player("p2", 20),
                         calculatedStats={"a1": {"currentPower": -1, "currentToughness": 1}})
    marking = C.observed_marking(net, shrunk, "p1")
    seen = C.observed_view(net, shrunk, "p1", marking=marking)
    assert seen.get("power:me", 0.0) == 0 == C.view(net, marking).get("power:me", 0.0)


def test_a_block_is_reached_and_the_blocked_attacker_still_attacks() -> None:
    from test_effect_graph_petri_leaves import BEAR

    net = build_petri_net([BEAR], [BEAR])

    def blocks(*, after: bool) -> dict[str, Any]:
        combat = {"attackers": [{"attackerId": "b2"}],
                  "blockers": [{"attackerId": "b2", "blockerId": "b1"}] if after else []}
        return observation(player("p1", 20, battlefield=[card("Bear", BEAR, "b1")]),
                           player("p2", 20, battlefield=[card("Bear", BEAR, "b2", tapped=True)]),
                           active=1, step="declareBlockers", combat=combat)

    marking, baseline, target = views(net, blocks(after=False), blocks(after=True))
    assert target["attacking:opponent:Bear"] == 1 and target["blocking:me:Bear"] == 1
    found = C.reach(net, marking, target, baseline=baseline)
    assert found.found and found.path == ["block:opponent:Bear:me:Bear"]


def test_a_divergence_in_my_favour_is_told_apart() -> None:
    assert C.favourable(C.Divergence("power:me", 3.0, 5.0))
    assert C.favourable(C.Divergence("toughness:opponent", 4.0, 2.0))
    assert C.favourable(C.Divergence("life:opponent", 3.0, 1.0))
    assert not C.favourable(C.Divergence("power:me", 5.0, 3.0))
    assert not C.favourable(C.Divergence("life:me", 20.0, 18.0))
    assert not C.favourable(C.Divergence("bf:me:Bear", 1.0, 2.0))  # a count: no direction
    assert C.favourable(C.Divergence("tapped:opponent:Bear", 0.0, 1.0))  # it cannot block
    assert not C.favourable(C.Divergence("tapped:me:Bear", 0.0, 1.0))


def test_a_stolen_creature_attacking_is_in_the_view() -> None:
    # a kind's name with a colon (`stolen:<card>`): zone and side are its place's first two parts
    net = build_petri_net([MOUNTAIN], [MOUNTAIN])
    seen = C.view(net, {"atk:me:stolen:Bear": 1.0})
    assert seen["attacking:me:stolen:Bear"] == 1.0 and seen["bf:me:stolen:Bear"] == 1.0
    assert seen["tapped:me:stolen:Bear"] == 1.0


def test_more_mana_left_for_me_is_favourable() -> None:
    assert C.favourable(C.Divergence("manaLeft:me", 5.0, 6.0))
    assert C.favourable(C.Divergence("manaLeft:opponent", 3.0, 2.0))
    assert not C.favourable(C.Divergence("manaLeft:me", 5.0, 4.0))
