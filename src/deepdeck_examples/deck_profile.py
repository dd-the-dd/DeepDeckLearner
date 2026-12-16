"""A deck's structural profile from its composition alone: mana resilience, exposure to land
disruption, and the ways it wins. No match and no Engine: exact hypergeometric odds over the
decklist, read from the Engine IR of each card.

Grid step 4 (`docs/science-journal.md`, "Regime grid"). Quantities:

- **Land kinds.** Each land is reduced to the mana it adds (0, 1 or 2), whether Wasteland can
  hit it (a basic, or a fetch that can find a basic of the deck, is safe) and whether it is a
  fetch (a Stifle target). Mana creatures and rocks are counted apart and left out of the odds.
- **Key mana K.** The mana the deck's spells need: the 95th percentile of the cheapest way to
  cast each spell copy (hard cost, alternative cost, delve, miracle, a hand ability), among the
  copies at most ``CHEAT_ABOVE``; bigger cards are meant to be cheated in.
- **Mana on turn t.** One land a turn, the best lands first (most mana, then Wasteland-safe, then
  not a fetch). Cards seen: 7 plus one a turn, the first draw skipped on the play. The law of the
  lands seen is multivariate hypergeometric; the odds below are exact sums over it.
- **P(stuck below N mana on turn N)**, the curve-out odds, and the **dead-draw share**: lands
  beyond K + 1 among the cards seen by turn 6.
- **Land disruption**, each as P(K mana by turn K + 1) under one hit, against P(K mana on turn K)
  untouched (one land a turn leaves no spare mana on curve, so every hit costs at least a turn
  unless the deck has spare lands): Wasteland destroys our best nonbasic land in play; Rishadan
  Port taps our best land; Daze asks for one more mana; Stifle counters one fetch.
- **Ways to win**, counted from the IR: combat (creatures cast normally, evasion), creatures cheated
  in (reanimation), tokens, planeswalkers, repeated damage, one-shot damage to players, an
  alternative win ("you win the game").

Simplifications: no mulligan; no card draw or selection (Brainstorm and Ponder find lands the
odds do not see); lands that enter tapped, mana creatures, rocks and one-shot mana (Lotus Petal,
Dark Ritual) are not in the odds (all are counted and named); the opponent's disruption arrives
once, and we play our best lands first without hiding them from Wasteland.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from deepdeck_agent import Card

from .combat_game import repeated_damage
from .effect_graph.cast_profile import LAND_COLORS, cast_profile, parse_cost, subtypes
from .strategic_graph import combat_keywords

CHEAT_ABOVE = 6
"""Spells whose cheapest cost is above this are cheated in (reanimated, put in play), not cast."""
KEY_SHARE = 0.95
"""Share of the castable spell copies the key mana K pays for."""
OPENING_HAND = 7
FLOOD_TURN = 6
EVASION = frozenset({"flying", "trample", "menace", "cantbeblocked", "shadow", "horsemanship",
                     "swampwalk", "islandwalk", "forestwalk", "mountainwalk", "plainswalk"})
SCENARIOS = ("wasteland", "port", "daze", "stifle")


def _walk(value: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _rules(card: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [r for r in card.get("rules") or [] if isinstance(r, Mapping)]


def _kinds(value: Any) -> set[str]:
    return {str(n.get("kind")) for n in _walk(value)}


def _front(type_line: Any) -> str:
    return str(type_line or "").split("//")[0]


def main_deck(cards: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """One entry per physical card of the main deck (the cache lists every copy)."""
    main = []
    for card in cards:
        if card.get("isSideboard") or str(card.get("section", "main")) in {"sideboard", "considering"}:
            continue
        definition = card.get("definition", card)
        main.append(definition if isinstance(definition, Mapping) else card)
    return main


# -- lands ------------------------------------------------------------------------------------


@dataclass(frozen=True, order=True)
class LandKind:
    value: int
    """Mana it adds each turn (0, 1 or 2)."""
    basic: bool
    """Wasteland cannot hit it: a basic, or a fetch that can find one of the deck's basics."""
    fetch: bool
    """It cracks for a land: a Stifle target."""

    def preference(self) -> tuple[int, int, int]:
        """Lands played first: most mana, then Wasteland-safe, then not a fetch."""
        return (-self.value, -int(self.basic), int(self.fetch))


def is_land(card: Mapping[str, Any]) -> bool:
    return "Land" in _front(card.get("typeLine"))


