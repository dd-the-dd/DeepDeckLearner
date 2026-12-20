"""An activated ability that may be activated only while its controller controls a permanent a
filter accepts ("activate only if you control a creature with flying"), read from hand-built IR."""

from __future__ import annotations

from typing import Any

from test_effect_graph_petri_fidelity import MOUNTAIN, activated, choose, main_phase
from test_effect_graph_petri_leaves import BEAR, CREATURE, creature

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
FLYING_CREATURE = {"kind": "and", "operands": [CREATURE, {"kind": "hasKeyword", "value": "flying"}]}
WARDEN_ABILITY = {
    **activated([{"kind": "payMana", "manaCost": "{1}"}, {"kind": "tap", "object": SELF}],
                [{"kind": "tapPermanent", "permanent": {"kind": "chosenTarget", "id": "target"}}],
                choose("target", {"kind": "permanents", "where": CREATURE}, "chooseTargets")),
    "activationCondition": {"kind": "compare", "operator": ">=", "right": {"kind": "integer", "value": 1}, "left": {
        "kind": "countPermanents", "excludeSource": False, "where": FLYING_CREATURE,
        "player": {"kind": "controllerOf", "object": SELF}}}}
WARDEN = creature("Warden", 1, 3, WARDEN_ABILITY)
GULL = creature("Gull", 1, 1, {"kind": "keywordAbility", "ability": {"kind": "flying"}, "source": SELF})
LEAPER = creature("Leaper", 2, 2, activated([{"kind": "payMana", "manaCost": "{1}"}], [
    {"kind": "grantKeyword", "keyword": "flying", "object": SELF, "duration": {"kind": "untilEndOfCurrentTurn"}}]))


def _ready(net: Any, **tokens: float) -> dict[str, float]:
    return main_phase(net, **{"bf:me:Warden": 1, "mana:me": 2, "creatures:me": 2, "perms:me": 2,
                              "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1, **tokens})


def test_the_ability_waits_for_a_creature_with_flying() -> None:
    net = build_petri_net([WARDEN, GULL, LEAPER, MOUNTAIN], [BEAR])
    tap = [t for t in net.transitions.values() if t.kind == "activate" and t.card == "Warden"]
    assert tap and all(t.guards for t in tap)
    enabled = {t if isinstance(t, str) else t.id for t in net.enabled_transitions(_ready(net, **{"bf:me:Leaper": 1}))}
    assert not any(t.startswith("act:me:Warden") for t in enabled)  # no flyer
    for flyer in ("bf:me:Gull", "tapped:me:Gull", "bf:me:Leaper+flying"):
        enabled = {t if isinstance(t, str) else t.id for t in net.enabled_transitions(_ready(net, **{flyer: 1}))}
        assert any(t.startswith("act:me:Warden") for t in enabled), flyer
    # the opponent's flyer does not count
    enabled = {t if isinstance(t, str) else t.id for t in net.enabled_transitions(
        _ready(net, **{"bf:me:Leaper": 1, "bf:opponent:Gull": 1}))}
    assert not any(t.startswith("act:me:Warden") for t in enabled)
