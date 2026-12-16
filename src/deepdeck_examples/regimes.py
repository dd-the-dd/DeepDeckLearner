"""Game regimes: the general state of a game that decides what matters right now.

A race without blockers is one game; a board where neither side can attack is another, where the
first player to find a removal spell, an evasive threat or more cards wins. Players feel these
shifts; this module names them, detects them from the visible board and explains them in one
plain sentence. See `docs/science-journal.md`, "Game regimes".

Everything is read from the observation the agent receives and the cards' Engine IR (keywords,
triggers, static abilities), never from card text. Combat sizes come from the strategic graph's
own combat helpers, so a regime agrees with how the agent already blocks and attacks.

The detector is deliberately simple and ordered: the first regime whose signals hold wins.
Its thresholds are named constants, so a misclassified position points at one number.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from deepdeck_agent import Card, Game

from .strategic_graph import _can_combat_block, combat_keywords

DEVELOPMENT_TURNS = 2
"""Rounds (each player's turns) during which an empty board still counts as the opening."""
FAST_CLOCK = 3
"""A clock that kills in this many of its owner's turns or fewer is urgent."""
RACE_HORIZON = 6
"""A side whose attackers kill within this many turns is racing."""
OPEN_SHARE = 0.5
"""Share of a side's power that must get through blockers for the race to be open."""


@dataclass(frozen=True)
class RegimeSpec:
    """What a regime is: the short-term objective, the card families it raises and lowers,
    and how games enter and leave it ("combat" marks a transition a combat step causes)."""

    name: str
    label: str
    objective: str
    raises: tuple[str, ...]
    lowers: tuple[str, ...]
    enters: tuple[tuple[str, bool], ...]
    leaves: tuple[tuple[str, bool], ...]


REGIMES: dict[str, RegimeSpec] = {
    spec.name: spec
    for spec in (
        RegimeSpec(
            "development", "Opening",
            "Make land drops, build mana and see more cards; no threat matters yet.",
            ("land", "ramp", "card_flow", "cheap_threat"),
            ("removal", "counter"),
            (("the game starts", False),),
            (("a creature or an engine lands", False), ("a turn passes with an empty board", False)),
        ),
        RegimeSpec(
            "open_race", "Open race",
            "Deal damage faster than you take it; every point counts, blockers hardly matter.",
            ("threat", "haste", "evasion", "burn", "removal_of_blocker"),
            ("card_flow", "slow_value"),
            (("attackers outnumber or outsize the blockers", True),),
            (("blockers arrive and absorb most of the damage", True), ("a side is dead", True)),
        ),
        RegimeSpec(
            "contested_race", "Race through blockers",
            "Win the exchanges: remove the key blocker, attack where trades favour you.",
            ("removal", "evasion", "pump", "bigger_threat"),
            ("small_ground_creature",),
            (("blockers arrive but some damage still gets through", True),),
            (("the last attacker is walled", True), ("the blockers fall", True)),
        ),
        RegimeSpec(
            "ground_stall", "Ground stall",
            "Neither side can attack: the first to find a breaker wins (removal, evasion, "
            "card draw and searches gain value).",
            ("card_draw", "search", "removal", "evasion", "alternate_win"),
            ("ground_creature", "cheap_threat"),
            (("both sides' attackers are walled by the other's blockers", True),),
            (("an evasive threat, a removal spell or a mass pump breaks the wall", True),),
        ),
        RegimeSpec(
            "awaiting_answer", "Waiting for an answer",
            "A threat we cannot block or race kills us soon: find the specific answer, buy time "
            "until then.",
            ("removal", "search", "card_draw", "chump_blocker", "life_gain"),
            ("slow_value", "own_threat"),
            (("an evasive or oversized threat starts hitting us", True),
             ("a lock piece resolves", False)),
            (("the threat is answered", False), ("we race it after all", True)),
        ),
        RegimeSpec(
            "combo_imminent", "Combo imminent",
            "A side can win this turn or next with pieces in play: the combo player protects "
            "and assembles, the other disrupts now.",
            ("counter", "discard", "removal_of_piece", "protection", "search"),
            ("threat", "slow_value"),
            (("the last piece but one lands", False),),
            (("a piece is answered", False), ("the combo resolves", False)),
        ),
        RegimeSpec(
            "value_engine", "Value engine",
            "A permanent makes value every turn or every spell: its owner feeds it, the other "
            "side must remove it or race it.",
            ("engine_fuel", "protection", "removal_of_engine"),
            ("one_shot_value",),
            (("a repeating engine resolves", False),),
            (("the engine is removed", False), ("a race starts", True)),
        ),
        RegimeSpec(
            "attrition", "Attrition",
            "Boards are empty past the opening: card advantage and threats that demand an "
            "answer decide the game.",
            ("card_advantage", "resilient_threat", "two_for_one"),
            ("narrow_answer",),
            (("both sides' creatures are traded off or swept", True),),
            (("a threat sticks", False),),
        ),
    )
}


@dataclass(frozen=True)
class Regime:
    name: str
    side: str
    """"us", "them" or "both": whose situation it is (whose combo, whose engine, who waits)."""
    sentence: str
    signals: Mapping[str, Any] = field(default_factory=dict)

    @property
    def spec(self) -> RegimeSpec:
        return REGIMES[self.name]


# -- signals read from the IR ------------------------------------------------------------------


def _effects(node: Any) -> Iterable[Mapping[str, Any]]:
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, Mapping):
            if isinstance(item.get("kind"), str):
                yield item
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