def _fetch_targets(card: Mapping[str, Any]) -> tuple[set[str], bool] | None:
    """The land subtypes a fetch finds, and whether it finds any basic; None if not a fetch."""
    for rule in _rules(card):
        if rule.get("kind") != "activatedAbility":
            continue
        kinds = _kinds(rule)
        if not {"library", "moveCards", "sacrificePermanent"} <= kinds:
            continue
        nodes = list(_walk(rule))
        types = {str(n.get("value")) for n in nodes if n.get("kind") == "subtypeContains"}
        basic = any(n.get("kind") == "typeLineContains" and "Basic" in str(n.get("value")) for n in nodes)
        return types, basic
    return None


def land_kind(card: Mapping[str, Any], basic_types: set[str]) -> LandKind:
    """`basic_types`: the land subtypes of the deck's basics (Island, Swamp...)."""
    type_line = _front(card.get("typeLine"))
    fetch = _fetch_targets(card)
    if fetch is not None:
        types, any_basic = fetch
        return LandKind(1, any_basic or bool(types & basic_types), True)
    supply = (cast_profile(card).get("mana") or {}).get("units") or []
    makes_mana = bool(supply) or any(r.get("kind") == "manaAbility" for r in _rules(card))
    value = min(2, len(supply)) if supply else int(makes_mana)
    return LandKind(value, "Basic" in type_line, False)


def land_colors(card: Mapping[str, Any], fetchable: Mapping[str, str]) -> str:
    """The colours a land can make; a fetch makes the colours of the lands it finds."""
    fetch = _fetch_targets(card)
    if fetch is not None:
        types, any_basic = fetch
        found = {c for t in types for c in fetchable.get(t, "")}
        if any_basic:
            found |= {c for t, colors in fetchable.items() if t in LAND_COLORS for c in colors}
        return "".join(sorted(found))
    units = (cast_profile(card).get("mana") or {}).get("units") or []
    colors = {c for u in units for c in ("WUBRG" if u == "*" else u) if c in "WUBRG"}
    if not colors and any(r.get("kind") == "manaAbility" for r in _rules(card)):
        identity = card.get("colorIdentity") or []
        chooses = "chooseCommanderColor" in _kinds(_rules(card))
        colors = set("WUBRG") if chooses and not identity else {str(c) for c in identity}
    return "".join(sorted(colors))


def enters_tapped(card: Mapping[str, Any]) -> bool:
    return bool((cast_profile(card).get("mana") or {}).get("tapped"))


# -- spells -----------------------------------------------------------------------------------


def cheapest_cost(card: Mapping[str, Any]) -> int:
    """The least mana a spell can be cast for: hard cost, an alternative cost, delve (generic
    paid from the graveyard), miracle, or an ability played from hand (cycling, a spirit guide)."""
    profile = cast_profile(card)
    cost = profile["cost"]
    options = [int(cost["total"])]
    options += [int(a["mana"]["total"]) for a in profile.get("alternativeCosts") or []]
    if profile.get("delve"):
        options.append(sum(cost["pips"].values()))
    for rule in _rules(card):
        ability = rule.get("ability") or {}
        if rule.get("kind") == "keywordAbility" and ability.get("kind") == "miracle":
            options += [parse_cost(n.get("manaCost"))["total"] for n in _walk(ability) if n.get("kind") == "payMana"]
        if rule.get("activationZone") == "hand":
            options.append(0)
    return min(options)


def mana_role(card: Mapping[str, Any]) -> str | None:
    """"permanent" (a creature or rock that taps for mana), "oneShot" or "ritual"."""
    kind = (cast_profile(card).get("mana") or {}).get("kind")
    if kind in {"oneShot", "ritual"}:
        return str(kind)
    if any(r.get("kind") == "manaAbility" for r in _rules(card)):
        return "permanent"
    return None


def _reanimates(card: Mapping[str, Any]) -> bool:
    """Puts a card from a graveyard onto the battlefield (Reanimate, Animate Dead, Goryo's)."""
    return any(
        r.get("kind") in {"spellAbility", "triggeredAbility"}
        and {"moveCards", "battlefield"} <= _kinds(r) and bool(_kinds(r) & {"graveyard", "anyGraveyard"})
        for r in _rules(card)
    )


