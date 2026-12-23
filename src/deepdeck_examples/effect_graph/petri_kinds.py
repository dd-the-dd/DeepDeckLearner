"""Creature kinds and their keywords.

Owns the combat keywords a kind carries, protection, the registry of kinds (`register_kind`) and
the kinds derived from another one (a keyword granted, a pump until end of turn, counters, a
stolen creature), with each kind's lineage and its power and toughness as arc weights.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .petri_net import Guard, Lin, PetriNet
from .petri_zones import BATTLEFIELD_ZONES, BONUS_ZONES, IN_PLAY_ZONES

BLOCKS_ONLY_FLYERS = "blocksOnlyFlyers"
"""The kind's keyword for "can block only creatures with flying" (a `blockRestriction`)."""
DESTROYS_DAMAGED = "destroysDamaged"
"""The kind keyword for "whenever this deals combat damage to a creature, destroy that
creature" (a trigger of its own, `_destroys_damaged`): its strike leaves the creature it hits a
pending destruction (`doom:`, `dooms`)."""
LIFE_ON_DAMAGE = "lifeOnDamage"
"""The kind's keyword for an Aura's "whenever enchanted creature deals damage, you gain that much
life" (`_damage_lifegain`): its combat damage adds to its controller's life, as lifelink does; the
Engine does not show it as a keyword."""
RESTRICTIONS = frozenset({BLOCKS_ONLY_FLYERS, "cantBlock", "cantAttack"})
"""Keywords that keep a creature from blocking or attacking (a malus: an Aura with one goes on the
other side's creature first)."""
COUNTER_DAMAGE = frozenset({"infect", "wither"})
"""Keywords whose damage to a creature is dealt as -1/-1 counters (CR 702.80, 702.90): lasting,
not marked damage. Infect also deals its damage to a player as poison counters."""
ALL_MUST_BLOCK = "allMustBlockIfAble"
"""The kind's keyword for "all creatures able to block it do so" (CR 509.1c, `block_requirements`)."""
MUST_BE_BLOCKED = frozenset({"mustBeBlockedIfAble", ALL_MUST_BLOCK})
"""Block requirements on an attacker (CR 509.1c): it must be blocked if able; all creatures able
to block it do so (`block_requirements`)."""
COMBAT_KEYWORDS = frozenset({"flying", "reach", "menace", "trample", "deathtouch", "lifelink", "firstStrike",
                             "doubleStrike", "vigilance", "haste", "unblockable", "maxOneBlocker", "indestructible",
                             LIFE_ON_DAMAGE,
                             DESTROYS_DAMAGED, *RESTRICTIONS, *COUNTER_DAMAGE, *MUST_BE_BLOCKED})
SHOWN_KEYWORDS = COMBAT_KEYWORDS - {"haste", "unblockable", "maxOneBlocker", LIFE_ON_DAMAGE, DESTROYS_DAMAGED,
                                    *RESTRICTIONS, *MUST_BE_BLOCKED}
"""The kind keywords the Engine lists on a creature (its live stats' `keywords`) and that make a kind
of their own: haste is read with summoning sickness; the others are not keywords the Engine shows."""
GRANTED = {"cantBeBlocked": "unblockable"}
"""IR keywords a grant gives, under the kind's keyword name."""
PROTECTION = "protection:"
"""The prefix of a kind keyword "protection from" colours (CR 702.16): `protection:G`, the colour
letters in WUBRG order. A creature of one of those colours can't block it (CR 702.16e)."""
COLOR_WORDS = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}
"""The IR's colour names (a protection quality) and their mana letters."""


def is_combat_keyword(keyword: str) -> bool:
    """A keyword a creature kind keeps: a combat keyword, or protection from colours."""
    return keyword in COMBAT_KEYWORDS or keyword.startswith(PROTECTION)


def protection_keyword(colors: Iterable[str]) -> str:
    """The kind keyword for protection from these colour letters."""
    return PROTECTION + "".join(c for c in "WUBRG" if c in set(colors))


def protected_colors(keywords: Iterable[str]) -> set[str]:
    """The colour letters a kind's protection keywords cover."""
    return {c for k in keywords if k.startswith(PROTECTION) for c in k[len(PROTECTION):]}


def merged_keywords(keywords: Iterable[str]) -> frozenset[str]:
    """A kind's keywords with its protections from colours as one keyword (`protection:RG` for
    protection from red and from green, gained in either order): one set of qualities, one kind."""
    keywords = set(keywords)
    colors = protected_colors(keywords)
    return frozenset({k for k in keywords if not k.startswith(PROTECTION)} |
                     ({protection_keyword(colors)} if colors else set()))