REPEATING_EVENTS = frozenset({"spellCast", "spellCopied", "stepBegan", "attacks", "creatureAttacks",
                              "permanentEnteredBattlefield", "landPlayed"})


GAIN_WORDS = {"createTokens": "tokens", "drawCards": "cards", "dealDamage": "damage to opponents",
              "loseLife": "opponents lose life"}
EVENT_WORDS = {"spellCast": "spell cast", "spellCopied": "spell copied", "stepBegan": "turn",
               "attacks": "attack", "creatureAttacks": "attack",
               "permanentEnteredBattlefield": "permanent entering", "landPlayed": "land played"}


def _gains(effects: Any) -> set[str]:
    """The value an ability's effects make for its controller: tokens, cards, or damage and
    life loss aimed at opponents (a cost to ourselves, The One Ring's burden, is no gain)."""
    found = set()
    for effect in _effects(effects):
        kind = effect.get("kind")
        if kind in {"createTokens", "drawCards"}:
            found.add(kind)
        elif kind in {"dealDamage", "loseLife"}:
            target = effect.get("recipient") or effect.get("player") or {}
            if isinstance(target, Mapping) and target.get("kind") in {"opponentsOf", "eachOpponent"}:
                found.add(kind)
    return found


def engine_of(card: Card) -> str | None:
    """Why a permanent is a value engine, from its IR, or None.

    - a trigger on a repeating event (a spell cast, each upkeep, each attack, each land) that makes
      tokens, draws, deals damage or loses the opponent life (Talrand, Guttersnipe, Young
      Pyromancer, Witherbloom Apprentice);
    - an activated ability that draws without sacrificing the source (The One Ring);
    - a static permission to cast spells without paying their mana cost (Zaffai, Aluren).
    """
    for rule in card.rules:
        if not isinstance(rule, Mapping):
            continue
        kind = rule.get("kind")
        if kind == "triggeredAbility":
            event = rule.get("event") or {}
            events = {str(e.get("kind")) for e in _effects(event)} & REPEATING_EVENTS
            gains = _gains(rule.get("effects"))
            if events and gains:
                return f"makes {GAIN_WORDS[sorted(gains)[0]]} on each {EVENT_WORDS[sorted(events)[0]]}"
        elif kind == "activatedAbility":
            costs = {c.get("kind") for c in rule.get("costs") or [] if isinstance(c, Mapping)}
            if "drawCards" in _gains(rule.get("effects")) and "sacrificePermanent" not in costs:
                return "draws cards every turn"
        elif kind == "staticAbility":
            for modifier in rule.get("modifiers") or []:
                if isinstance(modifier, Mapping) and modifier.get("kind") == "castingPermission" \
                        and modifier.get("withoutPayingManaCost"):
                    return "casts spells for free"
    return None


def _creatures(cards: Sequence[Card]) -> list[Card]:
    return [c for c in cards if c.is_type("Creature") and c.power > 0]


def _ready(cards: Sequence[Card]) -> list[Card]:
    """The same creatures untapped: a regime is about the next combats, not this instant."""
    return [Card({**c.raw, "tapped": False}) for c in cards]


@dataclass(frozen=True)
class Pressure:
    """What one side's creatures do to the other's life over the next turns."""

    through: int
    """Damage a turn from attackers no blocker can stop for good."""
    turns: int
    """Turns to kill once chump blocks are spent (99: never)."""
    held: int
    """Power of attackers a blocker holds: it survives the block or trades with the attacker."""
    hitters: tuple[Card, ...] = ()


