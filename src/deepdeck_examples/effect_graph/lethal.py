"""When is the opponent dead: a line's threat turned into a lethal turn, and a deck's cumulative clock.

Deploying a creature is not winning: it installs a clock, an advantage like extra cards or extra mana.
A line *kills* on the turn the opponent loses (`win.WinTargets`): 0 life (40 in Commander), 10 poison
counters (infect, toxic, poison spells), an empty library to draw from (mill), or 21 combat damage from
one commander. Everything here is read from the Rule IR (power,
toughness, keywords, tokens, repeated token makers, damage), never from card names.

- `Threat` (per line): its bodies (the creatures and tokens it puts in play), a repeated token maker
  (`spawn`: Field of the Dead's zombies, one more a turn), non-combat damage (`burn`: a fling, a death
  trigger), cards drawn (`cards`: an advantage, never damage), and `hit`, the turns between the line
  being online and its first combat damage (summoning sickness unless haste, minus the stun delay the
  line curve already counts).
- `Threat.offset()`: alone and unopposed, the line kills `offset` turns after it is online, so its lethal
  curve is its exact online curve shifted (`alone_curve`, labelled exact). `kind` is `kill` when the first
  hit (or the burn) is already lethal (Marit Lage 20/20), `clock` otherwise, `burn` for damage with no
  body, `advantage` when it deals no damage at all (draw 12).
- `Clock.lethal` (per library order, labelled Monte Carlo): the deck's cumulative clock. Each turn one new
  threat is deployed among the lines online by then (a goal card counts once per copy seen, a legendary
  or a repeated maker once: a threat is never counted twice across lines), creatures attack from their
  `hit`, damage adds up until 20.
- `Defense`: the opponent's side of the combat, an honest approximation. Their creatures (the bodies
  their own lines deploy, on their own schedule) all stay back and block the biggest attacker they can
  (flying needs flying or reach, menace two blockers, trample carries the excess); attack taxes (Maze of
  Ith) neutralise the biggest attacker each; their removal from the cuts kills the biggest body it can hit
  once per copy seen and ready; their counters stop a deployment. The unopposed clock is the upper bound.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from math import ceil
from typing import TYPE_CHECKING, Any

from .cast_report import card_effect
from .cuts import DENY, Target, matches, targets_of
from .line_odds import LineModel, exact_curve, first_possible, seen_cards
from .line_sim import ConditionLine, condition_curve
from .win import LIFE, Push, WinTargets, combat_push, toxic_of

if TYPE_CHECKING:
    from .factors import Grower
    from .land_play import LandEngine
    from .lines import FoundLine, LineSearch

LETHAL_HORIZON = 10
"""Lethal turns are followed to turn 10 so clocks installed in the first turns can finish."""
MID_TURN = 6
"""The checkpoint before the horizon (interaction values report P(dead by T6) and by T10)."""
EARLY_TURNS = (2, 3, 4)
"""The turns an opening hand roughly foresees: card values read P(the plan is online by T2, T3, T4)."""
NON_COMBAT = {"deathTrigger", "fling", "pumpToDamage"}
ADVANTAGE = {"powerToCards"}
EVASION = ("flying", "trample", "menace", "unblockable", "shadow", "horsemanship")


def keywords_of(rules: Sequence[Any]) -> frozenset[str]:
    """Keyword kinds of a card or token: `keywordAbility` and `keywordAbilityGroup` (Reality Smasher's
    trample and haste come as a group)."""
    out: set[str] = set()
    for rule in rules or []:
        if not isinstance(rule, Mapping):
            continue
        if rule.get("kind") == "keywordAbility":
            out.add(str((rule.get("ability") or {}).get("kind", "")))
        elif rule.get("kind") == "keywordAbilityGroup":
            out |= {str(a.get("kind")) for a in rule.get("abilities") or [] if isinstance(a, Mapping)}
        if rule.get("kind") in {"flying", "trample", "haste", "menace", "reach", "indestructible", "hexproof"}:
            out.add(str(rule["kind"]))
    return frozenset(out)


@dataclass(frozen=True)
class Body:
    """One creature (or token) on the battlefield."""

    name: str
    power: float
    toughness: float
    keywords: frozenset[str] = frozenset()
    types: frozenset[str] = frozenset({"Creature"})
    goal: str = ""
    """The line goal it comes from (removal is matched on it)."""
    toxic: float = 0.0
    """Poison counters added by each combat hit to a player (toxic N); infect is in `keywords`."""

    def hits(self, amount: float | None = None) -> Push:
        """What `amount` of its combat damage (all its power when None) does to the player."""
        return combat_push(self.power if amount is None else amount, self.keywords, self.toxic)

    @property
    def haste(self) -> bool:
        return "haste" in self.keywords

    @property
    def indestructible(self) -> bool:
        return "indestructible" in self.keywords

    def target(self) -> Target:
        return Target(self.goal or self.name, self.name, self.types, self.toughness, self.keywords, power=self.power)

    def text(self) -> str:
        tags = [k for k in ("flying", "trample", "haste", "menace", "indestructible") if k in self.keywords]
        return f"{self.name} {self.power:g}/{self.toughness:g}" + (f" ({', '.join(tags)})" if tags else "")


def _repeats(card: Mapping[str, Any]) -> bool:
    from .interaction import _repeats_tokens

    return _repeats_tokens(card)


def bodies_of(card: Mapping[str, Any]) -> tuple[list[Body], Body | None]:
    """(the creatures the card puts in play once, the token it keeps making: one a turn)."""
    once: list[Body] = []
    spawn: Body | None = None
    repeats = _repeats(card)
    own = keywords_of(card.get("rules") or [])
    for target in targets_of(card):
        if "Creature" not in target.types or not target.power:
            continue
        keywords = own if not target.token else frozenset(target.keywords) | _token_keywords(card, target.name)
        body = Body(target.name, float(target.power or 0), float(target.toughness or 0), keywords, target.types,
                    str(card["name"]), 0.0 if target.token else toxic_of(card.get("rules") or []))
        if target.token and repeats and spawn is None:
            spawn = body
        else:
            once.append(body)
    return once, spawn


def _token_keywords(card: Mapping[str, Any], name: str) -> frozenset[str]:
    from .cuts import _walk

    for node in _walk(card.get("rules") or []):
        token = node.get("token") if node.get("kind") == "createTokens" else None
        if isinstance(token, Mapping) and str(token.get("name") or "") in {name, ""}:
            return keywords_of(token.get("abilities") or []) | frozenset(
                str(a.get("kind")) for a in token.get("abilities") or [] if isinstance(a, Mapping))
    return frozenset()


@dataclass
class Threat:
    """What one line does to the opponent's life, read from the IR."""

    index: int
    goal: str
    family: str
    bodies: tuple[Body, ...] = ()
    spawn: Body | None = None
    burn: float = 0.0
    cards: float = 0.0
    hit: int = 1
    unique: bool = False
    """Legendary or a repeated maker: one in play at a time (a second copy adds nothing)."""
    label: str = ""
    poison: float = 0.0
    """Poison counters given once, on arrival (Vraska's Fall)."""
    mill: float = 0.0
    """Opponent's cards milled once, on arrival (Glimpse the Unthinkable)."""
    tick: Push = field(default_factory=Push)
    """Poison or mill each of my turns after it lands, outside combat (a permanent's ability: Hedron Crab)."""
    grow: Grower | None = None
    """Its first body grows with an event the deck produces (`factors.Grower`): alone, at the expected
    rate; in `Clock.lethal`, by the events counted in each library order."""

    @property
    def per_turn(self) -> float:
        return sum(b.power for b in self.bodies)

    @property
    def kind(self) -> str:
        if self.family == "lock":
            return "lock"
        if self.family in ADVANTAGE or (not self.bodies and not self.spawn and not self.burn
                                        and not self.poison and not self.mill and not self.tick.any()):
            return "advantage"
        offset = self.offset()
        if offset is not None and offset <= self.hit:
            return "kill"
        if not self.bodies and not self.spawn:
            return "burn"
        return "clock"

    def push(self, k: int) -> Push:
        """What it does to the opponent `k` turns after the line is online (k = 0: that turn), alone and
        unopposed: on arrival its burn, poison and mill; each later turn its ability's tick; from its
        first hit its bodies' combat (damage, or poison with infect and toxic), spawned tokens adding up."""
        total = Push(self.burn, self.poison, self.mill) if k == 0 else self.tick
        if k >= self.hit:
            for i, body in enumerate(self.bodies):
                if i == 0 and self.grow is not None:
                    gain = self.grow.gain(self.grow.rate * (k + 1)) * self.grow.power
                    total = total + body.hits(body.power + gain)
                else:
                    total = total + body.hits()
            if self.spawn is not None:
                sick = 0 if self.spawn.haste else 1
                total = total + self.spawn.hits().scaled(max(0, k - sick + 1))
        return total

    def damage(self, k: int) -> float:
        """Damage dealt `k` turns after the line is online (k = 0: that turn), alone and unopposed."""
        return self.push(k).life

    def offset(self, life: float | None = None, horizon: int = LETHAL_HORIZON, *,
               targets: WinTargets | None = None, dealt: Push | None = None) -> int | None:
        """Alone and unopposed, lethal `offset` turns after the line is online (None: not by the horizon):
        the first turn one axis of `targets` is reached (`life` overrides its life), from `dealt` already."""
        targets = targets or WinTargets()
        need = targets.life if life is None else life
        total = dealt or Push()
        for k in range(horizon):
            total = total + self.push(k)
            if total.life >= need or total.poison >= targets.poison or total.mill >= targets.library:
                return k
        return None

    def text(self, online: int | None = None, life: float = LIFE) -> str:
        """"Wastescape Battlemage, 2 dmg/turn → lethal T11 unopposed"."""
        offset = self.offset(life, 40)
        what = self.goal
        if self.family == "altWin":
            when = f" → wins T{online}" if online is not None else " → wins the turn it is online"
            return f"{self.label or what}: wins the game{when}"
        if self.family == "loop":
            when = f" → lethal T{online}" if online is not None else " → lethal the turn it is online"
            return f"{self.label or what}: an unbounded loop{when}"
        if self.kind == "advantage":
            return f"{what}: draws {self.cards:g} cards (card advantage, no damage)"
        if self.kind == "lock":
            return f"{what}: a lock piece, no damage (its effect on the other deck is in the verdict)"
        if not self.burn and not self.per_turn and not self.spawn and (self.poison or self.mill or self.tick.any()):
            parts = [f"{v:g} {what_} once" for v, what_ in ((self.poison, "poison"), (self.mill, "milled")) if v]
            parts += [f"{v:g} {what_}/turn" for v, what_ in ((self.tick.poison, "poison"), (self.tick.mill, "milled")) if v]
            dmg = ", ".join(parts)
        elif self.kind == "burn":
            dmg = f"{self.burn:g} damage once"
        else:
            rate = self.per_turn + (self.spawn.power if self.spawn else 0.0)
            poison = any("infect" in b.keywords for b in self.bodies)
            dmg = f"{rate:g} {'poison' if poison else 'dmg'}/turn" + (" and one more token a turn" if self.spawn else "")
            if self.burn:
                dmg += f" + {self.burn:g} on arrival"
        if offset is None:
            return f"{what}, {dmg}: never lethal alone"
        hits = offset - self.hit + 1 if self.kind != "burn" else 1
        when = f"lethal T{online + offset}" if online is not None else f"lethal {offset} turn{'s' if offset != 1 else ''} after it lands"
        return f"{what}, {dmg} → {when} unopposed ({hits} hit{'s' if hits != 1 else ''})"