def has_keyword(keywords: Iterable[str], keyword: str) -> bool:
    """Whether a kind's keywords hold `keyword` (protection from colours: from each of them)."""
    keywords = set(keywords)
    if keyword.startswith(PROTECTION):
        return protected_colors([keyword]) <= protected_colors(keywords)
    return keyword in keywords


STACKED_PROTECTIONS = 2
"""The most colours a creature's protections from its own "the colour of your choice" ability
may cover in the net (each activation a colour): a kind per set of colours, so the bound keeps
the kinds and moves few (16 kinds per creature)."""


def _protection_choices(ability: Mapping[str, Any], effects: Iterable[Any] = ()) -> list[str] | None:
    """The kind keywords an IR `protection` ability may give, one per outcome: protection from
    fixed colours is one keyword; "the color of your choice" (a `chosenColor` quality whose
    decision is a `chooseColor` step of the same `effects`) is one keyword per colour. None when a
    quality is not a colour the net reads (everything, a card type, a filter)."""
    if ability.get("kind") != "protection" or not isinstance(ability.get("from"), list) or not ability["from"]:
        return None
    chosen_ids = {str(e.get("id")) for e in effects if isinstance(e, Mapping) and e.get("kind") == "chooseColor"}
    fixed: set[str] = set()
    chosen = False
    for quality in ability["from"]:
        if isinstance(quality, str) and quality.lower() in COLOR_WORDS:
            fixed.add(COLOR_WORDS[quality.lower()])
        elif isinstance(quality, Mapping) and quality.get("kind") == "chosenColor" and \
                str(quality.get("decisionId")) in chosen_ids:
            chosen = True
        else:
            return None
    options = [fixed | {c} for c in "WUBRG"] if chosen else [fixed]
    return list(dict.fromkeys(protection_keyword(o) for o in options))


MADE_TOKEN: Mapping[str, Any] = {"name": "", "typeLine": "Token Creature", "types": ["Creature"], "rules": []}
"""What the net knows of a creature token a card makes with no kind of its own (`token:card:i`)."""
UNTARGETABLE = frozenset({"hexproof", "shroud"})
"""Keywords that keep another player's spells and abilities from targeting a permanent."""
UNKNOWN_KIND = "unlisted"
"""The kind of a creature on the battlefield that no list names (a card no deck shows): power 0,
its live power carried by the kind's boost."""
UNKNOWN_TOKEN = "unlistedToken"
"""The same for a token no card of the decks makes: dying, it goes nowhere (CR 111.7)."""
UNKNOWN_KINDS = (UNKNOWN_KIND, UNKNOWN_TOKEN)
SELF_PUMP_COPIES = 4
"""A creature's pump on itself is shared over its kind's creatures up to this many (and more)."""


def register_kind(net: PetriNet, side: str, kind: str, *, power: float, toughness: float,
                  keywords: Iterable[str] = (), card: str | None = None) -> str:
    """A creature kind: its tokens move through Untapped (`bf`), `tapped`, `new` (summoning
    sick), Attacking (`atk`, then `struck` between the two hits of double strike, `done` once it
    dealt damage), Blocking, and its DamageMarked place `dmg`."""
    net.kinds[(side, kind)] = {"power": float(power), "toughness": float(max(1.0, toughness)),
                               "keywords": merged_keywords(k for k in keywords if is_combat_keyword(k)),
                               "card": card or (None if kind in UNKNOWN_KINDS else kind),
                               "cardCopy": not kind.startswith("token:") and kind not in UNKNOWN_KINDS,
                               "token": kind.startswith("token:") or kind == UNKNOWN_TOKEN}
    for zone in ("bf", "tapped", "new", "atk", "struck", "done", "blocking", "dmg", *BONUS_ZONES):
        net.place(f"{zone}:{side}:{kind}", "combat" if zone not in {"bf", "tapped", "new"} else "card", side,
                  conserved=zone not in BONUS_ZONES)
    return kind


def in_play_places(net: PetriNet, side: str, kind: str) -> list[str]:
    """The places a creature of `kind` of `side`'s is in while it is on the battlefield: its
    kind's battlefield zones (`IN_PLAY_ZONES`) and the pair places it waits in once blocked
    (made with combat, `add_combat`)."""
    return [*(f"{zone}:{side}:{kind}" for zone in IN_PLAY_ZONES if zone == "bf" or f"{zone}:{side}:{kind}" in net.places),
            *sorted(pair for pair, held in net.pairs.items() if held == (side, kind))]