def reanimation_cards(cards: Iterable[Mapping[str, Any]]) -> set[str]:
    """Names of the cards that put a card from a graveyard onto the battlefield."""
    return {str(c.get("name")) for c in cards if _reanimates(c)}


def _uses_graveyard(card: Mapping[str, Any]) -> bool:
    """Feeds on its controller's graveyard: reanimation, delve, cards leaving the graveyard."""
    if _reanimates(card) or cast_profile(card).get("delve"):
        return True
    return bool(_kinds(_rules(card)) & {"cardsLeftGraveyard", "escape", "flashback"})


def _makes_tokens(card: Mapping[str, Any]) -> bool:
    return "createTokens" in _kinds(_rules(card))


def _burns_players(card: Mapping[str, Any]) -> bool:
    """A one-shot spell that deals damage to or drains a player (Fireblast, Tendrils)."""
    for rule in _rules(card):
        if rule.get("kind") != "spellAbility":
            continue
        for node in _walk(rule):
            if node.get("kind") in {"dealDamage", "loseLife"}:
                target = node.get("recipient") or node.get("player") or {}
                if isinstance(target, Mapping) and target.get("kind") in {"opponentsOf", "eachOpponent", "chosenTarget",
                                                                           "chosenTargets", "targetPlayer"}:
                    return True
    return False


def disruptor_kind(card: Mapping[str, Any]) -> str | None:
    """What a card does to the opponent's mana or graveyard, read from its IR: "wasteland"
    (destroys a land), "port" (taps a land), "daze" (counters unless they pay), "stifle"
    (counters an ability, a fetch) or "graveyardHate" (exiles from a graveyard)."""
    profile = cast_profile(card)
    if profile.get("counters") == "abilities":
        return "stifle"
    if profile.get("counterTax"):
        return "daze"
    for rule in _rules(card):
        nodes = list(_walk(rule))
        kinds = {str(n.get("kind")) for n in nodes}
        lands = any(n.get("kind") == "cardTypeContains" and n.get("value") == "Land" for n in nodes)
        if "destroyPermanent" in kinds and lands and rule.get("kind") == "activatedAbility":
            return "wasteland"
        if "tapPermanent" in kinds and lands and rule.get("kind") == "activatedAbility":
            return "port"
        if {"moveCards", "exile"} <= kinds and kinds & {"graveyard", "anyGraveyard"}:
            return "graveyardHate"
    return None


def _power(card: Mapping[str, Any]) -> int:
    try:
        return max(0, int(card.get("power") or 0))
    except (TypeError, ValueError):
        return 0


# -- exact odds -------------------------------------------------------------------------------


def cards_seen(turn: int, on_play: bool = True) -> int:
    """Opening hand plus one draw a turn; the player on the play skips the first draw."""
    return OPENING_HAND + turn - (1 if on_play else 0)


@dataclass(frozen=True)
class ManaBase:
    """The lands of a deck as counts per kind, against the rest of the cards."""

    kinds: tuple[tuple[LandKind, int], ...]
    size: int

    @property
    def lands(self) -> int:
        return sum(n for _, n in self.kinds)

    def laws(self, seen: int) -> list[tuple[tuple[int, ...], float]]:
        return _laws(self, seen)

    def mana(self, counts: Sequence[int], turn: int, scenario: str | None = None) -> int:
        """Mana on `turn` with `counts` lands of each kind seen, after one hit of `scenario`."""
        seen = sorted((kind for (kind, _), n in zip(self.kinds, counts, strict=True) for _ in range(n)),
                      key=LandKind.preference)
        played = seen[:turn]
        if scenario == "wasteland":
            targets = [k for k in played if not k.basic and k.value > 0]
            if targets:
                played.remove(max(targets, key=lambda k: k.value))
        elif scenario == "stifle":
            fetches = [k for k in played if k.fetch]
            if fetches:
                played.remove(fetches[0])
        mana = sum(k.value for k in played)
        if scenario == "port" and played:
            mana -= max(k.value for k in played)
        return mana

    def p_mana(self, need: int, turn: int, *, on_play: bool = True, scenario: str | None = None) -> float:
        """P(at least `need` mana from lands on `turn`); Daze asks for one more."""
        need += 1 if scenario == "daze" else 0
        return sum(p for counts, p in self.laws(cards_seen(turn, on_play)) if self.mana(counts, turn, scenario) >= need)

    def p_lands(self, low: int, high: int, seen: int) -> float:
        """P(low <= lands among `seen` cards <= high)."""
        return sum(p for counts, p in self.laws(seen) if low <= sum(counts) <= high)

    def expected_excess(self, keep: int, seen: int) -> float:
        """E[lands beyond `keep`] among `seen` cards."""
        return sum(p * max(0, sum(counts) - keep) for counts, p in self.laws(seen))


