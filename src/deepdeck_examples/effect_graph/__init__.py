"""Card effects as a resource graph, read from the Engine's canonical rule IR.

`build_effect_graph(deck_a, deck_b)` is a pure function of two compiled
decklists and returns JSON; `analyze_effect_graph(graph)` adds synergies,
chains, anti-synergies, interactions and coverage. See docs/card-effect-graph.md.
"""

import warnings
from pathlib import Path

from .analysis import analyze_effect_graph
from .graph import build_effect_graph
from .quantities import evaluate_quantity, reveal_until

__all__ = ["analyze_effect_graph", "build_effect_graph", "evaluate_quantity", "reveal_until"]


def _warn_stale_extensions() -> None:
    """A module compiled by scripts/build_mypyc.py shadows its source: say so when the source
    is newer, since the old compiled code would run."""
    here = Path(__file__).parent
    for ext in [*here.glob("*.pyd"), *here.glob("*.so")]:
        source = here / (ext.name.split(".")[0] + ".py")
        if source.exists() and source.stat().st_mtime > ext.stat().st_mtime:
            warnings.warn(f"{ext.name} is older than {source.name}: rebuild with scripts/build_mypyc.py "
                          "or remove it with --clean", stacklevel=2)


_warn_stale_extensions()
