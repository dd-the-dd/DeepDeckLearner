"""Example pilots. They load when first asked for: reading a card (`deck_insights.card_links`) needs none of them."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .alexios import AlexiosAgent
    from .configuration import alexios_config, forge_reference_config, random_config
    from .forge_reference import ForgeReferenceAgent, ForgeReferenceProfile, build_forge_reference_agent  # isort: skip
    from .random_baseline import build_random_agent

__all__ = [
    "AlexiosAgent",
    "ForgeReferenceAgent",
    "ForgeReferenceProfile",
    "alexios_config",
    "build_forge_reference_agent",
    "build_random_agent",
    "forge_reference_config",
    "random_config",
]

_HOME = {"AlexiosAgent": "alexios", "alexios_config": "configuration", "random_config": "configuration", "build_random_agent": "random_baseline",
         "forge_reference_config": "configuration"}

if not TYPE_CHECKING:  # a type checker still sees which modules and names exist
    def __getattr__(name: str) -> Any:
        if name not in __all__:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        from importlib import import_module

        return getattr(import_module(f".{_HOME.get(name, 'forge_reference')}", __name__), name)