@lru_cache(maxsize=256)
def _laws(base: ManaBase, seen: int) -> list[tuple[tuple[int, ...], float]]:
    """Multivariate hypergeometric law of the lands of each kind among `seen` cards."""
    seen = min(seen, base.size)
    others = base.size - base.lands
    whole = math.comb(base.size, seen)
    sizes = [n for _, n in base.kinds]
    laws: list[tuple[tuple[int, ...], float]] = []

    def rec(i: int, left: int, counts: list[int], weight: int) -> None:
        if i == len(sizes):
            if left <= others:
                laws.append((tuple(counts), weight * math.comb(others, left) / whole))
            return
        for k in range(min(sizes[i], left) + 1):
            rec(i + 1, left - k, [*counts, k], weight * math.comb(sizes[i], k))

    rec(0, seen, [], 1)
    return laws


# -- the profile ------------------------------------------------------------------------------


@dataclass
class DeckProfile:
    name: str
    size: int
    lands: int
    basics: int
    fetches: int
    wasteland_safe: int
    big_lands: int
    no_mana_lands: int
    tapped_lands: int
    colors: dict[str, int]
    mana_permanents: int
    one_shot_mana: int
    rituals: int
    curve: dict[int, int]
    key_mana: int
    cheated: int
    stuck: dict[int, float]
    keepable: float
    dead_draws: float
    on_curve: float
    one_late: float
    disruption: dict[str, float]
    color_by_two: dict[str, float]
    win_paths: dict[str, Any] = field(default_factory=dict)
    graveyard_cards: int = 0
    disruptors: dict[str, int] = field(default_factory=dict)
    """Copies of the cards that attack the opponent's mana or graveyard, by `disruptor_kind`."""
    sentence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


def _percentile(values: Sequence[int], share: float) -> int:
    ordered = sorted(values)
    if not ordered:
        return 0
    return ordered[min(len(ordered) - 1, math.ceil(share * len(ordered)) - 1)]


