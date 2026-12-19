"""CR 603.3: a trigger of mine waiting to go on the stack goes there before I get priority, so the
search never plays a sorcery-speed move of mine (nor passes) before it."""

from __future__ import annotations

from deepdeck_examples.effect_graph.adversarial import Mover
from deepdeck_examples.effect_graph.petri import PetriNet, Transition, const


def _net() -> PetriNet:
    """A land drop that triggers a pump on my creature (it waits on `trig:`), and a sorcery in hand."""
    net = PetriNet(("me", "opponent"))
    for place in ("hand:me:Land", "bf:me:Land", "trig:me:Bird:0", "bf:me:Bird", "bf:me:Bird+flying",
                  "hand:me:Aura", "aura", "phase:me:main1", "phase:me:beginCombat"):
        net.place(place, "test", "me")
    net.add(Transition("land:me:Land", "land", "me", "Land", "play Land", inputs=[("hand:me:Land", const(1))],
                       outputs=[("bf:me:Land", const(1)), ("trig:me:Bird:0", const(1))]))
    net.add(Transition("trigger:me:Bird:0", "trigger", "me", "Bird", "Bird trigger",
                       inputs=[("trig:me:Bird:0", const(1)), ("bf:me:Bird", const(1))],
                       outputs=[("bf:me:Bird+flying", const(1))]))
    net.add(Transition("cast:me:Aura@Bird", "cast", "me", "Aura", "Aura on Bird",
                       inputs=[("hand:me:Aura", const(1))], reads=[("bf:me:Bird", const(1))],
                       outputs=[("aura", const(1))]))
    net.add(Transition("pass:me:main1", "pass", "me", None, "pass", inputs=[("phase:me:main1", const(1))],
                       outputs=[("phase:me:beginCombat", const(1))]))
    return net


def test_a_waiting_trigger_of_mine_goes_first() -> None:
    net = _net()
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    marking = {"hand:me:Land": 1, "hand:me:Aura": 1, "bf:me:Bird": 1, "phase:me:main1": 1}
    before = {steps[-1].transition for steps, _ in mover.moves(marking)}
    assert {"land:me:Land", "cast:me:Aura@Bird", "pass:me:main1"} <= before
    after = net.fire(marking, net.transitions["land:me:Land"])
    assert [steps[-1].transition for steps, _ in mover.moves(after)] == ["trigger:me:Bird:0"]


def test_a_trigger_that_cannot_go_on_the_stack_holds_nothing_up() -> None:
    net = _net()
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    stuck = {"trig:me:Bird:0": 1, "hand:me:Aura": 1, "phase:me:main1": 1}  # no Bird to pump
    assert {steps[-1].transition for steps, _ in mover.moves(stuck)} == {"pass:me:main1"}