def threat_of(search: LineSearch, line: FoundLine, index: int = 0) -> Threat:
    """The line's threat, from its family and the goal card's IR."""
    definitions = search.definitions
    graph_cards = search.cards
    if line.family == "lock":
        return Threat(index, " + ".join(line.goal), "lock")
    if line.family in {"loop", "altWin"}:
        return loop_threat(search, line, index)
    goal = max(line.goal, key=lambda g: (card_effect(search.graph, search.nodes, f"{search.side}:{g}")["power"]
                                          + card_effect(search.graph, search.nodes, f"{search.side}:{g}")["riderPower"], g))
    card: Mapping[str, Any] = definitions.get(goal) or {"name": goal, "rules": [], **(graph_cards.get(goal) or {})}
    effect = card_effect(search.graph, search.nodes, f"{search.side}:{goal}")
    threat = Threat(index, goal, line.family, label="")
    if line.family in ADVANTAGE:
        threat.cards = float(line.damage or effect.get("riderPower") or 0.0)
        return threat
    if line.family in NON_COMBAT:
        threat.burn = float(line.damage or effect.get("riderPower") or effect.get("power") or 0.0)
        threat.hit = 0
        return threat
    once, spawn = bodies_of(card)
    if line.family == "stopper" or not once and not spawn:
        # A rider creature kept by a stopper (Dreadnought with Torpor Orb) is its own printed body.
        power = float(effect.get("riderPower") or effect.get("power") or 0.0)
        toughness = _number(card.get("toughness"))
        if power and not once:
            once = [Body(goal, power, toughness or power, keywords_of(card.get("rules") or []), goal=goal)]
    # A body that grows with events (sheds -1/-1 counters as my cards reach my graveyard) is counted from
    # its printed state; the growth comes from the events (`factors.growers`), not a fixed estimate.
    threat.grow = next((g for g in search.growers() if g.goal == goal), None) if once and once[0].name == goal else None
    threat.bodies = tuple(once)
    threat.spawn = spawn
    threat.burn = float(effect.get("damage") or 0.0)
    extra = Push(poison=float(effect.get("poison") or 0.0), mill=float(effect.get("mill") or 0.0))
    if any(t in str(card.get("typeLine") or "") for t in ("Instant", "Sorcery")):
        threat.poison, threat.mill = extra.poison, extra.mill
    else:
        threat.tick = extra
    haste = any(b.haste for b in once) or _grants_haste(search, line)
    threat.hit = max(0, (0 if haste else 1) - line.model.delay)
    profile = (graph_cards.get(goal) or {}).get("profile") or {}
    threat.unique = bool(profile.get("legendary")) or spawn is not None or line.family == "copy" \
        or any(b.name != goal and "Legendary" in str(card.get("typeLine")) for b in once) \
        or _legendary_token(card)
    return threat


