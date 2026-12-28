"""A spell of "choose one or more": casts of several modes at once, each mode beyond the first
paying the escalate cost; a keyword granted in a mode's branch; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
LAND: dict[str, Any] = {"name": "Field", "typeLine": "Land", "types": ["Land"], "manaCost": "", "rules": []}


def _when(mode: str, effect: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "conditional", "then": [effect], "condition": {
        "kind": "selectionContains", "value": mode, "selection": {"kind": "decisionResult", "decisionId": "modes"}}}


def _modal(escalate: dict[str, Any] | None) -> dict[str, Any]:
    """Choose one or more: target player draws a card; target player gains 3 life; creatures
    target player controls gain trample until end of turn."""
    player = {"kind": "players", "where": {"kind": "any"}}
    rules: list[dict[str, Any]] = [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseModes", "id": "modes", "minimum": 1, "maximum": {"kind": "integer", "value": 3},
             "options": ["draw", "life", "trample"]},
            *({"kind": "chooseTargets", "id": f"who:{mode}", "minimum": 1, "maximum": 1, "candidates": player,
               "condition": {"kind": "selectionContains", "value": mode,
                             "selection": {"kind": "decisionResult", "decisionId": "modes"}}}
              for mode in ("draw", "life", "trample"))]},
        "effects": [
            _when("draw", {"kind": "drawCards", "player": {"kind": "chosenTarget", "id": "who:draw"},
                           "count": {"kind": "integer", "value": 1}}),
            _when("life", {"kind": "gainLife", "player": {"kind": "chosenTarget", "id": "who:life"},
                           "amount": {"kind": "integer", "value": 3}}),
            _when("trample", {"kind": "grantKeyword", "keyword": "trample",
                              "duration": {"kind": "untilEndOfCurrentTurn"},
                              "object": {"kind": "eachPermanent", "where": CREATURE,
                                         "player": {"kind": "chosenTarget", "id": "who:trample"}}})]}]
    if escalate is not None:
        rules.insert(0, {"kind": "keywordAbility", "ability": {"kind": "escalate", "cost": escalate}})
    return {"name": "Charm", "typeLine": "Instant", "types": ["Instant"], "manaCost": "{1}{G}", "rules": rules}


def _casts(net: Any) -> dict[str, Any]:
    """The casts, without the generic colour splits (`@gen:`)."""
    return {t.id: t for t in net.transitions.values() if t.card == "Charm" and t.kind == "cast" and "@gen" not in t.id}


def _generic(t: Any) -> float:
    return t.generic[1].const if t.generic is not None else 0.0


def test_two_modes_cost_the_base_and_one_escalate() -> None:
    net = build_petri_net([_modal({"kind": "payMana", "manaCost": "{1}"})] * 10 + [LAND] * 10, [BEAR] * 20)
    casts = _casts(net)
    one = [t for t in casts.values() if len(t.provenance.get("modes") or ["x"]) == 1]
    two = [t for t in casts.values() if len(t.provenance.get("modes") or []) == 2]
    three = [t for t in casts.values() if len(t.provenance.get("modes") or []) == 3]
    assert one and two and three
    assert {_generic(t) for t in one} == {1.0}
    assert {_generic(t) for t in two} == {2.0}  # {1}{G} and one escalate {1}
    assert {_generic(t) for t in three} == {3.0}
    assert all(dict((p, w.constant()) for p, w in t.inputs)["mana:me:G"] == 1 for t in two)
    both = {p for t in two if t.provenance["modes"] == ["draw", "life"] for p, _ in t.outputs}
    assert {"drawReq:me", "drawReq:opponent", "lifeGained:me"} <= both


def test_an_escalate_life_cost_is_paid_per_extra_mode() -> None:
    net = build_petri_net([_modal({"kind": "payLife", "amount": {"kind": "integer", "value": 2}})] * 10,
                          [BEAR] * 20)
    three = next(t for t in _casts(net).values() if len(t.provenance.get("modes") or []) == 3)
    assert ("lifeLost:me", 4.0) in [(p, w.constant()) for p, w in three.outputs]


def test_a_cost_the_net_cannot_read_leaves_one_mode_casts() -> None:
    net = build_petri_net([_modal({"kind": "sacrificePermanent"})] * 10, [BEAR] * 20)
    assert all(len(t.provenance.get("modes") or ["x"]) == 1 for t in _casts(net).values())


def test_the_trample_mode_moves_my_creatures_to_trample_kinds() -> None:
    net = build_petri_net([_modal(None)] * 10 + [BEAR] * 10, [BEAR] * 20)
    trample = [t for t in _casts(net).values() if t.provenance.get("mode") == "trample"]
    assert trample and all(t.provenance.get("grant") == "trample" for t in trample)
    moved = dict(trample[0].transfers)
    assert moved["bf:me:Bear"] == "bf:me:Bear+trample"
    assert not any(p.startswith(("bf:opponent:", "tapped:opponent:")) for p in moved)
    draw = next(t for t in _casts(net).values() if t.provenance.get("mode") == "draw")
    assert not draw.transfers and "grant" not in draw.provenance
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Charm": 1, "hand:me": 1, "mana:me": 2, "mana:me:G": 1, "mana:me:C": 1,
                    "bf:me:Bear": 2})
    marking.update({p: 1 for p, _ in trample[0].reads})
    after = net.fire(marking, trample[0])
    assert after.get("bf:me:Bear", 0) == 0 and after["bf:me:Bear+trample"] == 2


def test_every_set_of_five_modes_is_a_cast() -> None:
    modes = ["one", "two", "three", "four", "five"]
    me = {"kind": "controllerOf", "object": SELF}
    charm = {"name": "Charm", "typeLine": "Instant", "types": ["Instant"], "manaCost": "{G}", "rules": [
        {"kind": "keywordAbility", "ability": {"kind": "escalate", "cost": {"kind": "payMana", "manaCost": "{1}"}}},
        {"kind": "spellAbility", "source": SELF, "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseModes", "id": "modes", "minimum": 1, "maximum": {"kind": "integer", "value": 5},
             "options": modes}]},
         "effects": [_when(mode, {"kind": "gainLife", "player": me, "amount": {"kind": "integer", "value": n + 1}})
                     for n, mode in enumerate(modes)]}]}
    casts = _casts(build_petri_net([charm] * 10 + [LAND] * 10, [BEAR] * 20))
    chosen = {tuple(t.provenance.get("modes") or ()) for t in casts.values()}
    assert len([c for c in chosen if len(c) > 1]) == 26  # 10 pairs, 10 threes, 5 fours, all five
