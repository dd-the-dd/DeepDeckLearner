"""Card effects as a resource graph, read from the Engine's canonical rule IR.

`build_effect_graph(deck_a, deck_b)` is a pure function of two compiled
decklists and returns JSON; `analyze_effect_graph(graph)` adds synergies,
chains, anti-synergies, interactions and coverage. See docs/card-effect-graph.md.
"""

from .analysis import analyze_effect_graph
from .graph import build_effect_graph
from .quantities import evaluate_quantity, reveal_until

__all__ = ["analyze_effect_graph", "build_effect_graph", "evaluate_quantity", "reveal_until"]
