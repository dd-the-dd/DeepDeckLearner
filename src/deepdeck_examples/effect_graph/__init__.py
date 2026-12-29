"""Card effects as a resource graph, read from the Engine's canonical rule IR.

`build_effect_graph(deck_a, deck_b)` is a pure function of two compiled
decklists and returns JSON; `analyze_effect_graph(graph)` adds synergies,
chains, anti-synergies, interactions and coverage. See docs/card-effect-graph.md.
"""

import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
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

_HOME = {"analyze_effect_graph": "analysis", "build_effect_graph": "graph", "evaluate_quantity": "quantities", "reveal_until": "quantities"}

if not TYPE_CHECKING:  # a type checker still sees which modules and names exist
    def __getattr__(name: str) -> Any:
        """Its functions load when first asked for: the reading of one card needs only a few of the modules."""
        if name not in _HOME:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        from importlib import import_module

        return getattr(import_module(f".{_HOME[name]}", __name__), name)
