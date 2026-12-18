"""Memorable names for the AI entrants of a local competition.

Every AI entrant used to be called after its pilot ("Legacy pilot · Playbook v2 · Delver"), so a
field of format pilots read as one name repeated. Each entrant now gets a whimsical name in the
spirit of Magic, never an official character's: "Gobelin Comptable", "Mox de Grand-Mère". The
name is drawn from a hash of the entrant's agent, Playbook variant and deck, so the same entry
keeps its name from one competition to the next, and the next candidate is taken when two entries
of one competition would share a name. The pilot's technical name stays on the entrant
(`pilotName`) for the details.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable

CREATURES = (
    "Gobelin", "Thopter", "Kraken", "Elfe", "Ermite", "Sphinx", "Golem", "Drake", "Hydre",
    "Liche", "Gargouille", "Ours-Hibou", "Squelette", "Djinn", "Wurm", "Satyre", "Nain",
    "Kobold", "Homoncule", "Faune", "Minotaure", "Griffon", "Zombie", "Feu follet", "Myr",
    "Saproling", "Ondin", "Lutin", "Spectre", "Chevalier", "Moine", "Sorcier", "Druide",
    "Mox", "Familier", "Basilic", "Chimère", "Wyverne", "Ogre", "Troll",
)
EPITHETS = (
    "Comptable", "Distrait", "du Brainstorm", "de Grand-Mère", "Philosophe", "en Retraite",
    "Insomniaque", "du Dimanche", "Fiscaliste", "Somnambule", "aux Mille Mulligans",
    "de la Pile", "du Cimetière", "Mélancolique", "Myope", "en Pantoufles", "à Lunettes",
    "du Quatrième Tour", "Sans Mana", "Contrarié", "du Sideboard", "Caféinomane",
    "des Terres Mortes", "au Long Tour", "Bibliothécaire", "de Contrebande", "Poli",
    "Superstitieux", "du Mardi Soir", "Notarial", "à Moustache", "des Bas-Fonds",
    "Procrastinateur", "du Dernier Rang", "Mélomane", "de Garde", "Diplomate",
    "Sentimental", "aux Cartes Cornées", "Imperturbable",
)


def _candidates(identity: str) -> Iterable[str]:
    """Every name, starting at the identity's own: the same identity, the same order."""
    total = len(CREATURES) * len(EPITHETS)
    start = int.from_bytes(hashlib.sha256(identity.encode("utf-8")).digest()[:8], "big") % total
    for offset in range(total):
        index = (start + offset * 7919) % total  # A prime stride: neighbours differ in both words.
        creature, epithet = divmod(index, len(EPITHETS))
        yield f"{CREATURES[creature]} {EPITHETS[epithet]}"


def entrant_name(agent_id: str, playbook: object, deck_id: str, taken: set[str]) -> str:
    """The entry's own name, or the next one still free in this competition."""
    identity = f"{agent_id}|{playbook or ''}|{deck_id}"
    for name in _candidates(identity):
        if name.casefold() not in taken:
            return name
    return f"Entrant {len(taken) + 1}"
