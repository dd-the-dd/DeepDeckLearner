"""My moves that take one of my own permanents away to open something stay in the proof search.

The relaxation never takes a token away, so its plan never needs to remove my own permanent: a
source whose leaving returns the card it holds in exile "until it leaves" is read only by a `<=`
guard (its absence). Such a removal is kept among my moves (`unlockers`), and a line that needs it
proves.
"""

from __future__ import annotations

from typing import Any

from test_net_adversary import creature, damage_spell

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, unlockers
from deepdeck_examples.effect_graph.petri import (
    Guard,
    Lin,
    Transition,
    build_petri_net,
    const,
    initial_marking,
)

SELF = {"kind": "self"}
JAILER: dict[str, Any] = {  # when it enters, exile another nonland permanent (held until it leaves)
    **creature("Jailer", 2, 2),
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "excludeSource": True,
                                   "where": {"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}}}}]},
               "effects": [{"kind": "exilePermanent", "linkToSource": True,
                            "permanent": {"kind": "chosenTarget", "id": "target"}}]}],
}
HASTY: dict[str, Any] = {**creature("Hasty", 5, 5), "rules": [
    {"kind": "keywordAbility", "ability": {"kind": "haste"}, "source": SELF}]}
ZAP = damage_spell("Zap", 2, {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}})
WOLF = creature("Wolf", 2, 2)


def _net() -> Any:
    """The Jailer holds my Hasty in exile; once no Jailer is on the battlefield, Hasty returns (an
    urgent move read on the source's absence, as the net returns a card exiled until its source
    leaves)."""
    net = build_petri_net([JAILER] * 4 + [HASTY] * 4 + [ZAP] * 4, [WOLF] * 20)
    held = "held:me:Jailer:me:Hasty"
    assert held in net.places
    others = tuple((-1.0, f"{zone}:me:Jailer", False) for zone in ("tapped", "new", "atk", "blocking"))
    net.add(Transition("until:me:Jailer:me:Hasty", "return", "me", "Hasty", "Hasty returns", urgent=True,
                       inputs=[(held, const(1)), ("exile:me", const(1))],
                       guards=[Guard("bf:me:Jailer", "<=", Lin(0.0, others, floor=-1e9))],
                       outputs=[("perms:me", const(1)), ("bf:me:Hasty", const(1)), ("creatures:me", const(1))]))
    return net


def test_removing_my_own_source_of_an_exile_is_a_move_of_mine() -> None:
    net = _net()
    andor = AndOrSearch(net, "me")
    zap = "cast:me:Zap@Jailer:mine"
    # neither on the relaxed route (the return reads the Jailer's absence) nor an interaction
    assert zap not in andor.me.compiled and zap not in andor.interaction
    assert zap in unlockers(net, "me") and zap in {t.id for t in andor.my_moves.choices}
    # an attack or a block keeps the creature on the battlefield: it unlocks nothing
    assert not any(t.startswith(("attack:", "block:")) for t in andor.unlockers)


def test_a_line_that_needs_the_unlocker_proves() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Zap": 1, "mana:me": 1, "mana:me:R": 1, "bf:me:Jailer": 1,
                    "perms:me": 1, "creatures:me": 1, "held:me:Jailer:me:Hasty": 1, "exile:me": 1,
                    "startLife:opponent": 5})
    andor = AndOrSearch(net, "me")
    result = andor.prove(marking, max_nodes=3000, max_seconds=30)
    assert result.status == "proven"
    assert [s.transition for s in result.line[0][0]][-1] == "cast:me:Zap@Jailer:mine"
