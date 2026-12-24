"""Memorable characters for the AI entrants of a local competition.

Every AI entrant used to be called after its pilot ("Legacy pilot · Playbook v2 · Delver"), so a
field of format pilots read as one name repeated. Each entrant is now a little character
(`entrant_persona`): a country for a small flag, one of that country's official languages, a first
name, a family name and a whimsical nickname in that language ("Gontran Lefèvre « Gobelin
Comptable »"), and a portrait seed the app turns into a drawn player portrait
(`PlayerPortrait.tsx`). `englishName` is the same character read in English: the nickname
translated, the names romanized.

All of it comes from a hash of the entrant's agent, Playbook variant and deck, so the same entry
keeps its character from one competition to the next; the next nickname is taken when two entries
of one competition would share one. The pilot's technical name stays on the entrant (`pilotName`).
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from .competition_name_data import (
    COUNTRY_LANGUAGES,
    COUNTRY_NAMES,
    FAMILY_FIRST,
    LANGUAGE_NAMES,
    NAMES,
)

COUNTRIES = tuple(COUNTRY_LANGUAGES)


def _hash(identity: str) -> int:
    return int.from_bytes(hashlib.sha256(identity.encode("utf-8")).digest()[:8], "big")


def _entries(text: str) -> list[tuple[str, str]]:
    """The (native, English) forms of a list; a name without a bar reads the same in both."""
    pairs = (entry.strip().partition("|") for entry in text.split(","))
    return [(native, english or native) for native, _, english in pairs]


def _full_name(first: str, last: str, nickname: str, quotes: tuple[str, str], swap: bool) -> str:
    person = f"{last} {first}" if swap else f"{first} {last}"
    return f"{person} {quotes[0]}{nickname}{quotes[1]}"


def entrant_persona(
    agent_id: str, playbook: object, deck_id: str, taken: set[str], *, rename: bool = True
) -> dict[str, object]:
    """The entry's character, stable for the same agent, variant and deck. `name` is free in this
    competition (`taken` holds the casefolded names and nicknames in use); without `rename` only
    the look is drawn."""
    identity = f"{agent_id}|{playbook or ''}|{deck_id}"
    seed = _hash(f"persona|{identity}")
    country = COUNTRIES[seed % len(COUNTRIES)]
    persona: dict[str, object] = {"country": country, "portrait": seed % 2**31}
    if not rename:
        return persona

    def draw(part: str, count: int) -> int:
        return _hash(f"{part}|{identity}") % count

    languages = COUNTRY_LANGUAGES[country]
    language = languages[draw("language", len(languages))]
    names = NAMES[language]
    woman = draw("gender", 2) == 1
    firsts = _entries(names["women"] if woman else names["men"])
    lasts = _entries(names.get("last_women", names["last"]) if woman else names["last"])
    nicknames = _entries(names["nicknames"])
    first_start = draw("first", len(firsts))
    last_start = draw("last", len(lasts))
    nickname_start = draw("nickname", len(nicknames))
    # A free nickname first; a large field may share one, but never a whole name.
    choices = [
        (nicknames[(nickname_start + n) % len(nicknames)],
         firsts[(first_start + f) % len(firsts)], lasts[(last_start + k) % len(lasts)])
        for f in range(len(firsts)) for k in range(len(lasts)) for n in range(len(nicknames))
    ]
    native = {
        choice: _full_name(choice[1][0], choice[2][0], choice[0][0], ("« ", " »"),
                           language in FAMILY_FIRST)
        for choice in choices
    }
    chosen = next((c for c in choices if c[0][0].casefold() not in taken), None) or next(
        (c for c in choices if native[c].casefold() not in taken), choices[0]
    )
    nickname, first, last = chosen
    persona.update(
        language=LANGUAGE_NAMES[language],
        firstName=first[0],
        lastName=last[0],
        nickname=nickname[0],
        name=native[chosen],
        englishName=_full_name(first[1], last[1], nickname[1], ("“", "”"), False),
    )
    return persona


def seat_title(seat: dict[str, Any]) -> str:
    """A player as the table's title shows them: the name, then the country."""
    country = COUNTRY_NAMES.get(str((seat.get("persona") or {}).get("country")))
    name = str(seat.get("displayName") or seat["name"])
    return f"{name} ({country})" if country else name


def name_table_players(seats: list[dict[str, Any]]) -> None:
    """Give every unnamed player of a local table a character, as in a tournament.

    The AI's is drawn afresh for each game, never from its deck or agent: a character that came
    back with the same deck would give the deck away. Yours stays the same from game to game.
    """
    taken: set[str] = set()
    for seat in seats:
        if seat.get("displayName") or (
            seat.get("kind") == "human" and seat["name"] != "You"
        ):
            continue
        identity = str(seat["agentId"]) if seat.get("kind") == "human" else uuid.uuid4().hex
        persona = entrant_persona(identity, None, "table", taken)
        name = str(persona["name"])
        taken |= {name.casefold(), str(persona["nickname"]).casefold()}
        # A random seat picks its agent when the game starts: every candidate wears the character.
        for option in [seat, *seat.get("agentPool", [])]:
            option.update(displayName=name, persona=persona)
