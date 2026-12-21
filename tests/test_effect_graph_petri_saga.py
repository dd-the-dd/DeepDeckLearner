"""A Saga (CR 714): a lore counter as it enters and at each precombat main phase, the chapter
it reaches triggers, and it is sacrificed after its last chapter, from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}


def chapter(numbers: list[int], amount: int) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF,
            "event": {"kind": "sagaChapterReached", "object": SELF,
                      "chapters": [{"kind": "integer", "value": n} for n in numbers]},
            "effects": [{"kind": "gainLife", "player": YOU, "amount": {"kind": "integer", "value": amount}}]}


SAGA: dict[str, Any] = {
    "name": "Chronicle", "typeLine": "Enchantment — Saga", "manaCost": "{1}{W}", "rules": [
        {"kind": "rulesMarker", "marker": "sagaProgression", "source": SELF, "finalChapter": {"kind": "integer", "value": 3}},
        chapter([1, 2], 1), chapter([3], 5)]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
LORE = "lore:me:Chronicle"


def test_a_saga_reads_its_chapters_and_is_sacrificed_after_the_last() -> None:
    net = build_petri_net([SAGA] * 10 + [BEAR] * 10, [BEAR] * 20)
    early, last = "trig:me:Chronicle:1", "trig:me:Chronicle:2"
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Chronicle": 1, "mana:me": 2, "mana:me:W": 2})
    cast = next(t.id for t in net.transitions.values() if t.kind == "cast" and t.card == "Chronicle")
    entered = net.fire(marking, cast)
    assert entered[f"{LORE}:1"] == 1 and entered[early] == 1  # chapter 1 triggers as it enters
    # its controller's next precombat main phase: chapter 2, then chapter 3
    turn = {**entered, early: 0, "phase:me:main1": 0, "phase:me:draw": 1}
    second = net.fire(turn, "pass:me:draw")
    assert second[f"{LORE}:2"] == 1 and not second.get(f"{LORE}:1") and second[early] == 1 and not second.get(last)
    third = net.fire({**second, early: 0, "phase:me:main1": 0, "phase:me:draw": 1}, "pass:me:draw")
    assert third[f"{LORE}:3"] == 1 and third[last] == 1 and not third.get(early)
    # held while its last chapter is on the stack, sacrificed once it resolved
    sacrifice = net.transitions["saga:me:Chronicle:sacrificed"]
    assert not net.enabled(third, sacrifice)
    done = net.settle(net.fire(third, "trigger:me:Chronicle:2"))
    assert done["lifeGained:me"] == 5 and not done.get("bf:me:Chronicle") and done["gy:me:Chronicle"] == 1