def same_kind(net: PetriNet, side: str, card: Any, *, token: bool, stolen: bool, keywords: Iterable[str],
              power: float, toughness: float, pumped: bool = False, counted: int = 0) -> str | None:
    """A kind of `side` that is this node of the kind lattice: the same card, token or not,
    stolen or not, the same keywords, power and toughness (reached another way), the same counters
    in its body (`counters_in`: they decide whether it returns), pumped until end of turn or not (`pumped_kind`: a body that is its base kind's again in cleanup is no lasting
    one's, an Aura's)."""
    key = (card, token, stolen, frozenset(keywords), float(power), float(max(1.0, toughness)), pumped)
    for (q, other), info in net.kinds.items():
        if q == side and not info.get("blank") and \
                (info.get("card"), bool(info.get("token")), other.startswith("stolen:"),
                 info["keywords"], info["power"], info["toughness"], bool(info.get("pumped"))) == key and \
                counters_in(net, side, other) == counted:
            return other
    return None


def counters_in(net: PetriNet, side: str, kind: str) -> int:
    """The counters in a kind's body (`counted_kind`: +1/+1, below 0 the -1/-1 ones), its own or
    those of the kind it was derived from: a creature that returned by undying, then gained a
    keyword, still has its counter."""
    info = net.kinds.get((side, kind)) or {}
    return next((int(n) for k in lineage(kind, info) if (n := (net.kinds.get((side, k)) or {}).get("counted"))), 0)


def derive_kind(net: PetriNet, side: str, kind: str, added: Iterable[str], *, power: float, toughness: float) -> str:
    """The kind a creature of `kind` becomes with the keywords `added` (a grant, an Aura) and the
    body `power`/`toughness`: a node of the kind lattice, named `kind+added`. One body, one root
    card and one set of keywords make one kind, whatever order the keywords came in (an Aura on a
    creature that gained a keyword, a keyword gained by an enchanted one): an equal kind already
    made is that kind, its parents joined (`lineage`)."""
    info = net.kinds[(side, kind)]
    keywords = merged_keywords({*info["keywords"], *(k for k in added if is_combat_keyword(k))})
    parents = lineage(kind, info)
    root = parents[-1]
    other = same_kind(net, side, info.get("card"), token=bool(info.get("token")), stolen=kind.startswith("stolen:"),
                      keywords=keywords, power=power, toughness=toughness, pumped=bool(info.get("pumped")),
                      counted=counters_in(net, side, kind))
    if other is not None and other != kind:
        other_info = net.kinds[(side, other)]
        if other_info.get("parents"):
            # its parents, then this way's, the root last
            joined = (*other_info["parents"][:-1], *(k for k in parents if k not in other_info["parents"]))
            other_info["parents"] = (*joined, root) if joined[-1:] != (root,) else joined
        return other
    derived = register_kind(net, side, f"{kind}+{'+'.join(dict.fromkeys(added))}", power=power,
                            toughness=toughness, keywords=keywords, card=info.get("card"))
    net.kinds[(side, derived)].update(cardCopy=info.get("cardCopy", False), token=info.get("token", False),
                                      parents=parents)
    if info.get("pumped"):
        net.kinds[(side, derived)]["pumped"] = True  # still pumped until end of turn
    return derived


def pumped_kind(net: PetriNet, side: str, kind: str, pump: tuple[float, float]) -> str:
    """The kind one creature of `kind` is in while a +X/+Y until end of turn aimed at it alone
    lasts (CR 611.2c, 613.1: the effect is on that object, not on the other creatures of its
    kind): its body raised by the pump, the same keywords and card, its lasting bonuses read from
    the kinds it came from (`lineage`), and its base kind again in cleanup (`base`). Marked
    `pumped`: a further pump on it goes on this kind's bonus places, never on a kind of its own."""
    info = net.kinds[(side, kind)]
    name = f"{kind}+pump{pump[0]:+g}{pump[1]:+g}"
    if (side, name) not in net.kinds or not net.kinds[(side, name)].get("pumped"):
        register_kind(net, side, name, power=info["power"] + pump[0], toughness=info["toughness"] + pump[1],
                      keywords=info["keywords"], card=info.get("card"))
        net.kinds[(side, name)].update(cardCopy=info.get("cardCopy", False), token=info.get("token", False),
                                       parents=lineage(kind, info), base=info.get("base") or kind, pumped=True)
    return name