def profile_deck(name: str, cards: Sequence[Mapping[str, Any]], *, opponents: int = 1) -> DeckProfile:
    """`cards`: the compiled main deck, one entry per physical card (`main_deck`)."""
    commander = [c for c in cards if c.get("isCommander")]
    library = [c for c in cards if not c.get("isCommander")]
    lands = [c for c in library if is_land(c)]
    spells = [c for c in library if not is_land(c)] + commander
    basic_types = {t for c in lands if "Basic" in _front(c.get("typeLine")) for t in subtypes(_front(c.get("typeLine")))}
    kinds = Counter(land_kind(c, basic_types) for c in lands)
    base = ManaBase(tuple(sorted(kinds.items())), len(library))

    fetchable: dict[str, str] = {}
    for c in lands:
        if _fetch_targets(c) is None:
            for t in subtypes(_front(c.get("typeLine"))):
                fetchable[t] = "".join(sorted(set(fetchable.get(t, "")) | set(land_colors(c, {}))))
    pips: Counter[str] = Counter()
    for c in spells:
        cost = parse_cost(c.get("manaCost"))
        if cheapest_cost(c) < cost["total"] or cost["total"] > CHEAT_ABOVE:
            continue  # pitched, delved or cheated in: its pips are not what the lands must pay
        for color, n in cost["pips"].items():
            if color in "WUBRG":
                pips[color] = max(pips[color], n)
    sources = {color: sum(1 for c in lands if color in land_colors(c, fetchable)) for color in sorted(pips)}
    whole2 = cards_seen(2)
    color_by_two = {
        color: round(1 - math.comb(base.size - n, whole2) / math.comb(base.size, whole2), 3) for color, n in sources.items()
    }

    costs = [cheapest_cost(c) for c in library if not is_land(c)]
    castable = [x for x in costs if x <= CHEAT_ABOVE]
    key = max(1, _percentile(castable, KEY_SHARE))
    roles = Counter(mana_role(c) for c in spells)
    stuck = {n: round(1 - base.p_mana(n, n), 3) for n in range(1, max(4, key) + 1)}
    on_curve = base.p_mana(key, key)
    disruption = {s: round(base.p_mana(key, key + 1, scenario=s), 3) for s in SCENARIOS}
    flood_seen = cards_seen(FLOOD_TURN)

    creatures = [c for c in spells if "Creature" in _front(c.get("typeLine"))]
    fighters = [c for c in creatures if cheapest_cost(c) <= CHEAT_ABOVE or c.get("isCommander")]
    keyworded = [combat_keywords(Card(dict(c))) for c in fighters]
    burn = [c for c in spells if _burns_players(c)]
    repeated = [r for c in spells if (r := repeated_damage(Card(dict(c)), opponents))]
    paths: dict[str, Any] = {
        "combat": {"creatures": len(fighters), "power": sum(_power(c) for c in fighters),
                   "evasive": sum(1 for k in keyworded if k & EVASION),
                   "haste": sum(1 for k in keyworded if "haste" in k)},
        "cheat": {"enablers": sum(1 for c in spells if _reanimates(c)),
                  "targets": sum(1 for c in creatures if cheapest_cost(c) > CHEAT_ABOVE)},
        "tokens": sum(1 for c in spells if _makes_tokens(c)),
        "repeatedDamage": sorted({reason for _, reason in repeated}),
        "burn": len(burn),
        "planeswalkers": sum(1 for c in spells if "Planeswalker" in _front(c.get("typeLine"))),
        "alternativeWin": sorted({str(c.get("name")) for c in spells if "winGame" in _kinds(_rules(c))}),
    }
    profile = DeckProfile(
        name=name, size=len(cards), lands=len(lands),
        basics=sum(1 for c in lands if "Basic" in _front(c.get("typeLine"))),
        fetches=sum(n for k, n in kinds.items() if k.fetch),
        wasteland_safe=sum(n for k, n in kinds.items() if k.basic),
        big_lands=sum(n for k, n in kinds.items() if k.value >= 2),
        no_mana_lands=sum(n for k, n in kinds.items() if k.value == 0),
        tapped_lands=sum(1 for c in lands if enters_tapped(c)),
        colors=sources, mana_permanents=roles["permanent"], one_shot_mana=roles["oneShot"], rituals=roles["ritual"],
        curve=dict(sorted(Counter(min(x, 7) for x in costs).items())), key_mana=key,
        cheated=sum(1 for x in costs if x > CHEAT_ABOVE),
        stuck=stuck, keepable=round(base.p_lands(2, 5, OPENING_HAND), 3),
        dead_draws=round(base.expected_excess(key + 1, flood_seen) / flood_seen, 3),
        on_curve=round(on_curve, 3), one_late=round(base.p_mana(key, key + 1), 3), disruption=disruption, color_by_two=color_by_two,
        win_paths=paths, graveyard_cards=sum(1 for c in spells if _uses_graveyard(c)),
        disruptors=dict(sorted(Counter(k for c in cards if (k := disruptor_kind(c))).items())),
    )
    profile.sentence = describe(profile)
    return profile


# -- the plain sentence -----------------------------------------------------------------------


def _pct(p: float) -> str:
    return f"{round(100 * p)}%"


def _n(count: int, noun: str, plural: str | None = None) -> str:
    return f"{count} {noun if count == 1 else plural or noun + 's'}"


def _drop(profile: DeckProfile, scenario: str) -> float:
    return profile.on_curve - profile.disruption[scenario]


def _land_words(p: DeckProfile) -> str:
    parts = []
    if p.fetches:
        parts.append(_n(p.fetches, "fetch", "fetches"))
    if p.basics:
        parts.append(_n(p.basics, "basic"))
    if p.big_lands:
        parts.append(_n(p.big_lands, "land") + " making 2 mana")
    if p.no_mana_lands:
        parts.append(f"{p.no_mana_lands} making none")
    return f"{p.lands} lands" + (f" ({', '.join(parts)})" if parts else "")