def loop_threat(search: LineSearch, line: FoundLine, index: int = 0) -> Threat:
    """A free repeatable loop (`loops.Loop`) is unbounded on the axis its gain moves most: the whole axis
    on the turn it is online (offset 0, `kind` kill). Hasty token attackers count as damage that turn
    (unopposed: blockers and removal in response are not modelled for a loop)."""
    win = search.win
    gain = line.gain or Push(life=1.0)
    threat = Threat(index, line.goal[0], line.family, hit=0, unique=True, label=" + ".join(line.goal))
    shares = {"life": gain.life / win.life, "poison": gain.poison / win.poison, "mill": gain.mill / win.library}
    axis = max(("life", "poison", "mill"), key=lambda a: (shares[a], a == "life"))
    if axis == "poison":
        threat.poison = float(win.poison)
    elif axis == "mill":
        threat.mill = float(win.library)
    else:
        threat.burn = float(win.life)
    return threat


def _legendary_token(card: Mapping[str, Any]) -> bool:
    from .interaction import _legendary_threat

    return "Creature" not in str(card.get("typeLine") or "") and _legendary_threat(card)


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _grants_haste(search: LineSearch, line: FoundLine) -> bool:
    """An enabler piece of the line gives haste (Sneak Attack) whichever card fills it: Goryo's Vengeance
    alongside Reanimate in the same piece does not make the line hasty."""
    def hasty(card: str) -> bool:
        return bool(((search.cards.get(card) or {}).get("profile") or {}).get("grantsHaste"))

    return any(g.alternatives and all(hasty(a.card) for a in g.alternatives)
               for g in line.groups if g.role != "threat")