def _holds(blocker: Card, attacker: Card) -> bool:
    """The blocker stops this attacker every turn: it survives, or the exchange kills the attacker."""
    if not _can_combat_block(blocker, attacker):
        return False
    attack, block = combat_keywords(attacker), combat_keywords(blocker)
    if "trample" in attack and attacker.power > blocker.toughness:
        return False
    survives = blocker.toughness > attacker.power and "deathtouch" not in attack
    trades = blocker.power >= attacker.toughness or "deathtouch" in block
    return survives or (trades and "indestructible" not in attack)


def pressure(attackers: Sequence[Card], defenders: Sequence[Card], life: int) -> Pressure:
    """Greedy and explainable: each defender holds at most one attacker (biggest first); the
    attackers left over hit, and the defenders left over chump block the biggest of them once."""
    attackers = sorted(_ready(attackers), key=lambda c: -c.power)
    free = _ready(defenders)
    held = 0
    hitters: list[Card] = []
    for attacker in attackers:
        holder = next((d for d in sorted(free, key=lambda d: d.power + d.toughness) if _holds(d, attacker)), None)
        if holder is not None:
            free.remove(holder)
            held += attacker.power
        else:
            hitters.append(attacker)
    through = sum(c.power * (2 if "doublestrike" in combat_keywords(c) else 1) for c in hitters)
    if through <= 0:
        return Pressure(0, 99, held, ())
    chumps = [d for d in free if any(_can_combat_block(d, a) for a in hitters)]
    remaining, turns = max(1, life), 0
    while remaining > 0 and turns < 99:
        turns += 1
        blocked = sorted(hitters, key=lambda c: -c.power)[:len(chumps)]
        chumps = chumps[len(blocked):]
        remaining -= through - sum(c.power for c in blocked)
    return Pressure(through, turns, held, tuple(hitters))


def _plural(cards: Sequence[Card], one: str, many: str) -> str:
    return one if len({c.name for c in cards}) == 1 and len(cards) == 1 else many


def _clock_words(who: str, through: int, turns: int, whom: str) -> str:
    if through <= 0:
        return f"{who} cannot get damage through"
    return f"{who} deal {through} a turn and kill {whom} in {turns} turn{'s' if turns > 1 else ''}"


def _names(cards: Sequence[Card], limit: int = 2) -> str:
    names = list(dict.fromkeys(c.name for c in sorted(cards, key=lambda c: -c.power)))
    return " and ".join(names[:limit]) + (" and more" if len(names) > limit else "")


def damage_to_deal(game: Game) -> int:
    """Life the opponents still have in total: 20 in a duel, 120 at a 40-life table of three."""
    return sum(max(0, p.life) for p in game.opponents)


# -- the detector ------------------------------------------------------------------------------