def _paths_words(p: DeckProfile) -> str:
    paths = p.win_paths
    words = []
    combat = paths["combat"]
    if combat["creatures"]:
        evasive = f", {combat['evasive']} evasive" if combat["evasive"] else ""
        words.append(f"combat ({_n(combat['creatures'], 'creature')}{evasive})")
    cheat = paths["cheat"]
    if cheat["enablers"] and cheat["targets"]:
        words.append(f"reanimating {_n(cheat['targets'], 'big creature')} with {_n(cheat['enablers'], 'spell')}")
    for card in paths["alternativeWin"]:
        words.append(f"{card}'s alternative win")
    if paths["planeswalkers"]:
        words.append(_n(paths["planeswalkers"], "planeswalker"))
    if paths["tokens"] >= 3 or paths["tokens"] and not words:
        words.append(f"tokens ({_n(paths['tokens'], 'card')})")
    for reason in paths["repeatedDamage"]:
        words.append(reason)
    if paths["burn"]:
        words.append(f"direct damage ({_n(paths['burn'], 'spell')})")
    if not words:
        return "no way to win the composition can read"
    return ", ".join(words[:-1]) + (" and " if len(words) > 1 else "") + words[-1]


def describe(p: DeckProfile) -> str:
    """One plain sentence a player can check against the list."""
    key = p.key_mana
    mana = _n(key, "mana", "mana")
    head = (f"{p.name} plays {_land_words(p)} for spells that need up to {mana}: on the play it has "
            f"{mana} on turn {key} in {_pct(p.on_curve)} of games")
    extra = []
    if p.mana_permanents:
        extra.append(f"{_n(p.mana_permanents, 'mana creature or rock', 'mana creatures or rocks')} not counted")
    if p.one_shot_mana + p.rituals:
        extra.append(f"{p.one_shot_mana + p.rituals} one-shot mana spells not counted")
    if p.tapped_lands:
        extra.append(f"{_n(p.tapped_lands, 'land')} entering tapped not counted")
    head += f" ({'; '.join(extra)})" if extra else ""
    worst = min(SCENARIOS, key=lambda s: p.disruption[s])
    names = {"wasteland": "a Wasteland", "port": "a Rishadan Port", "daze": "paying for a Daze",
             "stifle": "a Stifle on a fetch"}
    hurts = (f"Against {names[worst]} it still has {mana} by turn {key + 1} in {_pct(p.disruption[worst])} of games, "
             f"its worst land disruption (untouched: {_pct(p.one_late)})")
    if p.lands and p.wasteland_safe < p.lands and worst != "wasteland":
        hurts += (f"; Wasteland costs it {round(100 * (p.one_late - p.disruption['wasteland']))} points, "
                  f"{p.wasteland_safe} of {p.lands} lands being safe")
    flood = f"; {_pct(p.dead_draws)} of its first {cards_seen(FLOOD_TURN)} cards are surplus lands"
    graveyard = f"; {p.graveyard_cards} cards feed on the graveyard" if p.graveyard_cards >= 4 else ""
    return f"{head}. {hurts}{flood}{graveyard}. It wins by {_paths_words(p)}."


def profile_table(profiles: Iterable[DeckProfile]) -> list[str]:
    """Markdown rows for the journal."""
    rows = ["| Deck | Lands (fetch/basic/2-mana) | K | K on turn K | K by K+1 | Wasteland | Port | Daze | Stifle "
            "| Stuck <2 on T2 | Surplus lands | Ways to win |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in profiles:
        paths = p.win_paths
        ways = []
        if paths["combat"]["creatures"]:
            ways.append(f"combat {paths['combat']['creatures']}")
        if paths["cheat"]["enablers"] and paths["cheat"]["targets"]:
            ways.append(f"reanimate {paths['cheat']['enablers']} for {paths['cheat']['targets']}")
        if paths["tokens"]:
            ways.append(f"tokens {paths['tokens']}")
        if paths["repeatedDamage"]:
            ways.append(f"repeated {len(paths['repeatedDamage'])}")
        if paths["burn"]:
            ways.append(f"burn {paths['burn']}")
        if paths["planeswalkers"]:
            ways.append(f"walkers {paths['planeswalkers']}")
        ways += [f"alt win ({c})" for c in paths["alternativeWin"]]
        d = p.disruption
        rows.append(
            f"| {p.name} | {p.lands} ({p.fetches}/{p.basics}/{p.big_lands}) | {p.key_mana} | {_pct(p.on_curve)} "
            f"| {_pct(p.one_late)} "
            f"| {_pct(d['wasteland'])} | {_pct(d['port'])} | {_pct(d['daze'])} | {_pct(d['stifle'])} "
            f"| {_pct(p.stuck.get(2, 0.0))} | {_pct(p.dead_draws)} | {', '.join(ways)} |"
        )
    return rows
