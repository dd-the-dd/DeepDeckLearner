"""A spell that looks at the top cards of its controller's library, puts them back in any order and
may shuffle: after it, which card is on top is no longer known, so the next draw is any card."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, marking_from_decision

SELF = {"kind": "self"}
MINE = {"kind": "controllerOf", "object": SELF}
LIBRARY = {"kind": "library", "player": MINE}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
ELK: dict[str, Any] = {"name": "Elk", "typeLine": "Creature — Elk", "manaCost": "{2}{G}", "power": "3",
                       "toughness": "3", "rules": []}


def _musing(shuffle_optional: bool) -> dict[str, Any]:
    shuffle = {"kind": "shuffleZone", "zone": LIBRARY}
    return {"name": "Musing", "typeLine": "Sorcery", "manaCost": "{U}", "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "lookAtTopCards", "bind": "looked", "count": {"kind": "integer", "value": 3}, "zone": LIBRARY},
            {"kind": "chooseOrder", "id": "order", "objects": {"kind": "boundObjects", "binding": "looked"},
             "player": MINE},
            {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "order"},
             "order": {"kind": "decisionOrder", "decisionId": "order"},
             "to": {"kind": "library", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}},
                    "position": "top"}},
            {"kind": "optionalEffects", "player": MINE, "effects": [shuffle]} if shuffle_optional else shuffle]}]}


def _marking(net: Any) -> dict[str, float]:
    library = [{"instanceId": f"p1:{n.lower()}", "definition": {"name": n}, "owner": "p1"} for n in ("Elk", "Bear")]
    observation = {"turnNumber": 3, "activePlayer": 0, "step": "precombatMain", "events": [],
                   "players": [{"id": "p1", "life": 20, "battlefield": [], "hand": [], "graveyard": [],
                                "library": library},
                               {"id": "p2", "life": 20, "battlefield": [], "hand": [], "graveyard": [], "library": []}]}
    marking = net.settle(marking_from_decision(net, {"playerId": "p1", "observation": observation}))
    marking.update({"lib:me:Bear": 1, "lib:me:Elk": 1, "hand:me:Musing": 1, "hand:me": 1,
                    "mana:me": 1, "mana:me:U": 1})
    return marking


def _cast(net: Any) -> Any:
    return next(t for t in net.transitions.values() if t.kind == "cast" and t.card == "Musing")


def test_putting_the_top_cards_back_in_any_order_forgets_the_top() -> None:
    net = build_petri_net([_musing(True)] * 10 + [BEAR] * 5 + [ELK] * 5, [BEAR] * 20)
    marking = _marking(net)
    assert marking["top:me:1:Bear"] == 1
    after = net.fire(marking, _cast(net).id)
    assert not after.get("top:me:1:Bear") and after["ordered:me"] == 2  # until I choose the order
    assert after.get("libSeen:me") == marking.get("libSeen:me")  # the same cards are still on top


def test_a_sure_shuffle_forgets_the_seen_cards_too() -> None:
    net = build_petri_net([_musing(False)] * 10 + [BEAR] * 5 + [ELK] * 5, [BEAR] * 20)
    after = net.fire(_marking(net), _cast(net).id)
    assert not after.get("known:me") and not after.get("libSeen:me")
