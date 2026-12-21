"""The comparator after the game is over: once both views show the same player lost, only who lost
is compared (what the Engine does with the loser's objects afterwards is no play)."""

from __future__ import annotations

from deepdeck_examples.effect_graph.comparator import compare


def test_a_lost_game_compares_only_who_lost() -> None:
    predicted = {"lost:opponent": 1.0, "bf:opponent:Aura": 1.0, "life:opponent": -3.0}
    observed = {"lost:opponent": 1.0, "gy:opponent:Aura": 1.0, "life:opponent": -1.0}
    assert compare(predicted, observed) == []
    assert [d.quantity for d in compare({**predicted, "lost:opponent": 0.0}, observed)] == \
        ["bf:opponent:Aura", "gy:opponent:Aura", "life:opponent", "lost:opponent"]
