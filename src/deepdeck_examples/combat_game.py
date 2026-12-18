"""The combat game: clocks from attackers against the best blocks, with the counterattack.

Quantities (see `docs/science-journal.md`, "Regime grid"):

- **D**, the damage a side gets through per turn against the defender's best blocks: the value
  of a small min-max game, the attacker picks who attacks, the defender picks the blocks.
- **T**, the clock: the turns that damage needs to take the defender's life (``NEVER`` when
  nothing gets through). A plain ``ceil(V / D)`` when the boards do not change; the simulation
  below also spends chump blocks and removes the creatures that die in trades.
- **The counterattack.** Creatures that attack stay tapped through the opponent's next turn
  (unless they have vigilance), so they cannot block. Attacking with ``S`` changes the
  opponent's clock: ``T_a`` recomputed against the creatures left home. A side is in **forced
  defense** when it has a profitable attack but every profitable attack lets the counterattack
  kill it next turn.
- **Several ways to win.** A side's effective clock is the fastest of its paths: combat, a
  combo whose pieces are on the battlefield, repeated damage to every opponent.
- **P_answer** ``= 1 - C(N - a, n) / C(N, n)``: the chance to draw one of ``a`` answers in ``n``
  draws from ``N`` cards.

Simplifications, named so a wrong call points at one of them:

- one blocker per attacker (no double blocks; menace attackers count as unblockable);
- abilities other than combat keywords are ignored (no pump, no tricks, no damage prevention);
- summoning sickness is ignored: the clock is about the next combats, not this instant;
- the attacker picks its attack greedily each turn; exhaustive up to ``ENUMERATION_LIMIT``
  attackers, nested "keep the best blockers home" subsets beyond.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Any

from deepdeck_agent import Card

from .strategic_graph import combat_keywords

NEVER = 99
"""A clock that never kills."""
ENUMERATION_LIMIT = 7
"""Attackers up to which every attack subset is tried."""
HORIZON = 12
"""Turns a clock simulation looks ahead; slower clocks fall back to ``ceil(V / D)``."""


@dataclass(frozen=True)
class Body:
    """A creature reduced to what combat reads: power, toughness and combat keywords."""

    name: str
    power: int
    toughness: int
    keywords: frozenset[str] = frozenset()

    @classmethod
    def of(cls, card: Card) -> Body:
        return cls(card.name, max(0, card.power), max(0, card.toughness), frozenset(combat_keywords(card)))

    def has(self, keyword: str) -> bool:
        return keyword in self.keywords

    @property
    def can_attack(self) -> bool:
        return self.power > 0 and not self.has("defender")

    @property
    def can_block_at_all(self) -> bool:
        return not self.has("cantblock")

    @property
    def worth(self) -> int:
        """Material value for trades: a bigger body is worth more."""
        return self.power + self.toughness

    def __str__(self) -> str:
        return f"{self.name} {self.power}/{self.toughness}"


def bodies(cards: Iterable[Card]) -> list[Body]:
    return [Body.of(c) for c in cards if c.is_type("Creature")]


def can_block(blocker: Body, attacker: Body) -> bool:
    if not blocker.can_block_at_all or attacker.has("cantbeblocked") or attacker.has("menace"):
        return False
    if attacker.has("flying") and not (blocker.has("flying") or blocker.has("reach")):
        return False
    return not (blocker.has("canblockonlyflying") and not attacker.has("flying"))


def _lethal_to(source: Body, target: Body) -> bool:
    if target.has("indestructible") or source.power <= 0:
        return False
    return source.power >= target.toughness or source.has("deathtouch")


def exchange(attacker: Body, blocker: Body) -> tuple[bool, bool]:
    """(attacker dies, blocker dies) when ``blocker`` blocks ``attacker`` alone."""
    a_first = attacker.has("firststrike") or attacker.has("doublestrike")
    b_first = blocker.has("firststrike") or blocker.has("doublestrike")
    a_kills, b_kills = _lethal_to(attacker, blocker), _lethal_to(blocker, attacker)
    if a_first and not b_first and a_kills:
        return False, True
    if b_first and not a_first and b_kills:
        return True, False
    return b_kills, a_kills


def unblocked_damage(attacker: Body) -> int:
    return attacker.power * (2 if attacker.has("doublestrike") else 1)


def blocked_damage(attacker: Body, blocker: Body) -> int:
    """Damage that tramples over ``blocker``."""
    if not attacker.has("trample"):
        return 0
    needed = 1 if attacker.has("deathtouch") else blocker.toughness
    return max(0, unblocked_damage(attacker) - needed)


@dataclass(frozen=True)
class Combat:
    """One combat: who attacked, how the defender blocked, what died, what got through."""

    attackers: tuple[Body, ...]
    blocks: tuple[tuple[Body, Body], ...]
    """(attacker, blocker) pairs."""
    through: int
    attackers_dead: tuple[Body, ...]
    blockers_dead: tuple[Body, ...]
    unblocked: tuple[Body, ...] = ()

    @property
    def net(self) -> int:
        """Material the attacker comes out ahead: blockers killed minus attackers lost."""
        return sum(b.worth for b in self.blockers_dead) - sum(a.worth for a in self.attackers_dead)


def _remove(pool: Sequence[Body], gone: Iterable[Body]) -> list[Body]:
    left = list(pool)
    for body in gone:
        if body in left:
            left.remove(body)
    return left


def best_blocks(attackers: Sequence[Body], defenders: Sequence[Body], life: int) -> Combat:
    """The defender's best blocks against ``attackers``.

    First the blocks that cost nothing: the blocker survives, or it kills the attacker. Among
    those, take the most damage off, then the best trades. Chump blocks (the blocker dies, the
    attacker lives) only come in when the damage would be lethal, on the biggest hitters first.
    """
    attackers = list(attackers)
    n = len(attackers)
    if n == 0:
        return Combat((), (), 0, (), ())
    full = sum(unblocked_damage(a) for a in attackers)

    def gain(attacker: Body, blocker: Body) -> tuple[int, int]:
        dies_a, dies_b = exchange(attacker, blocker)
        saved = unblocked_damage(attacker) - blocked_damage(attacker, blocker)
        trade = (attacker.worth if dies_a else 0) - (blocker.worth if dies_b else 0)
        return saved, trade

    # Exact assignment by dynamic programming over the set of blocked attackers.
    states: dict[int, tuple[tuple[int, int], tuple[tuple[int, int], ...]]] = {0: ((0, 0), ())}
    if n <= 16:
        for j, blocker in enumerate(defenders):
            options = []
            for i, attacker in enumerate(attackers):
                if not can_block(blocker, attacker):
                    continue
                dies_a, dies_b = exchange(attacker, blocker)
                if dies_b and not dies_a:
                    continue  # a chump block: kept for lethal only
                options.append((i, gain(attacker, blocker)))
            if not options:
                continue
            nxt = dict(states)
            for mask, (score, pairs) in states.items():
                for i, (saved, trade) in options:
                    if mask >> i & 1:
                        continue
                    key = mask | 1 << i
                    value = (score[0] + saved, score[1] + trade)
                    if key not in nxt or value > nxt[key][0]:
                        nxt[key] = (value, pairs + ((i, j),))
            states = nxt
    _, pairs = max(states.values(), key=lambda s: s[0])
    used_blockers = {j for _, j in pairs}
    blocked = {i for i, _ in pairs}
    through = full - sum(gain(attackers[i], defenders[j])[0] for i, j in pairs)
    pair_list = list(pairs)
    if through >= life:
        # Chump the biggest hitters until the damage is no longer lethal.
        spare = [j for j in range(len(defenders)) if j not in used_blockers]
        for i in sorted((i for i in range(n) if i not in blocked), key=lambda i: -unblocked_damage(attackers[i])):
            if through < life:
                break
            chump = next((j for j in spare if can_block(defenders[j], attackers[i])), None)
            if chump is None:
                continue
            spare.remove(chump)
            pair_list.append((i, chump))
            through -= gain(attackers[i], defenders[chump])[0]
    return with_blocks(attackers, tuple((attackers[i], defenders[j]) for i, j in pair_list))


def with_blocks(attackers: Sequence[Body], blocks: tuple[tuple[Body, Body], ...]) -> Combat:
    """The combat that these (attacker, blocker) pairs make, one blocker per attacker."""
    hitters = _remove(attackers, [a for a, _ in blocks])
    through = sum(unblocked_damage(a) for a in hitters) + sum(blocked_damage(a, b) for a, b in blocks)
    dead_a = tuple(a for a, b in blocks if exchange(a, b)[0])
    dead_b = tuple(b for a, b in blocks if exchange(a, b)[1])
    return Combat(tuple(attackers), blocks, through, dead_a, dead_b, tuple(hitters))


def attack_subsets(creatures: Sequence[Body]) -> Iterable[tuple[Body, ...]]:
    """Attacks worth trying: every subset of the creatures that can attack, or, past
    ``ENUMERATION_LIMIT``, all-out minus the k best blockers kept home."""
    able = [c for c in creatures if c.can_attack]
    if len(able) <= ENUMERATION_LIMIT:
        for size in range(len(able), -1, -1):
            yield from combinations(able, size)
        return
    by_blocking = sorted(able, key=lambda c: (c.toughness, c.power), reverse=True)
    for keep in range(len(able) + 1):
        yield tuple(c for c in able if c not in by_blocking[:keep])


def home_after(creatures: Sequence[Body], attack: Combat) -> list[Body]:
    """Creatures able to block on the opponent's next turn: those that did not attack, and
    the attackers with vigilance that survived. ``creatures`` is the board before combat."""
    attacked = list(attack.attackers)
    stayed = _remove(creatures, attacked)
    return stayed + [a for a in _remove(attacked, attack.attackers_dead) if a.has("vigilance")]


def all_out(attackers: Sequence[Body], defenders: Sequence[Body], life: int) -> Combat:
    return best_blocks([a for a in attackers if a.can_attack], defenders, life)


@dataclass(frozen=True)
class AttackChoice:
    """An attack and its counterattack: what we deal, and what they deal back next turn."""

    combat: Combat
    riposte: Combat
    riposte_lethal: bool
    lethal: bool

    @property
    def profitable(self) -> bool:
        return self.combat.through > 0 or self.combat.net > 0


def evaluate_attack(subset: Sequence[Body], ours: Sequence[Body], theirs: Sequence[Body],
                    our_life: int, their_life: int) -> AttackChoice:
    combat = best_blocks(subset, theirs, their_life)
    lethal = combat.through >= their_life
    home = home_after(ours, combat)
    theirs_left = _remove(theirs, combat.blockers_dead)
    riposte = all_out(theirs_left, home, our_life)
    return AttackChoice(combat, riposte, riposte.through >= our_life, lethal)


def attack_options(ours: Sequence[Body], theirs: Sequence[Body], our_life: int,
                   their_life: int) -> list[AttackChoice]:
    return [evaluate_attack(s, ours, theirs, our_life, their_life) for s in attack_subsets(ours)]


def _worth_making(combat: Combat, life: int) -> bool:
    """An attack a player makes: lethal, or one that loses no material in the trades."""
    return combat.through >= life or combat.net >= 0


def _attack_key(combat: Combat) -> tuple[int, int, int]:
    return combat.through, combat.net, -len(combat.attackers)


def choose_attack(ours: Sequence[Body], theirs: Sequence[Body], our_life: int, their_life: int) -> AttackChoice:
    """Lethal if there is one; else, among attacks that lose no material and that the
    counterattack cannot punish with lethal, the most damage, then the best trades."""
    options = attack_options(ours, theirs, our_life, their_life)
    lethal = [o for o in options if o.lethal]
    if lethal:
        return lethal[0]
    sound = [o for o in options if _worth_making(o.combat, their_life)]
    safe = [o for o in sound if not o.riposte_lethal] or sound or options
    return max(safe, key=lambda o: _attack_key(o.combat))


def _pick(options: Sequence[AttackChoice], their_life: int, trades: bool) -> AttackChoice:
    """`choose_attack`'s rule, with even trades kept only when ``trades``, and then the attack
    that kills the most is preferred among equal damage and material."""
    lethal = [o for o in options if o.lethal]
    if lethal:
        return lethal[0]
    sound = [o for o in options if _worth_making(o.combat, their_life)
             and (trades or o.combat.net > 0 or not o.combat.attackers_dead or o.combat.through >= their_life)]
    safe = [o for o in sound if not o.riposte_lethal] or sound or list(options)

    def key(o: AttackChoice) -> tuple[int, int, int, int]:
        killed = sum(b.worth for b in o.combat.blockers_dead) if trades else 0
        return o.combat.through, o.combat.net, killed, -len(o.combat.attackers)

    return max(safe, key=key)


def plan_attack(able: Sequence[Body], home: Sequence[Body], blockers: Sequence[Body], raiders: Sequence[Body],
                our_life: int, their_life: int, trades: bool = False) -> AttackChoice:
    """The attack to declare now, as `choose_attack` picks it, on the real board.

    ``able``: my creatures that can attack now (the legal attackers); ``home``: my other untapped
    creatures, blockers on the opponent's next turn; ``blockers``: the opponent's creatures that
    can block now; ``raiders``: the opponent's creatures, the counterattack next turn (tapped ones
    untap first). ``trades``: even trades (material lost equals material killed) are welcome, as a
    beatdown player takes them to clear blockers; otherwise an attack loses no attacker unless it
    kills more than it loses."""
    mine = list(able) + list(home)
    options = []
    for subset in attack_subsets(able):
        combat = best_blocks(subset, blockers, their_life)
        riposte = all_out(_remove(raiders, combat.blockers_dead), home_after(mine, combat), our_life)
        options.append(AttackChoice(combat, riposte, riposte.through >= our_life, combat.through >= their_life))
    return _pick(options, their_life, trades)


def forced_defense(ours: Sequence[Body], theirs: Sequence[Body], our_life: int,
                   their_life: int) -> AttackChoice | None:
    """The attack we would like but cannot afford, when we are in forced defense: we have a
    profitable attack, none of them wins now, every one of them lets the counterattack kill us,
    and staying home does not."""
    options = attack_options(ours, theirs, our_life, their_life)
    if any(o.lethal for o in options):
        return None
    profitable = [o for o in options if o.profitable and _worth_making(o.combat, their_life)]
    stay_home = next((o for o in options if not o.combat.attackers), None)
    if not profitable or stay_home is None or stay_home.riposte_lethal:
        return None
    if all(o.riposte_lethal for o in profitable):
        return max(profitable, key=lambda o: (o.combat.through, o.combat.net))
    return None


@dataclass(frozen=True)
class Clock:
    """One side's combat clock against the other's blockers."""

    damage: int
    """D: damage through a turn against the best blocks, chump blocks left out."""
    turns: int
    """T: turns to kill (``NEVER`` if never)."""
    hitters: tuple[Body, ...] = ()


def combat_clock(attackers: Sequence[Body], defenders: Sequence[Body], life: int) -> Clock:
    """T for one side, the other only blocking: each turn the attacker picks the attack with
    the most damage (then the best trades); trades and chump blocks change the boards."""
    ours, theirs, remaining = list(attackers), list(defenders), life
    first: Combat | None = None
    for turn in range(1, HORIZON + 1):
        options = [c for s in attack_subsets(ours)
                   if _worth_making(c := best_blocks(s, theirs, remaining), remaining)]
        combat = max(options, key=_attack_key, default=None)
        if combat is None or (combat.through <= 0 and combat.net <= 0):
            break
        # D is read without chump blocks: they delay the clock once, they do not slow it.
        first = first or best_blocks(combat.attackers, theirs, NEVER)
        remaining -= combat.through
        if remaining <= 0:
            return Clock(first.through, turn, first.unblocked)
        ours, theirs = _remove(ours, combat.attackers_dead), _remove(theirs, combat.blockers_dead)
    if first is None or first.through <= 0:
        return Clock(0, NEVER)
    steady = best_blocks([a for a in ours if a.can_attack], theirs, NEVER).through
    if steady <= 0:
        return Clock(first.through, NEVER, first.unblocked)
    return Clock(first.through, HORIZON + math.ceil(remaining / steady), first.unblocked)


@dataclass(frozen=True)
class Race:
    """The race with the counterattack coupled in: both sides attack in turn, each holding
    back what it needs not to die to the next attack."""

    winner: str | None
    """"us", "them" or None when nobody kills within the horizon."""
    turns: int
    """Our turns (if we win) or their turns (if they win) until the kill."""
    held_back: bool
    """A side kept attackers home at least once because the counterattack would have killed it."""


def coupled_race(ours: Sequence[Body], theirs: Sequence[Body], our_life: int, their_life: int,
                 *, we_start: bool) -> Race:
    boards = {"us": list(ours), "them": list(theirs)}
    lives = {"us": our_life, "them": their_life}
    active = "us" if we_start else "them"
    counts = {"us": 0, "them": 0}
    held_back = False
    for _ in range(2 * HORIZON):
        other = "them" if active == "us" else "us"
        mine, yours = boards[active], boards[other]
        counts[active] += 1
        options = attack_options(mine, yours, lives[active], lives[other])
        choice = choose_attack(mine, yours, lives[active], lives[other])
        sound = [o for o in options if _worth_making(o.combat, lives[other])]
        best = max(sound, key=lambda o: _attack_key(o.combat), default=choice)
        held_back = held_back or best.combat.through > choice.combat.through
        combat = choice.combat
        lives[other] -= combat.through
        if lives[other] <= 0:
            return Race(active, counts[active], held_back)
        boards[active] = _remove(mine, combat.attackers_dead)
        boards[other] = _remove(yours, combat.blockers_dead)
        active = other
    return Race(None, NEVER, held_back)


def _race_rank(race: Race) -> tuple[int, int]:
    """Better races sort higher: we win sooner > nobody kills > they win later."""
    if race.winner == "us":
        return 2, -race.turns
    return (1, 0) if race.winner is None else (0, race.turns)


def plan_blocks(attackers: Sequence[Body], blockers: Sequence[Body], ours: Sequence[Body],
                theirs: Sequence[Body], our_life: int, their_life: int) -> tuple[Combat, Race]:
    """The blocks to declare, and the race after them.

    `best_blocks` first (free blocks, the most damage off, chumps only against lethal damage). Then,
    while the coupled race after this combat is lost, the chump block that improves the race most is
    added (a blocker traded for a turn of life), one at a time; a chump that does not change the
    race is never made. ``ours`` / ``theirs``: every creature of each side, the race's boards (the
    attackers and blockers among them)."""
    def race_after(combat: Combat) -> Race:
        return coupled_race(_remove(ours, combat.blockers_dead), _remove(theirs, combat.attackers_dead),
                            our_life - combat.through, their_life, we_start=True)

    combat = best_blocks(attackers, blockers, our_life)
    race = race_after(combat)
    while race.winner == "them":
        spare = _remove(blockers, [b for _, b in combat.blocks])
        free = sorted(_remove(attackers, [a for a, _ in combat.blocks]), key=unblocked_damage, reverse=True)
        trials = [with_blocks(attackers, (*combat.blocks, (a, b))) for a in free for b in spare if can_block(b, a)]
        scored = [(t, race_after(t)) for t in trials]
        better = [(t, r) for t, r in scored if _race_rank(r) > _race_rank(race)]
        if not better:
            break
        combat, race = max(better, key=lambda item: _race_rank(item[1]))
    return combat, race


# -- several ways to win -------------------------------------------------------------------------


@dataclass(frozen=True)
class PathClock:
    path: str
    """"combat", "combo" or "repeated damage"."""
    turns: int
    reason: str


def _integer(node: Any) -> int | None:
    if isinstance(node, Mapping) and node.get("kind") == "integer" and isinstance(node.get("value"), int):
        return int(node["value"])
    return None


def repeated_damage(card: Card, opponents: int) -> tuple[int, str] | None:
    """Damage a permanent deals to all opponents together on each of its controller's turns,
    from an upkeep trigger, or per instant or sorcery cast (counted as one spell a turn)."""
    for rule in card.rules:
        if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
            continue
        event = rule.get("event") or {}
        if event.get("kind") not in {"stepBegan", "spellCast"}:
            continue
        for effect in rule.get("effects") or []:
            if not isinstance(effect, Mapping) or effect.get("kind") not in {"dealDamage", "loseLife"}:
                continue
            target = effect.get("recipient") or effect.get("player") or {}
            amount = _integer(effect.get("amount"))
            if amount is None or not isinstance(target, Mapping):
                continue
            if target.get("kind") in {"opponentsOf", "eachOpponent"}:
                per = "turn" if event.get("kind") == "stepBegan" else "spell"
                return amount * opponents, f"{card.name} deals {amount} to each opponent per {per}"
    return None


@dataclass(frozen=True)
class Clocks:
    """A side's ways to win, fastest first."""

    paths: tuple[PathClock, ...]

    @property
    def fastest(self) -> PathClock:
        return min(self.paths, key=lambda p: p.turns)

    @property
    def turns(self) -> int:
        return self.fastest.turns


