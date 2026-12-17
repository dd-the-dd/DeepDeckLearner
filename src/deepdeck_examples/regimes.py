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

from .combat_game import (
    NEVER,
    Body,
    Lock,
    bodies,
    combat_clock,
    coupled_race,
    forced_defense,
    lock_piece,
    p_answer,
    side_clocks,
)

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
            "forced_defense", "Forced defense",
            "We win the exchanges, but any attack that gains something leaves too few blockers home: "
            "the counterattack would kill us. Hold the ground until the attack is safe.",
            ("blocker", "life_gain", "removal", "fog", "vigilance"),
            ("haste", "card_flow"),
            (("our life falls below what our home blockers can protect", True),),
            (("a removal or a new blocker makes an attack safe", False), ("their attackers die in blocks", True)),
        ),
        RegimeSpec(
            "lock", "Lock",
            "Our damage is zero because of one permanent of theirs: the game is a race to draw an "
            "answer to it before their clock runs out.",
            ("removal_of_piece", "search", "card_draw", "evasion"),
            ("ground_creature", "slow_value"),
            (("a blocker or lock piece walls every attacker we have", True),),
            (("the piece is removed", False), ("we find a way around it", False)),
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
    return [c for c in cards if c.is_type("Creature")]


def _ready(cards: Sequence[Card]) -> list[Card]:
    """The same creatures untapped: a regime is about the next combats, not this instant."""
    return [Card({**c.raw, "tapped": False}) for c in cards]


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


def _turns(n: int) -> str:
    return "never" if n >= NEVER else f"in {n} turn{'s' if n > 1 else ''}"


def _bodies_names(items: Sequence[Body], limit: int = 2) -> str:
    counts: dict[str, int] = {}
    for b in sorted(items, key=lambda b: -b.power):
        counts[b.name] = counts.get(b.name, 0) + 1
    names = [f"{n} {name}" if n > 1 else name for name, n in counts.items()]
    return " and ".join(names[:limit]) + (" and more" if len(names) > limit else "")


def _owned(owner: str, name: str) -> str:
    """"Their One Ring", not "Their The One Ring"."""
    return f"{owner} {name[4:] if name.startswith('The ') else name}"


def _other_clock(who: str, turns: int, killer_turns: int) -> str:
    """The losing side's clock: none, slower, or as fast but the other side strikes first."""
    subject = {"our": "we have", "their": "they have"}[who]
    if turns >= NEVER:
        return f"{subject} no clock"
    tie = ", and the other side strikes first" if turns == killer_turns else ""
    return f"{who} clock needs {turns} turn{'s' if turns > 1 else ''}{tie}"


def detect_regime(game: Game, *, combo_pieces: Mapping[str, str] | None = None,
                  answers: int | None = None, library: int | None = None) -> Regime:
    """The regime of `game` from its viewer's side, with a one-sentence explanation.

    `combo_pieces` names cards that complete an unbounded loop when all are on one battlefield
    (card name -> its loop's id), as `effect_graph.loops.find_loops` gives them for a deck.
    `answers` is how many cards in our library answer the threat or the lock piece, and
    `library` its size (default: the library the observation shows); with them the sentence
    gives P_answer, the chance to draw an answer before it is too late.
    """
    me, opponents = game.me, game.opponents
    ours = bodies(_ready(_creatures(me.battlefield)))
    theirs = bodies(_ready([c for p in opponents for c in _creatures(p.battlefield)]))
    our_power = sum(b.power for b in ours)
    their_power = sum(b.power for b in theirs)
    to_deal = damage_to_deal(game) or 20
    our_clock = combat_clock(ours, theirs, to_deal)
    their_clock = combat_clock(theirs, ours, me.life)
    our_paths = side_clocks(me.battlefield, [c for p in opponents for c in p.battlefield], to_deal,
                            len(opponents))
    their_paths = side_clocks([c for p in opponents for c in p.battlefield], me.battlefield, me.life, 1)
    our_t, their_t = our_paths.turns, their_paths.turns
    we_win_race = our_t < their_t or (our_t == their_t and game.is_my_turn)
    our_engines = [(c, why) for c in me.battlefield if (why := engine_of(c))]
    their_engines = [(c, why) for p in opponents for c in p.battlefield if (why := engine_of(c))]
    rounds = math.ceil(max(1, game.turn) / max(1, len(game.players)))
    library_size = library if library is not None else len(me.zone("library"))
    signals: dict[str, Any] = {
        "round": rounds, "ourPower": our_power, "theirPower": their_power,
        "ourDamage": our_clock.damage, "theirDamage": their_clock.damage,
        "ourClock": our_t, "theirClock": their_t,
        "ourFastestPath": our_paths.fastest.path, "theirFastestPath": their_paths.fastest.path,
        "damageToDeal": to_deal, "weAreActive": game.is_my_turn,
        "ourEngines": [c.name for c, _ in our_engines], "theirEngines": [c.name for c, _ in their_engines],
    }

    def regime(name: str, side: str, sentence: str) -> Regime:
        return Regime(name, side, sentence, signals)

    def answer_odds(turns: int) -> str:
        if answers is None or library_size <= 0:
            return ""
        draws = max(0, turns - 1)
        chance = p_answer(library_size, answers, draws)
        signals["pAnswer"] = round(chance, 3)
        return (f" We have {chance:.0%} to draw one of our {answers} answers in the {draws} "
                f"draw{'s' if draws != 1 else ''} before then.")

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
    # 2. A clock we can neither block nor outrace: the game is a race to the answer.
    if their_t <= FAST_CLOCK and not we_win_race:
        path = their_paths.fastest
        what = (f"Their {_bodies_names(their_clock.hitters)} put{'s' if len(their_clock.hitters) == 1 else ''} "
                f"{their_clock.damage} a turn through our blockers"
                if path.path == "combat" else _owned("Their", path.reason))
        return regime(
            "awaiting_answer", "us",
            f"{what}, killing us {_turns(their_t)}, while {_other_clock('our', our_t, their_t)}: we need an "
            f"answer, and cards that find one are worth more.{answer_odds(their_t)}")
    if our_t <= FAST_CLOCK and we_win_race:
        path = our_paths.fastest
        what = (f"Our {_bodies_names(our_clock.hitters)} put{'s' if len(our_clock.hitters) == 1 else ''} "
                f"{our_clock.damage} a turn through their blockers"
                if path.path == "combat" else _owned("Our", path.reason))
        return regime(
            "awaiting_answer", "them",
            f"{what}, killing them {_turns(our_t)}, while {_other_clock('their', their_t, our_t)}: they need "
            "an answer; we keep up protection and pressure.")
    # 3. Forced defense: the attack we would make lets the counterattack kill us.
    for side, mine, yours, my_life, your_life in (("us", ours, theirs, me.life, to_deal),
                                                  ("them", theirs, ours, to_deal, me.life)):
        wanted = forced_defense(mine, yours, my_life, your_life)
        if wanted is None:
            continue
        signals["forcedAttack"] = [str(b) for b in wanted.combat.attackers]
        signals["riposte"] = wanted.riposte.through
        if side == "us":
            sentence = (f"Attacking with {_bodies_names(wanted.combat.attackers, 3)} would deal "
                        f"{wanted.combat.through}, but their counterattack of {wanted.riposte.through} "
                        f"would then kill us at {me.life} life: we keep blockers home until a removal "
                        "or a new blocker makes the attack safe.")
        else:
            sentence = (f"They would win the exchanges, but any attack leaves them too few blockers: "
                        f"our counterattack of {wanted.riposte.through} would kill them. They must sit back; "
                        "we keep enough attackers to make that threat real.")
        return regime("forced_defense", side, sentence)
    # 4. A race: damage gets through on at least one side within the horizon.
    racing = [(s, clock, power) for s, clock, power in
              (("us", our_clock, our_power), ("them", their_clock, their_power))
              if clock.damage > 0 and clock.turns <= RACE_HORIZON]
    if racing:
        side = "both" if len(racing) == 2 else racing[0][0]
        race = coupled_race(ours, theirs, me.life, to_deal, we_start=game.is_my_turn)
        signals["raceWinner"] = race.winner
        verdict = {"us": f"we win it in {race.turns} of our turns",
                   "them": f"they win it in {race.turns} of their turns",
                   None: "nobody wins it soon"}[race.winner]
        if all(clock.damage >= OPEN_SHARE * power for _, clock, power in racing):
            return regime(
                "open_race", side,
                f"Damage gets through: {_clock_words('we', our_clock.damage, our_clock.turns, 'them')}, "
                f"{_clock_words('they', their_clock.damage, their_clock.turns, 'us')}. "
                f"The faster clock wins; with the counterattack counted, {verdict}.")
        return regime(
            "contested_race", side,
            f"Blockers absorb most attacks (we push {our_clock.damage} of {our_power}, they push "
            f"{their_clock.damage} of {their_power}): removing the key blocker or attacking in the air "
            f"decides the race; with the counterattack counted, {verdict}.")
    # 5. An engine that makes value every turn or every spell.
    if our_engines or their_engines:
        side = "both" if our_engines and their_engines else "us" if our_engines else "them"
        card, why = (our_engines or their_engines)[0]
        owner = "Our" if our_engines else "Their"
        follow = {"us": "we feed it and protect it", "them": "we must remove it or race it",
                  "both": "both sides have one: the bigger engine wins unless it is removed"}[side]
        return regime("value_engine", side, f"{_owned(owner, card.name)} {why}: {follow}.")
    our_attackers = [b for b in ours if b.can_attack]
    their_attackers = [b for b in theirs if b.can_attack]
    # 6. Creatures on both sides, no damage gets through either way.
    if our_attackers and their_attackers and our_clock.damage == 0 and their_clock.damage == 0:
        key = lock_piece(ours, theirs, to_deal)
        breaker = f" Removing their {key.piece.name} would let {key.damage_without} through." if key else ""
        return regime(
            "ground_stall", "both",
            f"Our {_bodies_names(ours)} and their {_bodies_names(theirs)} wall each other: nobody can "
            "attack. The first to find a breaker (removal, a flier, more cards) wins, so draw and "
            f"search gain value.{breaker}")
    # 7. One side walled by one permanent while the other does not need to attack.
    for side, attackers, walls, life in (("us", ours, theirs, to_deal), ("them", theirs, ours, me.life)):
        piece: Lock | None = lock_piece(attackers, walls, life)
        if piece is None:
            continue
        signals["lockPiece"] = piece.piece.name
        clock = their_t if side == "us" else our_t
        if side == "us":
            return regime("lock", "us",
                          f"{_owned('Their', piece.piece.name)} stops every attack we have; without it {piece.damage_without} "
                          "would get through. The game is a race to an answer"
                          + (f" before their clock ({_turns(clock)})." if clock < NEVER else
                             ", with no clock against us.")
                          + (answer_odds(clock) if clock < NEVER else ""))
        return regime("lock", "them",
                      f"{_owned('Our', piece.piece.name)} stops every attack they have: they need an answer to it.")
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
