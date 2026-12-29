"""A playout makes every choice a resolved spell leaves (`TurnTree.pioche`), and goes on into the next turn."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.proof_search import AndOrSearch
from deepdeck_examples.effect_graph.turn_tree import Partie, TurnTree
from deepdeck_examples.effect_graph.win_share import WinShare

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "token_names_ir.json").read_text(encoding="utf-8"))["cards"]
FOREST = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
DECK = [CARDS["Badgermole Cub"], FOREST] * 4


@pytest.mark.parametrize("side", ["me", "opponent"])
def test_the_land_to_earthbend_is_chosen_and_the_turns_go_on(side: str) -> None:
    net = build_petri_net(DECK, DECK)
    root = net.settle(initial_marking(net, active=side, step="main2", life=20) | {
        f"bf:{side}:Forest": 2.0, f"earthReq:{side}": 1.0, f"earthSize:{side}": 1.0,
        **{f"lib:{q}": 20.0 for q in ("me", "opponent")}, **{f"lib:{q}:Forest": 20.0 for q in ("me", "opponent")}})
    tree = TurnTree(WinShare(AndOrSearch(net, "me")), Counter(), DECK, DECK)
    tree.compte(root)
    game = Partie(tree, root, lambda: (root, {q: ["Forest"] * 20 for q in ("me", "opponent")}), 3)
    while game.avance():
        pass
    assert len(game.bouts) == 3
    assert not any(end.get(f"earthReq:{side}") for end in game.bouts)