def online_curve(search: LineSearch, line: FoundLine, horizon: int, *, known: Mapping[str, int] | None = None,
                 samples: int | None = None) -> list[float]:
    """P(line online by T), T = 1..horizon (exact; Monte Carlo for a land-names condition, and with the
    deck's land engines unless the hand is known)."""
    if horizon <= 0:
        return []
    if known is None and search.land_engine().active:
        return search.engine_curve(line, horizon)
    if line.condition:
        return condition_curve(search.graph, search.side, search.deck, line.groups, line.condition, line.goal[0],
                               horizon=horizon, on_the_play=search.on_the_play,
                               samples=samples or search.samples, known=known)
    model = LineModel(line.groups, search.deck, max(horizon, search.horizon))
    return exact_curve(model, horizon, on_the_play=search.on_the_play, known=known)


def alone_curve(search: LineSearch, line: FoundLine, threat: Threat, horizon: int = LETHAL_HORIZON, *,
                known: Mapping[str, int] | None = None) -> list[float]:
    """P(this line alone has killed by turn T), unopposed: its online curve shifted by `offset` (exact)."""
    offset = threat.offset(horizon=horizon, targets=search.win)
    if offset is None or threat.kind in {"advantage", "lock"}:
        return [0.0] * horizon
    inner = online_curve(search, line, horizon - offset, known=known)
    return [round(p, 4) for p in ([0.0] * offset + inner)[:horizon]]


# -- the cumulative clock ------------------------------------------------------------------------------------