def side_clocks(attackers: Sequence[Card], defenders: Sequence[Card], damage_to_deal: int, opponents: int,
                *, combo_turns: int | None = None, combo_reason: str = "") -> Clocks:
    """Combat, a combo (turns given by the caller, from the pieces on the battlefield) and
    repeated damage; each path counted alone (they also add up, which only makes it faster)."""
    clock = combat_clock(bodies(attackers), bodies(defenders), damage_to_deal)
    paths = [PathClock("combat", clock.turns,
                       f"{clock.damage} combat damage a turn" if clock.damage else "no combat damage gets through")]
    burn = [d for c in attackers if (d := repeated_damage(c, opponents))]
    if burn:
        per_turn = sum(d for d, _ in burn)
        paths.append(PathClock("repeated damage", math.ceil(damage_to_deal / per_turn),
                               "; ".join(r for _, r in burn)))
    if combo_turns is not None:
        paths.append(PathClock("combo", combo_turns, combo_reason))
    return Clocks(tuple(paths))


def p_answer(library: int, answers: int, draws: int) -> float:
    """P_answer: the chance that ``draws`` cards from a library of ``library`` hold at least one of
    ``answers`` answers (hypergeometric)."""
    if answers <= 0 or draws <= 0 or library <= 0:
        return 0.0
    draws = min(draws, library)
    return 1.0 - math.comb(library - answers, draws) / math.comb(library, draws)


