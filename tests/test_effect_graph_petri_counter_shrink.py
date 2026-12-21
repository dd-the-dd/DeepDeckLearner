"""-1/-1 counters that leave a creature no toughness put it into the graveyard (CR 704.5f), and a
counter replacement's bonus goes with its source, from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def creature(name: str, power: int, toughness: int, rules: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": rules or []}


SHRINK: dict[str, Any] = {  # put a -1/-1 counter on each creature your opponents control
    "name": "Shrink", "typeLine": "Sorcery", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "effects": [{"kind": "putCounters", "counter": "-1/-1", "count": {"kind": "integer", "value": 1},
                            "permanent": {"kind": "eachPermanent", "player": {"kind": "opponentsOf", "player": CONTROLLER},
                                          "where": CREATURE}}]}],
}
PLUS_ONE = creature("Adder", 1, 1, [{  # counters put on your creatures: that many plus one instead
    "kind": "staticAbility", "source": SELF,
    "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
    "modifiers": [{"kind": "replaceEventQuantity",
                   "quantity": {"kind": "add", "left": {"kind": "eventQuantity"}, "right": {"kind": "integer", "value": 1}},
                   "event": {"kind": "counterPlacement", "minimum": 1, "origin": "any", "player": CONTROLLER,
                             "recipientKind": "permanent", "where": CREATURE}}]}])


def _shrink(net: Any, marking: dict[str, float]) -> dict[str, float]:
    """Cast one Shrink (it resolves at once) and settle the state-based deaths."""
    cast = next(t for t in net.transitions.values()
                if t.kind == "cast" and t.card == "Shrink" and net.enabled(marking, t))
    return net.settle(net.fire(marking, cast))


def _marking(net: Any, shrinks: int, **tokens: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": shrinks, "hand:me:Shrink": shrinks, "mana:me": shrinks, "mana:me:B": shrinks, **tokens})
    return marking


def test_minus_counters_that_leave_no_toughness_kill_the_creature() -> None:
    net = build_petri_net([SHRINK] * 20, [creature("Bear", 2, 2)] * 20)
    # a 2/2 with a +1/+1 counter: three -1/-1 counters leave it 0/0
    marking = _marking(net, 3, **{"bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1,
                                  "boost:opponent:Bear": 1, "tough:opponent:Bear": 1, "ctr:opponent:Bear": 1})
    for _ in range(2):
        marking = _shrink(net, marking)
        assert marking.get("bf:opponent:Bear") == 1
    assert marking["tough:opponent:Bear"] == -1
    marking = _shrink(net, marking)
    assert not marking.get("bf:opponent:Bear")
    assert marking.get("gy:opponent") == 1 and marking.get("gy:opponent:Bear") == 1
    assert not marking.get("creatures:opponent") and not marking.get("perms:opponent")
    assert any(t.startswith("zero:opponent:Bear:dies") for t in net.transitions)


def test_the_extra_counter_goes_with_its_source() -> None:
    net = build_petri_net([SHRINK] * 20, [PLUS_ONE] * 5 + [creature("Ox", 4, 4)] * 15)
    marking = _marking(net, 2, **{"bf:opponent:Adder": 1, "bf:opponent:Ox": 1, "creatures:opponent": 2,
                                  "perms:opponent": 2, "ctrPlus:opponent": 1})
    marking = _shrink(net, marking)  # two counters each: the 1/1 source dies
    assert marking["tough:opponent:Ox"] == -2
    assert not marking.get("bf:opponent:Adder") and marking.get("gy:opponent:Adder") == 1
    assert not marking.get("ctrPlus:opponent")
    marking = _shrink(net, marking)  # its source gone: one counter, not two
    assert marking["tough:opponent:Ox"] == -3 and marking.get("bf:opponent:Ox") == 1


def test_shrinking_the_blocker_to_death_then_attacking_is_proven() -> None:
    net = build_petri_net([SHRINK] * 10 + [creature("Wurm", 3, 3)] * 10, [creature("Wall", 0, 1)] * 20)
    marking = _marking(net, 1, **{"bf:me:Wurm": 1, "creatures:me": 1, "perms:me": 1,
                                  "bf:opponent:Wall": 1, "creatures:opponent": 1, "perms:opponent": 1,
                                  "startLife:opponent": 3})
    result = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "proven"
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    assert any(t.startswith("cast:me:Shrink") for t in mine) and "attack:me:Wurm" in mine