@dataclass
class Removal:
    card: str
    effect: str
    """destroy, exile, damage, shrink, bounce, counter."""
    goals: frozenset[str]
    """My line goals it can hit."""
    weight: float
    ready: int
    """The first of their turns it is usually castable."""


@dataclass
class Defense:
    """The other side of the combat, for one sample."""

    blockers: list[tuple[int, Body]] = field(default_factory=list)
    """(their turn it is deployed, body)."""
    removal: list[tuple[int, Removal]] = field(default_factory=list)
    """(their turn a copy is available, removal)."""
    taxes: list[tuple[int, Any]] = field(default_factory=list)
    """(their turn it is in play, the tax's target filter)."""
    me_on_the_play: bool = True
    seed: int = 0

    def before(self, turn: int) -> int:
        """Their last turn before my turn `turn`."""
        return turn - 1 if self.me_on_the_play else turn


@dataclass
class Phase:
    """From my turn `start`, the lines I can deploy (`threats`) and their online turns (`row`)."""

    start: int
    threats: Sequence[Threat]
    row: Sequence[int | None]


@dataclass
class Outcome:
    turn: int | None
    deploys: list[tuple[int, Body]]
    burn: float = 0.0


class Clock:
    """A side's cumulative clock over library orders."""

    def __init__(self, search: LineSearch, lines: Sequence[FoundLine], *, horizon: int = LETHAL_HORIZON) -> None:
        self.search = search
        self.lines = list(lines)
        self.horizon = horizon
        self.win: WinTargets = search.win
        self.threats = [threat_of(search, line, i) for i, line in enumerate(self.lines)]
        self.growers = [g for g in search.growers() if any(t.grow is g for t in self.threats)]
        self.feeders: set[str] = set().union(*(g.feeders for g in self.growers)) if self.growers else set()
        """Cards whose events grow a threat: blanking one changes the clock even outside every line."""
        self.starved: set[str] = set()
        """Growth stats switched off (a fed-vs-starved measure, or a negator in play)."""
        self.lands = {n for n, c in search.cards.items() if (c.get("profile") or {}).get("isLand")}
        self.conditions = {i: ConditionLine(search.graph, search.side, search.deck, line.groups, line.condition, line.goal[0])
                           for i, line in enumerate(self.lines) if line.condition}

    # -- online turns ---------------------------------------------------------------------------------

    def first(self, model: LineModel, order: Sequence[str], until: int, hand_size: int = 7) -> int | None:
        """First turn the line is online (its stun delay included) for this order, one land a turn."""
        return first_possible(model, order, until, self.search.on_the_play, hand_size)

    def row(self, order: Sequence[str], hand_size: int = 7, models: Sequence[LineModel] | None = None,
            conditions: Mapping[int, ConditionLine] | None = None, trace: Any = None) -> list[int | None]:
        """Per line, its first online turn in this order: with the deck's land engines (`trace`: the order's
        `land_play.Trace`, played out when not given), the better of one land a turn and the engine play."""
        models = models or [line.model for line in self.lines]
        conditions = self.conditions if conditions is None else conditions
        engine: LandEngine | None = self.search.land_engine()
        if engine is None or not engine.active:
            engine = None
        elif trace is None:
            trace = engine.trace(order, hand_size=hand_size, temporary=True)
        out: list[int | None] = []
        for i, model in enumerate(models):
            goal = self.lines[i].goal if i < len(self.lines) else ()
            if i in conditions:
                # With land engines the names condition is the trace's own (every engine plays for it).
                turn = None if engine else conditions[i].first_turn(order, self.horizon, self.search.on_the_play,
                                                                    hand_size)
                boosted = engine.names_first(trace, goal[0], self.horizon) if engine and goal else None
            else:
                turn = self.first(model, order, self.horizon, hand_size)
                boosted = engine.first(model, trace, self.horizon, goal) if engine else None
            out.append(min((t for t in (turn, boosted) if t is not None), default=None))
        return out

    # -- the simulation -------------------------------------------------------------------------------------

    def lethal(self, row: Sequence[int | None], order: Sequence[str], *, hand_size: int = 7,
               defense: Defense | None = None, phases: Sequence[Phase] | None = None, full: bool = False) -> Outcome:
        """The turn the opponent is dead (None: alive at the horizon), and what was deployed when."""
        phases = list(phases or [Phase(1, self.threats, row)])
        play = self.search.on_the_play
        win = self.win
        life = float(win.life)
        dealt = Push(0.0, 0.0, 0.0)  # poison and milled cards so far (life is `life`)
        ticks: list[Push] = []
        commander: dict[str, float] = {}
        deployed: Counter[str] = Counter()
        board: list[list[Any]] = []  # [body, ready turn]
        spawners: list[tuple[Body, int]] = []
        deploys: list[tuple[int, Body]] = []
        rng = random.Random(defense.seed) if defense else None
        used_removal: set[int] = set()
        dead: set[int] = set()
        killed_at: int | None = None
        burn_total = 0.0
        goal_copies = {t.goal for p in phases for t in p.threats}
        seen: Counter[str] = Counter()
        drawn = 0
        schedules = self._schedules(order, hand_size)
        growing: list[tuple[list[Any], Grower, int, Body]] = []
        for turn in range(1, self.horizon + 1):
            n = seen_cards(turn, play, hand_size)
            while drawn < min(n, len(order)):
                if order[drawn] in goal_copies:
                    seen[order[drawn]] += 1
                drawn += 1
            phase = max((p for p in phases if p.start <= turn), key=lambda p: p.start)
            # Their removal on their turns since my last turn (before this turn's combat).
            if defense is not None:
                removed = self._remove(defense, turn, board, deployed, used_removal, rng)
                self._died([e for e, effect in removed if effect not in {"exile", "bounce"}], turn, schedules)
            # Spawners make one more token each of my turns.
            for body, _start in spawners:
                board.append([body, turn + (0 if body.haste else 1)])
                deploys.append((turn, body))
            # Abilities that poison or mill each turn (Hedron Crab), from the turn after they landed.
            for tick in ticks:
                dealt = dealt + tick
            # One new threat a turn.
            best: tuple[float, Threat] | None = None
            for i, threat in enumerate(phase.threats):
                t = phase.row[i] if i < len(phase.row) else None
                if t is None or t > turn or threat.kind in {"advantage", "lock"}:
                    continue
                limit = 1 if threat.unique or not self._copies_matter(threat) else max(1, seen[threat.goal])
                if deployed[threat.goal] >= limit:
                    continue
                left = max(0, self.horizon - turn - threat.hit + 1)
                value = threat.burn + threat.per_turn * left + (threat.spawn.power * left * left / 2 if threat.spawn else 0)
                offset = threat.offset(life, self.horizon, targets=win, dealt=dealt)
                if offset is not None and offset <= threat.hit:
                    value += 1000.0
                if best is None or value > best[0]:
                    best = (value, threat)
            if best is not None:
                threat = best[1]
                deployed[threat.goal] += 1
                if defense is not None and self._countered(defense, turn, threat, used_removal, rng):
                    pass
                else:
                    life -= threat.burn
                    burn_total += threat.burn
                    dealt = dealt + Push(0.0, threat.poison, threat.mill)
                    if threat.tick.any():
                        ticks.append(threat.tick)
                    for j, body in enumerate(threat.bodies):
                        entry: list[Any] = [body, turn + threat.hit]
                        board.append(entry)
                        deploys.append((turn, body))
                        if j == 0 and threat.grow is not None and threat.grow.key in schedules:
                            growing.append((entry, threat.grow, turn, body))
                    if threat.spawn is not None:
                        spawners.append((threat.spawn, turn))
                        board.append([threat.spawn, turn + (0 if threat.spawn.haste else 1)])
                        deploys.append((turn, threat.spawn))
            # Growth: the events since it landed (that turn's included: a fetch is cracked after it).
            for entry, grower, start, base in growing:
                events = grower.gain(sum(schedules[grower.key][start - 1:turn]))
                entry[0] = replace(base, power=base.power + events * grower.power,
                                   toughness=base.toughness + events * grower.toughness)
            # Combat.
            attackers = [entry for entry in board if entry[1] <= turn]
            before = list(board) if schedules else []
            fought = self._combat(attackers, board, defense, turn, dead)
            if before:
                self._died([e for e in before if not any(e is b for b in board)], turn, schedules)
            for body, amount in fought:
                hit = body.hits(amount)
                life -= hit.life
                dealt = dealt + Push(0.0, hit.poison, 0.0)
                if body.goal in win.commanders:
                    commander[body.goal] = commander.get(body.goal, 0.0) + amount
            # Their draws before my turn `turn + 1`: on the play they skip their first draw, on the draw
            # they have had one turn fewer; either way `turn - 1`. An empty library loses at the next draw.
            draws = turn - 1
            lost = (life <= 0 or dealt.poison >= win.poison or dealt.mill + draws >= win.library
                    or (win.commander_damage is not None
                        and any(v >= win.commander_damage for v in commander.values())))
            if lost and killed_at is None:
                killed_at = turn
                if not full:
                    break
        return Outcome(killed_at, deploys, burn_total)

    def _schedules(self, order: Sequence[str], hand_size: int) -> dict[str, list[float]]:
        """Per growth stat, the events per turn the deck's feeders produce in this order (`factors`)."""
        if not self.growers:
            return {}
        from .factors import event_schedule

        out: dict[str, list[float]] = {}
        for grower in self.growers:
            if grower.key in out:
                continue
            out[grower.key] = [0.0] * self.horizon if grower.key in self.starved else event_schedule(
                order, grower, self.lands, horizon=self.horizon, on_the_play=self.search.on_the_play,
                hand_size=hand_size)
        return out

    def _died(self, entries: Sequence[list[Any]], turn: int, schedules: dict[str, list[float]]) -> None:
        """My creature cards that died this turn (blocked, or destroyed): one event each for a growth stat
        whose filter they match, counted from the next combat on (tokens are no card)."""
        if not schedules or turn >= self.horizon:
            return
        from .factors import card_matches

        for entry in entries:
            body: Body = entry[0]
            if body.name != body.goal:
                continue
            card = self.search.definitions.get(body.goal) or self.search.cards.get(body.goal) or {}
            for grower in self.growers:
                if grower.key in self.starved or not card_matches(card, grower.stat.get("where")):
                    continue
                schedules[grower.key][turn] += 1.0

    def _copies_matter(self, threat: Threat) -> bool:
        return threat.family not in {"copy", "landDrop"} and threat.spawn is None

    def _remove(self, defense: Defense, turn: int, board: list[list[Any]], deployed: Counter[str],
                used: set[int], rng: random.Random | None) -> list[tuple[list[Any], str]]:
        """Their removal since my last turn; returns the (entry, effect) removed."""
        last = defense.before(turn)
        removed: list[tuple[list[Any], str]] = []
        for k, (available, removal) in enumerate(defense.removal):
            if k in used or removal.effect == "counter" or available > last or max(available, removal.ready) > last:
                continue
            hits = [e for e in board if e[0].goal in removal.goals or e[0].name in removal.goals]
            if not hits:
                continue
            if rng is not None and removal.weight < 1 and rng.random() >= removal.weight:
                used.add(k)
                continue
            target = max(hits, key=lambda e: e[0].power)
            if removal.effect == "destroy" and target[0].indestructible:
                continue
            board.remove(target)
            removed.append((target, removal.effect))
            used.add(k)
            if removal.effect == "bounce":
                deployed[target[0].goal] = max(0, deployed[target[0].goal] - 1)
        return removed

    def _countered(self, defense: Defense, turn: int, threat: Threat, used: set[int], rng: random.Random | None) -> bool:
        last = defense.before(turn)
        for k, (available, removal) in enumerate(defense.removal):
            if k in used or removal.effect != "counter" or max(available, removal.ready) > last:
                continue
            if threat.goal not in removal.goals:
                continue
            used.add(k)
            return not (rng is not None and removal.weight < 1 and rng.random() >= removal.weight)
        return False

    def _combat(self, attackers: list[list[Any]], board: list[list[Any]], defense: Defense | None, turn: int,
                dead: set[int]) -> list[tuple[Body, float]]:
        """Combat damage to the player this combat, per attacker; `dead`: their blockers already dead."""
        if not attackers:
            return []
        if defense is None:
            return [(e[0], e[0].power) for e in attackers]
        last = defense.before(turn)
        attacking = sorted(attackers, key=lambda e: -e[0].power)
        # Attack taxes: each one in play neutralises the biggest attacker it can target.
        for when, where in defense.taxes:
            if when > last:
                continue
            for entry in attacking:
                if not (entry[0].keywords & DENY) and matches(where, entry[0].target()):
                    attacking.remove(entry)
                    break
        alive = [i for i, (d, _) in enumerate(defense.blockers) if d <= last and i not in dead]
        damage: list[tuple[Body, float]] = []
        for entry in attacking:
            body: Body = entry[0]
            if "unblockable" in body.keywords or "shadow" in body.keywords:
                damage.append((body, body.power))
                continue
            able = [i for i in alive
                    if "flying" not in body.keywords or {"flying", "reach"} & defense.blockers[i][1].keywords]
            need = 2 if "menace" in body.keywords else 1
            if len(able) < need:
                damage.append((body, body.power))
                continue
            # The blocker that survives, else the smallest chump.
            def key(i: int, attacker: Body = body) -> tuple[bool, float, float]:
                b = defense.blockers[i][1]
                return (b.toughness <= attacker.power and not b.indestructible, b.power, b.toughness)

            chosen = sorted(able, key=key)[:need]
            blockers = [defense.blockers[i][1] for i in chosen]
            if "trample" in body.keywords:
                damage.append((body, max(0.0, body.power - sum(b.toughness for b in blockers))))
            for i, b in zip(chosen, blockers, strict=True):
                alive.remove(i)  # a blocker blocks once a combat
                if body.power >= b.toughness and not b.indestructible:
                    dead.add(i)
            if sum(b.power for b in blockers) >= body.toughness and not body.indestructible and entry in board:
                board.remove(entry)
        return damage