def counted_kind(net: PetriNet, side: str, kind: str, counters: int) -> str:
    """The kind of a creature of `kind` that entered with `counters` +1/+1 counters (as many as
    the colours spent to cast it), or with -`counters` -1/-1 counters when it is below 0 (persist):
    a kind of its own, its body the card's plus the counters. `uncounted` is `kind`."""
    name = f"{kind} [{counters}]"
    if (side, name) not in net.kinds:
        info = net.kinds[(side, kind)]
        register_kind(net, side, name, power=info["power"] + counters, toughness=info["toughness"] + counters,
                      keywords=info["keywords"], card=info.get("card"))
        net.kinds[(side, name)].update(cardCopy=info.get("cardCopy", False), token=info.get("token", False),
                                       counted=counters, uncounted=kind)
    return name


def _keyword_kind(net: PetriNet, side: str, kind: str, shown: Iterable[str]) -> str:
    """The kind a creature of `kind` is in when the Engine shows it with the keywords `shown`: the
    kind derived from it (a keyword grant, an Aura) whose keywords are the most of its own and the
    shown ones (`SHOWN_KEYWORDS`), without one it is not shown with; `kind` itself when none adds any."""
    info = net.kinds[(side, kind)]
    own, root = info["keywords"], lineage(kind, info)[-1]
    want = own | {k for k in shown if k in SHOWN_KEYWORDS}
    best, rank = kind, (True, len(own), -len(kind))
    for (q, other), other_info in net.kinds.items():
        # derived from the same card's kind, in either order (an Aura on a creature that gained a
        # keyword, a keyword gained by an enchanted one): the one derived from `kind` first
        if q != side or not own < other_info["keywords"] <= want or lineage(other, other_info)[-1] != root:
            continue
        candidate = (kind in lineage(other, other_info), len(other_info["keywords"]), -len(other))
        if candidate > rank or best == kind:
            best, rank = other, candidate
    return best


def lineage(kind: str, info: Mapping[str, Any]) -> tuple[str, ...]:
    """A kind and the kinds it was derived from (a keyword grant, an Aura with keywords): a
    derived creature keeps the bonuses of the kinds it came from, lasting and until end of turn,
    read in place."""
    return (kind, *info.get("parents", ()))


def _lasting(side: str, kind: str, info: Mapping[str, Any], zone: str) -> tuple[tuple[float, str, bool], ...]:
    """A kind's lasting bonus terms: its own place, then its parents' kept out of the relaxed
    bound (exact when fired; counting them in the bound made the proof search 6 times slower)."""
    return tuple((1.0, f"{zone}:{side}:{k}", k != kind) for k in lineage(kind, info))


def power_of(side: str, kind: str, info: Mapping[str, Any]) -> Lin:
    """A kind's power: its body's, its side's anthem, its lasting bonuses and its end-of-turn
    bonuses, its own and its parents' (a pump before a keyword grant moved it to a derived kind
    stays on it: CR 611.2c, the effect follows the object)."""
    return Lin(float(info["power"]), ((1.0, f"anthem:{side}", False), *_lasting(side, kind, info, "boost"),
                                      *_lasting(side, kind, info, "boostEot")))


def toughness_of(side: str, kind: str, info: Mapping[str, Any]) -> Lin:
    """A kind's toughness: its body's, plus its `tough` and `toughEot` places (the live bonus or
    malus the Engine shows, an Aura's toughness, a pump until end of turn)."""
    return Lin(float(info["toughness"]), (*_lasting(side, kind, info, "tough"), *_lasting(side, kind, info, "toughEot")),
               floor=0.0)


def toughness_left(side: str, kind: str, info: Mapping[str, Any]) -> Lin:
    """What damage a creature of a kind still needs to be lethal (CR 704.5g): its toughness less
    the damage marked on each creature of the kind (`dmgEach`: damage to each creature, CR 120.3,
    or what every creature of the kind had marked as the Engine showed it), its own kind's only:
    damage is on the object, and one that changes kind takes its share along as `dmg`
    (`marks_follow`), so a parent's `dmgEach` is the other creatures' left there. The kind's `dmg`
    is the damage on one creature only, on top of that."""
    toughness = toughness_of(side, kind, info)
    return Lin(toughness.const, (*toughness.terms, (-1.0, f"dmgEach:{side}:{kind}", False)), floor=0.0)


ANIMATED = "+creature"
"""The suffix of the kind a noncreature permanent is while it is a creature (`_animation`)."""


def _present(side: str, kind: str) -> Guard:
    """A creature of the kind is on the battlefield, in any of its places there."""
    return Guard(f"bf:{side}:{kind}", ">=", Lin(1.0, tuple((-1.0, f"{z}:{side}:{kind}", False)
                                                        for z in BATTLEFIELD_ZONES if z != "bf"), floor=-1e9))


def _land_aura_kind(land: str, aura: str) -> str:
    """The land of a name an Aura enchants, as a land of its own (`land_attach_variants`)."""
    return f"{land}+{aura}"
