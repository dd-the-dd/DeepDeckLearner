"""The local game formats, and how the Engine is asked to play each one.

Open is a casual two-player format: 20 life, seven-card hands, any card, any number of copies and
any deck or sideboard size. The Engine has no "open" mode; its `free` mode checks no deck. That
mode plays single games only (it refuses `bestOf` 3), so an Open match is one game.
"""

from __future__ import annotations

OPEN = "open"
FORMATS = ("legacy", "commander", OPEN)
FORMAT_ERROR = "Format must be legacy, commander or open."


def engine_mode(game_format: str) -> str:
    """The Engine's `gameMode` for a Learner format."""
    return "free" if game_format == OPEN else game_format