# -- reading the cuts into a defense --------------------------------------------------------------------------


def defense_for(me_clock: Clock, them_clock: Clock, them_row: Sequence[int | None], them_order: Sequence[str],
                removals: Sequence[Removal], taxes: Sequence[tuple[str, Any]], *, seed: int = 0) -> Defense:
    """The opponent's defense in one sample: their deployed bodies (their own unopposed schedule), the
    copies of their removal seen by each turn, their attack taxes seen (in play from that turn)."""
    outcome = them_clock.lethal(them_row, them_order, full=True)
    play = them_clock.search.on_the_play
    defense = Defense(blockers=list(outcome.deploys), me_on_the_play=me_clock.search.on_the_play, seed=seed)
    copies_seen: dict[str, list[int]] = {}
    for name in {r.card for r in removals} | {c for c, _ in taxes}:
        turns = []
        count = 0
        for turn in range(1, them_clock.horizon + 1):
            n = seen_cards(turn, play)
            k = sum(1 for c in them_order[:n] if c == name)
            while count < k:
                turns.append(turn)
                count += 1
        copies_seen[name] = turns
    for removal in removals:
        defense.removal += [(t, removal) for t in copies_seen.get(removal.card, [])]
    for card, where in taxes:
        defense.taxes += [(t, where) for t in copies_seen.get(card, [])[:3]]
    defense.removal.sort(key=lambda x: x[0])
    return defense