def detect_regime(game: Game, *, combo_pieces: Mapping[str, str] | None = None) -> Regime:
    """The regime of `game` from its viewer's side, with a one-sentence explanation.

    `combo_pieces` names cards that complete an unbounded loop when all are on one battlefield
    (card name -> its loop's id), as `effect_graph.loops.find_loops` gives them for a deck.
    """
    me, opponents = game.me, game.opponents
    ours = _creatures(me.battlefield)
    theirs = [c for p in opponents for c in _creatures(p.battlefield)]
    our_power = sum(c.power for c in ours)
    their_power = sum(c.power for c in theirs)
    opponent_life = min((p.life for p in opponents), default=20)
    ours_push = pressure(ours, theirs, opponent_life)
    theirs_push = pressure(theirs, ours, me.life)
    our_through, their_through = ours_push.through, theirs_push.through
    our_turns, their_turns = ours_push.turns, theirs_push.turns
    our_engines = [(c, why) for c in me.battlefield if (why := engine_of(c))]
    their_engines = [(c, why) for p in opponents for c in p.battlefield if (why := engine_of(c))]
    rounds = math.ceil(max(1, game.turn) / max(1, len(game.players)))
    signals = {
        "round": rounds, "ourPower": our_power, "theirPower": their_power,
        "ourThrough": our_through, "theirThrough": their_through,
        "ourTurnsToKill": our_turns, "theirTurnsToKill": their_turns,
        "damageToDeal": damage_to_deal(game),
        "ourEngines": [c.name for c, _ in our_engines], "theirEngines": [c.name for c, _ in their_engines],
    }

    def regime(name: str, side: str, sentence: str) -> Regime:
        return Regime(name, side, sentence, signals)

    # 1. A loop whose pieces are all on one battlefield wins now.
    if combo_pieces:
        for side, cards in (("us", me.battlefield), ("them", [c for p in opponents for c in p.battlefield])):
            present: dict[str, set[str]] = {}
            for card in cards:
                if card.name in combo_pieces:
                    present.setdefault(combo_pieces[card.name], set()).add(card.name)
            for loop_id, names in present.items():
                needed = {n for n, i in combo_pieces.items() if i == loop_id}
                if len(names) >= max(1, len(needed) - 1):
                    who = "We" if side == "us" else "They"
                    missing = sorted(needed - names)
                    state = (f"are one piece ({missing[0]}) short of" if missing else "can go off now with")
                    return regime("combo_imminent", side,
                                  f"{who} {state} an unbounded loop: {', '.join(sorted(names | needed))}.")
    # 2. A threat we can neither block nor outrace.
    if their_through > 0 and their_turns <= FAST_CLOCK and their_turns < our_turns:
        hitters = list(theirs_push.hitters)
        return regime(
            "awaiting_answer", "us",
            f"Their {_names(hitters)} {_plural(hitters, 'deals', 'deal')} {their_through} a turn that our blockers "
            "cannot hold, and kill us in "
            f"{their_turns} turn{'s' if their_turns > 1 else ''}, before we can win the race: we need an "
            "answer, and cards that find one are worth more.")
    if our_through > 0 and our_turns <= FAST_CLOCK and our_turns < their_turns:
        hitters = list(ours_push.hitters)
        return regime(
            "awaiting_answer", "them",
            f"Our {_names(hitters)} {_plural(hitters, 'kills', 'kill')} them in {our_turns} "
            f"turn{'s' if our_turns > 1 else ''} and they cannot hold it: they need an answer; we keep up "
            "protection and pressure.")
    # 3. A race: damage gets through on at least one side within the horizon.
    racing = [(s, through, power) for s, through, power, turns in
              (("us", our_through, our_power, our_turns), ("them", their_through, their_power, their_turns))
              if through > 0 and turns <= RACE_HORIZON]
    if racing:
        side = "both" if len(racing) == 2 else racing[0][0]
        open_race = all(through >= OPEN_SHARE * power for _, through, power in racing)
        if open_race:
            return regime(
                "open_race", side,
                f"Damage gets through: {_clock_words('we', our_through, our_turns, 'them')}, "
                f"{_clock_words('they', their_through, their_turns, 'us')}. "
                "The faster clock wins; blockers hardly matter.")
        return regime(
            "contested_race", side,
            f"Blockers absorb most attacks (we push {our_through} of {our_power}, they push {their_through} of "
            f"{their_power}): removing the key blocker or attacking in the air decides the race.")
    # 4. An engine that makes value every turn or every spell.
    if our_engines or their_engines:
        side = "both" if our_engines and their_engines else "us" if our_engines else "them"
        card, why = (our_engines or their_engines)[0]
        owner = "Our" if our_engines else "Their"
        follow = {"us": "we feed it and protect it", "them": "we must remove it or race it",
                  "both": "both sides have one: the bigger engine wins unless it is removed"}[side]
        return regime("value_engine", side, f"{owner} {card.name} {why}: {follow}.")
    # 5. Creatures on both sides, none can attack.
    if ours and theirs:
        return regime(
            "ground_stall", "both",
            f"Our {_names(ours)} and their {_names(theirs)} wall each other: nobody can attack. "
            "The first to find a breaker (removal, a flier, more cards) wins, so draw and search "
            "gain value.")
    if rounds <= DEVELOPMENT_TURNS:
        return regime("development", "both",
                      "The opening: land drops, mana and card flow come first; nothing threatens yet.")
    if not ours and not theirs:
        return regime("attrition", "both",
                      "Boards are empty past the opening: card advantage and threats that demand an "
                      "answer decide the game.")
    side = "us" if ours else "them"
    return regime("development", side,
                  "Creatures are down but none can attack yet: keep developing.")


def combo_pieces_of(definitions: Mapping[str, Mapping[str, Any]], copies: Mapping[str, int]) -> dict[str, str]:
    """Card name -> loop id for every unbounded loop the effect graph finds in a deck."""
    from .effect_graph.loops import find_loops

    pieces: dict[str, str] = {}
    for index, loop in enumerate(find_loops(definitions, copies)):
        for name in loop.cards():
            pieces.setdefault(name, f"loop{index}")
    return pieces
