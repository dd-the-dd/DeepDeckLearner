""""When this dies, return this card to its owner's hand at the beginning of the next end step",
read from hand-built Engine IR: the card waits in the graveyard, then comes back to the hand as the
end step begins, where it can be used at once. The same return of the event's card
(`triggeringCard`) is not read: the Engine resolves that delayed trigger without moving the card."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}


def returner(name: str, returned: dict[str, Any]) -> dict[str, Any]:
    """A 2/2 that returns `returned` to its owner's hand at the next end step once it dies, with
    cycling {1} (discard this card from the hand: draw a card)."""
    return {
        "name": name, "typeLine": "Creature — Test", "manaCost": "{2}{R}", "power": "2", "toughness": "2",
        "rules": [
            {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
             "effects": [{"kind": "installDelayedStepTrigger", "step": "endStep", "controller": CONTROLLER,
                          "effects": [{"kind": "moveCards", "cards": returned,
                                       "to": {"kind": "hand", "player": {"kind": "ownerOf",
                                                                         "object": {"kind": "candidate"}}}}]}]},
            {"kind": "keywordAbility", "source": SELF,
             "ability": {"kind": "cycling", "activationZone": "hand", "cost": {"kind": "payMana", "manaCost": "{1}"},
                         "costs": [{"kind": "discardCard", "card": SELF}],
                         "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1},
                                      "player": CONTROLLER}]}}]}


PHOENIX = returner("Phoenix", SELF)
EMBER = returner("Ember", {"kind": "triggeringCard"})


def _to_step(net: Any, marking: dict[str, float], step: str) -> dict[str, float]:
    for _ in range(200):
        marking = net.settle(marking)
        if marking.get(f"phase:me:{step}"):
            return marking
        marking = net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "pass"))
    raise AssertionError(step)


def _died(net: Any, name: str) -> dict[str, float]:
    """The card just died: in the graveyard, its dies trigger waiting, then resolved."""
    trigger = next(t for t in net.transitions.values() if t.kind == "trigger" and t.card == name and t.side == "me")
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"gy:me": 1, f"gy:me:{name}": 1, trigger.inputs[0][0]: 1})
    return net.settle(net.fire(marking, trigger))


def _cycling(net: Any, name: str) -> Any:
    return next(t for t in net.transitions.values() if t.kind == "activate" and t.card == name and t.side == "me")


def test_a_card_that_died_returns_to_hand_at_the_end_step_and_can_be_discarded_there() -> None:
    net = build_petri_net([PHOENIX] * 10, [PHOENIX] * 10)
    marking = _died(net, "Phoenix")
    assert marking.get("returns:me:Phoenix:end") == 1 and marking.get("gy:me:Phoenix") == 1
    cycle = _cycling(net, "Phoenix")
    assert not net.enabled({**marking, "mana:me": 1, "mana:me:R": 1}, cycle)  # not in the hand yet
    marking = _to_step(net, marking, "main2")
    assert marking.get("gy:me:Phoenix") == 1 and not marking.get("hand:me:Phoenix")
    marking = _to_step(net, marking, "end")
    assert marking.get("hand:me:Phoenix") == 1 and not marking.get("gy:me:Phoenix")
    assert not marking.get("returns:me:Phoenix:end")
    marking = {**marking, "mana:me": 1, "mana:me:R": 1}  # a mana ability of its controller's, there
    assert net.enabled(marking, cycle)  # discarded as a cost during the end step
    after = net.settle(net.fire(marking, cycle))
    assert after.get("gy:me:Phoenix") == 1 and not after.get("hand:me:Phoenix")


def test_a_return_of_the_triggering_card_moves_nothing_so_it_cannot_be_discarded_at_the_end_step() -> None:
    # the Engine resolves this delayed trigger but leaves the card in the graveyard: a line that
    # needs the card in hand at the end step (to discard it) is not one the net may prove
    net = build_petri_net([EMBER] * 10, [EMBER] * 10)
    assert not any(p.startswith("returns:") for p in net.places)
    marking = _to_step(net, _died(net, "Ember"), "end")
    assert marking.get("gy:me:Ember") == 1 and not marking.get("hand:me:Ember")
    assert not net.enabled({**marking, "mana:me": 1, "mana:me:R": 1}, _cycling(net, "Ember"))


def test_a_card_exiled_from_the_graveyard_before_the_end_step_is_not_returned() -> None:
    net = build_petri_net([PHOENIX] * 10, [PHOENIX] * 10)
    marking = initial_marking(net, active="me", step="main2")
    marking.update({"returns:me:Phoenix:end": 1})  # owed, but the card has left the graveyard
    marking = _to_step(net, marking, "end")
    assert not marking.get("returns:me:Phoenix:end") and not marking.get("hand:me:Phoenix")