def lethal_curve(turns: Sequence[int | None], horizon: int = LETHAL_HORIZON) -> list[float]:
    if not turns:
        return [0.0] * horizon
    return [round(sum(1 for t in turns if t is not None and t <= h) / len(turns), 4) for h in range(1, horizon + 1)]


def first_at(curve: Sequence[float], p: float) -> int | None:
    return next((t for t, v in enumerate(curve, start=1) if v >= p), None)


def mean_turn(turns: Sequence[int | None], horizon: int = LETHAL_HORIZON) -> float:
    """Mean lethal turn, a miss counted as the turn after the horizon."""
    return sum(t if t is not None else horizon + 1 for t in turns) / len(turns) if turns else float(horizon + 1)


def ceil_hits(life: float, power: float) -> int:
    return ceil(life / power) if power > 0 else 0


def typical(curve: Sequence[float]) -> int | None:
    """The first turn the curve reaches half of its value at the horizon."""
    return first_at(curve, curve[-1] / 2) if curve and curve[-1] > 0 else None


def line_lethal(search: LineSearch, line: FoundLine, threat: Threat, horizon: int = LETHAL_HORIZON) -> dict[str, Any]:
    """The JSON of a line's threat: kind, damage, alone lethal curve (exact, unopposed), its sentence."""
    curve = alone_curve(search, line, threat, horizon)
    offset = threat.offset(horizon=horizon, targets=search.win)
    deploy = typical(line.curve)
    return {
        "kind": threat.kind,
        "goal": threat.goal,
        "bodies": [b.text() for b in threat.bodies] + ([f"{threat.spawn.text()} each turn"] if threat.spawn else []),
        "perTurn": threat.per_turn + (threat.spawn.power if threat.spawn else 0.0),
        "burn": threat.burn,
        "cards": threat.cards,
        "firstHit": threat.hit,
        "offset": offset,
        "curve": curve,
        "method": "monteCarlo" if line.condition or search.land_engine().active else "exact",
        "turn50": first_at(curve, 0.5),
        "typicalTurn": typical(curve),
        "text": threat.text(deploy),
    }