@dataclass(frozen=True)
class Lock:
    """Our damage is zero because of one permanent of theirs."""

    piece: Body
    damage_without: int
    """D once the piece is gone."""


def lock_piece(ours: Sequence[Body], theirs: Sequence[Body], their_life: int) -> Lock | None:
    """The single blocker without which we would get damage through, when nothing gets through
    now. Non-creature locks (Ensnaring Bridge, Moat) need their IR read and are not seen yet."""
    if not [a for a in ours if a.can_attack] or all_out(ours, theirs, their_life).through > 0:
        return None
    best: Lock | None = None
    for piece in dict.fromkeys(theirs):
        without = all_out(ours, _remove(theirs, [piece]), their_life).through
        if without > 0 and (best is None or without > best.damage_without):
            best = Lock(piece, without)
    return best


__all__ = [
    "AttackChoice", "Body", "Clock", "Clocks", "Combat", "HORIZON", "Lock", "NEVER", "PathClock", "Race",
    "all_out", "attack_options", "best_blocks", "bodies", "can_block", "choose_attack", "combat_clock",
    "coupled_race", "evaluate_attack", "exchange", "forced_defense", "lock_piece", "p_answer",
    "repeated_damage", "side_clocks",
]


def clock_under_maze(attackers: Sequence[Body], defenders: Sequence[Body], life: int, mazes: int = 1) -> Clock:
    """The clock when the defender has `mazes` Maze of Ith-like lands: each turn one attacker per land
    is untapped and deals no combat damage, so the biggest hitters never connect (steady state)."""
    if mazes <= 0:
        return combat_clock(attackers, defenders, life)
    hitters = sorted((a for a in attackers if a.can_attack), key=unblocked_damage, reverse=True)
    stopped = hitters[:mazes]
    left = list(attackers)
    for body in stopped:
        left.remove(body)
    return combat_clock(left, defenders, life)
