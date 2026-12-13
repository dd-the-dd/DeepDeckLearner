"""Matchup playbooks: the effect-graph matchup analysis compiled offline into small tables
the reference agent reads by lookup (see `compiler` for the content, `runtime` for its use)."""

from .compiler import SCHEMA, compile_playbook, is_stale, playbook_key
from .runtime import (
    LEVERS,
    PlaybookAdvisor,
    PlaybookLibrary,
    PlaybookState,
    PlaybookView,
    apply_overlay,
)

__all__ = [
    "LEVERS",
    "SCHEMA",
    "PlaybookAdvisor",
    "PlaybookLibrary",
    "PlaybookState",
    "PlaybookView",
    "apply_overlay",
    "compile_playbook",
    "is_stale",
    "playbook_key",
]
