"""Damage that gets through a block declaration, read from the net's block primitives.

The proof search asks one question of a combat: how much damage does the defender take if it
blocks to take the least? This module answers it without playing the combat out, as a sum of
contributions, each read from how the net encodes one block primitive (`petri_combat.py`):

| Primitive | How the net encodes it | Function |
|---|---|---|
| unblocked attacker | its `hit` transitions add its power to the defender's life lost | `unblocked` |
| infect | the same `hit` and `strike` transitions add to the defender's poison counters instead | `CombatModel.dealt` |
| evasion (flying against no flier or reach, unblockable, protection, a kind that can't block) | no `block` transition for the pair | `evasion` |
| one blocker | a `block` that takes the attacker and one creature | `single_block` |
| menace | every `block` of the attacker takes two creatures | `menace` |
| more blockers on one attacker | a `block` that reads the attacker kind as blocked and takes one creature (`#help`) | `join` |
| at most one blocker | no join for the attacker, or a join guarded on its counter (`ctr:`) | `blocker_cap` |
| can't block for now | a `prohibition` guard on a block | `cant_block` |
| trample | the attacker's `strike` of a blocked pair sends its excess over the blockers' toughness left to the defender | `trample` |
| first strike, double strike | a `hit` or a `strike` read in the first-strike damage step; a double striker has one per step | `unblocked`, `trample` |
| a blocker's first strike | its `strike` in that step: an attacker it kills deals nothing in the next one | `first_strikes` |
| a creature that must be blocked, or that all must block | the `block_requirements` guards of the pass out of the blocks: a declaration counts once they hold | `CombatModel.unmet` |
| a blocker that gains its controller life | its `strike` adds to the defender's life gained | `lifelink` |
| a trigger a block feeds | a `trig:` place among the block's outputs, resolved by a forced move | `CombatEffects.block_trigger` |
| an effect on a blocked attacker | a move outside combat's own that reads the attacker as blocked | `CombatEffects.blocked_effect` |

`CombatModel` is the composition for one attacking player: per attacker kind, its blocks and
its damage arcs. `damage_through` reads a marking in which blocks are declared; `strongest`
searches the declarations for the ones that let the least through. Which block is legal is
never decided here: a block is fired on the net, or it is not made.

**What the number is.** The damage this combat deals when both players only pass after the blocks,
as the net plays it (`AndOrSearch.guaranteed_damage`), less the life a block trigger or a blocker
with lifelink gives the defender. Two readings are kept low rather than exact: a double striker's second strike counts the
blockers as if the first had left no damage on them, and a creature another attacker's first strike
killed still absorbs its share.

**Two totals.** The defender loses at no life left or at `POISON` counters, and a kind's damage goes to
one of the two (`AttackerArcs.poison`). They never add up: `CombatModel.dealt` gives both. Where one
number is wanted (`damage_through`), poison is scaled so that it reaches the life left exactly when it
reaches the counters missing (those the defender has already count), and the larger of the two is
taken: at or over the life left means lethal, whichever way. With no poison dealt it is the life lost.
The -1/-1 counters infect puts on a creature are damage marked on it here, as in the net's own
combat: a creature struck that way in the first-strike step still strikes back with its full power.

**Unknown primitive, no bound.** Each attacker kind's arcs are checked against the shapes above
(`CombatModel.unknown`). Anything else that touches its combat gives a reason to abstain, named
after what was met: a block with a cost or a guard of another shape (`blockCost`, `guard:<place>`),
a kind that deals both life loss and poison (`mixed`), a blocker that gains its controller life in the
regular damage step while an attacker strikes in the first one (`lifelink`: that attacker may have
won, or killed the blocker, before the gain), a damage weight that is no linear expression (`damage`), a block requirement that no declaration found obeys (`mustBlock`), and

- `blockTrigger:<why>`: a block feeds a trigger that is not bounded: a `choice` to make, a `cost`,
  toughness lost (`shrink`), an amount that is `notLinear`, an effect the net does not have
  (`unread`), or the place it writes; `blockTrigger` alone when what it feeds is no trigger place;
- `blockedEffect:<why>`: a move that is not mine to leave out takes a blocked attacker out of
  combat (`removed`), moves it to another kind (`moved`), has an effect the net does not have
  (`unread`), or writes the place named; `pending` and `step`: such an ability waits on its trigger
  already, or a step of this combat feeds it;
- `firstStrike:<why>`: with a first-strike damage step, a trigger or a bonus changes the damage
  between the two steps (`death`, `hit`), or several blocked tramplers of one kind share the damage
  of the first strikers (`shared`: the net marks damage per kind).

`CombatModel.abstains` gives the reason at a marking, None when every attacking kind is understood:
the caller then has no bound and does what it did without one.

The numbers only order the search's work (`damage_through.py`): the net's own combat stays the
judge of every reply.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import NamedTuple

from .combat_effects import CONTROL_RESETS, CombatEffects, waits_on
from .library_total import LibrarySources
from .petri import ORDER, POISON, Expr, Guard, Lin, PetriNet, Transition, expr_reads, phase_place

BLOCK_OUTPUTS = ("pair:", "owedA:", "owedB:", "owedH:", "blockedKind:", "blocking:", "firstB:", "help:",
                 "helped:", "helpTough:")
"""The places a block writes in `petri_combat.py`: a block that writes another feeds something
this module does not read (a block trigger)."""
COMBAT_KINDS = frozenset({"block", "strike", "die", "assign", "hit", "pass"})
"""The transitions that may read an attacker as blocked without changing what the bound reads."""
MUST_BLOCK = "mustBlock"
"""The reason to abstain where no declaration found obeys the block requirements."""
EPS = 1e-9


# -- one function per primitive -------------------------------------------------------------------


def _creatures(t: Transition) -> float:
    """The creatures a block takes from the defender's battlefield."""
    return sum(w.constant() or 0.0 for place, w in t.inputs if place.startswith("bf:"))


def _attacker(t: Transition) -> str | None:
    """The attacker place (`atk:`) a block takes its attacker from, None for a join."""
    return next((place for place, _ in t.inputs if place.startswith("atk:")), None)


def single_block(t: Transition) -> bool:
    """One creature blocks one attacker: the block takes the attacker and one creature."""
    return t.kind == "block" and _attacker(t) is not None and _creatures(t) == 1


def menace(t: Transition) -> bool:
    """Menace: the block takes the attacker and two creatures (the net has no block of it by one)."""
    return t.kind == "block" and _attacker(t) is not None and _creatures(t) == 2


def join(t: Transition) -> bool:
    """One more creature on an attacker already blocked: the block reads the attacker kind as
    blocked (`blockedKind:`) and takes one creature, no attacker."""
    return t.kind == "block" and _attacker(t) is None and _creatures(t) == 1 and \
        any(place.startswith("blockedKind:") for place, _ in t.reads)


def blocker_cap(guard: Guard) -> bool:
    """"Can't be blocked by more than one creature" while a counter is on the attacker: the
    guard on a join that closes it once the kind's counter place (`ctr:`) holds a token. (The
    static form has no join at all: nothing to recognise.)"""
    return guard.place.startswith("ctr:") and guard.op == "<="


def cant_block(guard: Guard) -> bool:
    """A creature that can't block for now: a `prohibition` guard on its block."""
    return guard.family == "prohibition"


def evasion(net: PetriNet, player: str, kind: str) -> list[Transition]:
    """The first blocks the net has for attacker `kind` of `player`, in id order: a blocker kind
    with none here cannot block it (flying against no flier or reach, unblockable, protection, a
    creature that can't block). An empty list: nothing can block it."""
    place = f"atk:{player}:{kind}"
    return sorted((t for t in net.transitions.values() if t.kind == "block" and _attacker(t) == place),
                  key=lambda t: t.id)


def joins(net: PetriNet, player: str, kind: str) -> list[Transition]:
    """The joins the net has for attacker `kind` of `player` (`join`), in id order."""
    read = f"blockedKind:{player}:{kind}"
    return sorted((t for t in net.transitions.values() if join(t) and any(place == read for place, _ in t.reads)),
                  key=lambda t: t.id)


def _hurt(net: PetriNet, player: str) -> tuple[str, str]:
    defender = next(p for p in net.players if p != player)
    return f"lifeLost:{defender}", f"poison:{defender}"


def _first_step(net: PetriNet, player: str, t: Transition) -> bool:
    """`t` happens in the first-strike damage step of `player`'s combat."""
    return any(place == phase_place(player, "firstStrikeDamage") for place, _ in t.reads)


def unblocked(net: PetriNet, player: str, kind: str) -> list[Lin] | str:
    """What one unblocked attacker of `kind` deals the defender: the weight of each of its `hit`
    transitions on the defender's life lost or poison (one per damage step it strikes in: nothing strikes
    an unblocked attacker back, so a double striker makes both). A reason (`CombatModel.unknown`) when a hit is not
    of the plain shape."""
    hurt = _hurt(net, player)
    sources = {f"atk:{player}:{kind}", f"struck:{player}:{kind}"}
    out: list[Lin] = []
    for t in net.transitions.values():
        if t.kind != "hit" or not any(place in sources for place, _ in t.inputs):
            continue
        for place, weight in t.outputs:
            if place in hurt:
                if not isinstance(weight, Lin):
                    return "damage"
                out.append(weight)
    return out


class Over(NamedTuple):
    """What tramples over in one strike of a blocked attacker."""

    pair: str
    weight: Lin
    first: bool
    """Dealt in the first-strike damage step."""


def trample(net: PetriNet, player: str, kind: str) -> list[Over] | str:
    """What one blocked attacker of `kind` still deals the defender: per pair place and damage
    step, the weight of its `strike` on the defender's life lost or poison (the power less the toughness
    left of the pair's blockers and of the creatures that joined, `helpTough:`). Empty without
    trample. A reason when a strike is not of the plain shape."""
    hurt = _hurt(net, player)
    out: list[Over] = []
    for t in net.transitions.values():
        if t.kind != "strike" or t.side != player:
            continue
        pair = next((place for place, _ in t.reads if net.pairs.get(place) == (player, kind)), None)
        if pair is None:
            continue
        for place, weight in t.outputs:
            if place in hurt:
                if not isinstance(weight, Lin):
                    return "damage"
                out.append(Over(pair, weight, _first_step(net, player, t)))
    return out


def poisons(net: PetriNet, player: str, kind: str) -> bool | None:
    """Whether attacker `kind` of `player` deals its damage to the defender as poison counters (infect),
    not as life lost; None when it does both."""
    life, poison = _hurt(net, player)
    sources = {f"atk:{player}:{kind}", f"struck:{player}:{kind}"}
    dealt = {place for t in net.transitions.values() if t.side == player and (
                 t.kind == "hit" and any(p in sources for p, _ in t.inputs)
                 or t.kind == "strike" and any(net.pairs.get(p) == (player, kind) for p, _ in t.reads))
             for place, _ in t.outputs if place in (life, poison)}
    return None if len(dealt) > 1 else poison in dealt


class FirstStrike(NamedTuple):
    """A blocker's strike on an attacker in the first-strike damage step."""

    owed: str
    """The place that counts the strikes it still owes: a block fills it."""
    steps: int
    """The strikes one blocker owes there: 2 with double strike."""
    dealt: Expr
    destroys: bool
    """Any damage it deals destroys the creature (`doom:`)."""


def first_strikes(net: PetriNet, player: str, kind: str) -> list[FirstStrike]:
    """The blockers' strikes on attacker `kind` of `player` in the first-strike damage step."""
    defender = next(p for p in net.players if p != player)
    marked = f"dmg:{player}:{kind}"
    strikes = [t for t in net.transitions.values() if t.kind == "strike" and t.side == defender
               and any(place == marked for place, _ in t.outputs)]
    late = {t.inputs[0][0] for t in strikes if not _first_step(net, player, t)}
    return [FirstStrike(t.inputs[0][0], 2 if t.inputs[0][0] in late else 1,
                        next(w for place, w in t.outputs if place == marked),
                        any(place.startswith("doom:") for place, _ in t.outputs))
            for t in strikes if _first_step(net, player, t)]


def lethal_damage(net: PetriNet, player: str, kind: str) -> list[Guard]:
    """The guards under which a blocked attacker of `kind` dies of the damage marked on it."""
    marked = {f"dmg:{player}:{kind}", f"wilt:{player}:{kind}"}  # `wilt`: an indestructible one's
    return [g for t in net.transitions.values()
            if t.kind == "die" and any(net.pairs.get(place) == (player, kind) for place, _ in t.inputs)
            for g in t.guards if g.place in marked and g.op == ">="]


def _block_shape(t: Transition, effects: CombatEffects) -> str | None:
    """Why block `t` is none of the primitives above, None when it is one (a trigger it feeds
    included, when `effects` bounds it)."""
    is_join = join(t)
    if not (single_block(t) or menace(t) or is_join):
        return "block"
    if t.generic is not None or t.max_fires is not None or t.transfers or \
            any(not place.startswith(CONTROL_RESETS) for place in t.resets):
        return "blockCost"
    if any(not place.startswith(("atk:", "bf:")) for place, _ in t.inputs):
        return "blockCost"
    for place, _ in t.outputs:
        if place.startswith("trig:"):
            if (why := effects.block_trigger(place)) is not None:
                return f"blockTrigger:{why}"
        elif not place.startswith(BLOCK_OUTPUTS):
            return "blockTrigger"
    for guard in t.guards:
        if guard.family == ORDER or cant_block(guard) or (is_join and blocker_cap(guard)):
            continue  # (an `order` guard only puts the block after a draw that waits)
        return "guard:" + guard.place.split(":", 1)[0]
    return None


class LifeGain(NamedTuple):
    """The life a blocker's strike on an attacker gives the defender."""

    owed: str
    """The place that counts the strikes it still owes: a block fills it."""
    blocking: str
    """The place of the creature as a blocker."""
    weight: Expr
    late: bool
    """Some of those strikes come in the regular damage step."""


def lifelink(net: PetriNet, player: str, kind: str) -> list[LifeGain]:
    """What the defender gains from its blockers' strikes on attacker `kind` of `player`: per place of
    strikes owed, the weight of one strike on the defender's life gained (in both damage steps the
    same for a double striker, which owes two)."""
    defender = next(p for p in net.players if p != player)
    marked, gained = f"dmg:{player}:{kind}", f"lifeGained:{defender}"
    found: dict[tuple[str, str], list[Transition]] = {}
    for t in net.transitions.values():
        if t.kind == "strike" and t.side == defender and {marked, gained} <= {p for p, _ in t.outputs}:
            # (a strike of its own attackers, in its turn, reads no `blocking:`)
            blocker = next((p for p, _ in t.reads if p.startswith("blocking:")), None)
            if blocker is not None:
                found.setdefault((t.inputs[0][0], blocker), []).append(t)
    return [LifeGain(owed, blocker, weight, any(not _first_step(net, player, t) for t in strikes))
            for (owed, blocker), strikes in found.items() for place, weight in strikes[0].outputs if place == gained]


def between_steps(net: PetriNet, player: str, effects: CombatEffects) -> str | None:
    """Why the damage of the second step may depend on what the first-strike step did, beyond the
    creatures it killed: a creature dying in combat (`death`) or a strike of that step (`hit`)
    changes a place the damage weights read, or feeds a trigger that resolves by itself, or gives
    poison counters that turn something on (`CombatEffects.turns_on`). None when neither happens."""
    poison = _hurt(net, player)[1]
    for t in net.transitions.values():
        if t.kind == "die":
            own: tuple[str, ...] = ("dmg:", "pair:", "blockedKind:", "blocking:", "fallen:")
            if not any(place.startswith(("pair:", "blocking:")) for place, _ in t.inputs):
                continue
        elif t.kind in {"hit", "strike"} and _first_step(net, player, t):
            own = ("dmg:", "struck:", "atk:", "owed")
        else:
            continue
        changed = [place for place, _ in (*t.inputs, *t.outputs) if not place.startswith(own)]
        if any(place in effects.read or effects.forces(place) or place == poison and effects.turns_on(place)
               for place in changed):
            return "death" if t.kind == "die" else "hit"
    return None


def _blocked_effect(net: PetriNet, player: str, kind: str, effects: CombatEffects) -> tuple[str | None, list[str]]:
    """The moves outside combat's own (`COMBAT_KINDS`) that read attacker `kind` as blocked: (why
    one of them may change the damage, None when none does; the trigger places the others wait
    on, which must be empty). A trigger the blocks feed is `CombatEffects.block_trigger`'s."""
    pair, blocked = f"pair:{player}:{kind}:", f"blockedKind:{player}:{kind}"
    stepped = {place for t in net.transitions.values() if t.kind == "pass" and t.side == player
               and any(p in {phase_place(player, "declareBlockers"), phase_place(player, "firstStrikeDamage")}
                       for p, _ in t.inputs)
               for place, _ in t.outputs if place.startswith("trig:")}
    fed = {place for t in net.transitions.values() if t.kind == "block" for place, _ in t.outputs}
    pending: set[str] = set()
    for t in net.transitions.values():
        if t.kind in COMBAT_KINDS:
            continue
        places = [place for place, _ in (*t.inputs, *t.reads)] + [g.place for g in t.guards]
        if not any(place.startswith(pair) or place == blocked for place in places):
            continue
        trigger = waits_on(t)
        if trigger is None:
            if (why := effects.blocked_effect(t)) is not None:
                return why, []
        elif trigger in stepped:
            return "step", []
        elif trigger not in fed:
            pending.add(trigger)
    return None, sorted(pending)


def damage_snapshots(net: PetriNet, player: str) -> dict[str, str]:
    """What `player`'s passes out of the declare-blockers step copy as the damage step begins:
    each place set to another place's count -> that place. A trampler's excess reads the damage
    already marked on its blockers (`marked:`) there, not where a fight or a burn spell put it."""
    out: dict[str, str] = {}
    for t in net.transitions.values():
        if t.kind != "pass" or t.side != player or \
                not any(place == phase_place(player, "declareBlockers") for place, _ in t.inputs):
            continue
        for place, weight in t.outputs:
            if place in t.resets and isinstance(weight, Lin) and weight.const == 0 and \
                    len(weight.terms) == 1 and weight.terms[0][0] == 1:
                out[place] = weight.terms[0][1]
    return out


# -- the composition ------------------------------------------------------------------------------


@dataclass
class AttackerArcs:
    """One attacker kind's part of the bound."""

    place: str
    """Its attackers not blocked yet (`atk:`)."""
    blocks: list[Transition] = field(default_factory=list)
    """Its first blocks (`evasion`), then its joins."""
    hits: list[Lin] = field(default_factory=list)
    strikes: list[Over] = field(default_factory=list)
    first: list[FirstStrike] = field(default_factory=list)
    """The blockers' strikes that come before its own in the second damage step."""
    lethal: list[Guard] = field(default_factory=list)
    gains: list[LifeGain] = field(default_factory=list)
    """The life the blockers' strikes on it give the defender."""
    early: bool = False
    """It deals damage in the first-strike damage step."""
    poison: bool = False
    """Its damage to the defender is poison counters (infect), not life lost."""
    pending: list[str] = field(default_factory=list)
    """Trigger places of abilities on a blocked attacker of the kind: a token there, no bound."""
    unknown: str | None = None
    """Why the bound abstains when this kind attacks, None when every arc is understood."""

    def killed_first(self, marking: Mapping[str, float], owed: Mapping[str, float]) -> bool:
        """The strikes `owed` (place -> strikes) kill a blocked attacker of the kind in the
        first-strike damage step. For one attacker of the kind: damage is marked per kind."""
        total = 0.0
        for strike in self.first:
            dealt = owed.get(strike.owed, 0.0) / strike.steps * strike.dealt.value(marking)
            if dealt > 0 and strike.destroys:
                return True
            total += dealt
        return total > 0 and any(marking.get(g.place, 0.0) + total >= g.rhs.value(marking) for g in self.lethal)


class Dealt(NamedTuple):
    """What a combat does to the defender, each toward its own total."""

    life: float
    """Life lost, less the life gained."""
    poison: float
    """Poison counters."""


class CombatModel:
    """`player`'s combat as the bound reads it: each attacker kind's blocks and damage arcs."""

    def __init__(self, net: PetriNet, player: str, *, required: Sequence[Guard] = ()) -> None:
        self.net = net
        self.player = player
        self.required = tuple(required)
        """The block requirements (`petri_combat.block_requirements`): the declaration ends once they hold."""
        self.attackers: dict[str, AttackerArcs] = {}
        self.attacks = sorted((t for t in net.transitions.values() if t.kind == "attack" and t.side == player),
                              key=lambda t: t.id)
        sources = {place for t in self.attacks
                   for place, _ in t.outputs if place.startswith("atk:")}
        life = _hurt(net, player)[0]
        self.riders: list[Lin] = []
        """Damage that lands with the first unblocked hit, whichever attacker makes it (the pumps
        until end of turn kept per player): each `hit` that takes no attacker."""
        self.rider_unknown = False
        for t in net.transitions.values():
            if t.kind == "hit" and t.side == player and not any(
                    place.startswith(("atk:", "struck:")) for place, _ in t.inputs):
                for place, weight in t.outputs:
                    if place == life and isinstance(weight, Lin):
                        self.riders.append(weight)
                    elif place == life:
                        self.rider_unknown = True
        damage: dict[str, tuple[list[Lin] | str, list[Over] | str]] = {}
        read: set[str] = set().union(*(expr_reads(w) for w in self.riders))
        for place in sorted(sources):
            kind = place.split(":", 2)[2]
            damage[place] = hits, strikes = unblocked(net, player, kind), trample(net, player, kind)
            weights = [*(hits if not isinstance(hits, str) else ()),
                       *(over.weight for over in (strikes if not isinstance(strikes, str) else ()))]
            read = read.union(*(expr_reads(w) for w in weights))
        self.effects = CombatEffects(net, player, read)
        self.snapshots = damage_snapshots(net, player)
        between = between_steps(net, player, self.effects)
        for place, (hits, strikes) in damage.items():
            kind = place.split(":", 2)[2]
            arcs = AttackerArcs(place, [*evasion(net, player, kind), *joins(net, player, kind)],
                                first=first_strikes(net, player, kind), lethal=lethal_damage(net, player, kind))
            arcs.unknown = next((reason for t in arcs.blocks if (reason := _block_shape(t, self.effects))), None)
            if isinstance(hits, str):
                arcs.unknown = arcs.unknown or hits
            else:
                arcs.hits = hits
            if isinstance(strikes, str):
                arcs.unknown = arcs.unknown or strikes
            else:
                arcs.strikes = strikes
            arcs.gains = lifelink(net, player, kind)
            arcs.early = bool({"firstStrike", "doubleStrike"} & set(net.kinds[(player, kind)]["keywords"]))
            if between is not None and (arcs.first or arcs.early):
                arcs.unknown = arcs.unknown or f"firstStrike:{between}"
            infect = poisons(net, player, kind)
            arcs.poison = bool(infect)
            if infect is None:
                arcs.unknown = arcs.unknown or "mixed"
            why, arcs.pending = _blocked_effect(net, player, kind, self.effects)
            if why is not None:
                arcs.unknown = arcs.unknown or f"blockedEffect:{why}"
            self.attackers[place] = arcs

    @cached_property
    def library(self) -> LibrarySources:
        """What takes cards out of the defender's library (read when it is first asked for)."""
        return LibrarySources(self.net, self.player)

    def attacking(self, marking: Mapping[str, float]) -> list[AttackerArcs]:
        """The attacker kinds in this combat: unblocked, or blocked in a pair."""
        return [arcs for arcs in self.attackers.values()
                if marking.get(arcs.place, 0.0) > 0 or any(marking.get(over.pair, 0.0) > 0 for over in arcs.strikes)
                or marking.get("blockedKind:" + arcs.place[4:], 0.0) > 0]

    def abstains(self, marking: Mapping[str, float]) -> str | None:
        """Why there is no bound at `marking` (a primitive's name), None when there is one."""
        attacking = self.attacking(marking)
        for arcs in attacking:
            if arcs.unknown is not None:
                return arcs.unknown
            if any(marking.get(place, 0.0) > 0 for place in arcs.pending):
                return "blockedEffect:pending"
            count = marking.get(arcs.place, 0.0) + marking.get("blockedKind:" + arcs.place[4:], 0.0)
            if count > 1 and arcs.first and any(not over.first for over in arcs.strikes):
                return "firstStrike:shared"
        if any(arcs.early for arcs in attacking) and any(
                gain.late and (marking.get(gain.blocking, 0.0) > 0 or marking.get("bf" + gain.blocking[8:], 0.0) > 0)
                for arcs in attacking for gain in arcs.gains):
            return "lifelink"
        if self.rider_unknown and attacking:
            return "damage"
        return None

    def resolved(self, marking: Mapping[str, float]) -> Mapping[str, float]:
        """`marking` once the triggers its blocks fed have resolved, as the net resolves them
        (all forced, `CombatEffects.block_trigger`); itself when none waits."""
        if any(marking.get(place, 0.0) > 0 for place in self.effects.fed):
            return self.net.settle(marking)
        return marking

    def as_damage_begins(self, marking: Mapping[str, float]) -> Mapping[str, float]:
        """`marking` with what the pass into the damage step copies (`damage_snapshots`) already
        copied; itself outside the declare-blockers step or when there is nothing to copy."""
        if marking.get(phase_place(self.player, "declareBlockers"), 0.0) < 1:
            return marking
        copied = {place: marking.get(source, 0.0) for place, source in self.snapshots.items()
                  if marking.get(source, 0.0) != marking.get(place, 0.0)}
        return {**marking, **copied} if copied else marking

    def left(self, marking: Mapping[str, float]) -> Dealt:
        """What the defender can still take of each before it loses."""
        q = self.effects.defender
        return Dealt(marking.get(f"startLife:{q}", 0.0) + marking.get(f"lifeGained:{q}", 0.0) - marking.get(f"lifeLost:{q}", 0.0),
                     POISON - marking.get(f"poison:{q}", 0.0))

    def damage_through(self, marking: Mapping[str, float]) -> float:
        """The damage the defender takes from this combat as `marking` declares it (`dealt`), as one
        number in life: poison scaled to the life left, whichever of the two comes nearer to killing.
        It reaches the life left when the combat is lethal."""
        return self._through(marking)[0]

    def _through(self, marking: Mapping[str, float]) -> tuple[float, float]:
        """(`damage_through`, the total that comes less near, 0 when no poison is dealt): a block that
        only lowers the second one is progress too, when both are lethal."""
        life, poison = self.dealt(marking)
        if poison <= 0 and not any(arcs.poison for arcs in self.attacking(marking)):
            return life, 0.0
        left = self.left(marking)
        scaled = poison * max(1.0, left.life) / max(1.0, left.poison)
        return max(life, scaled), min(life, scaled)

    def dealt(self, marking: Mapping[str, float]) -> Dealt:
        """What the defender takes from this combat as `marking` declares it, life lost and poison
        counters apart: each unblocked
        attacker's hits, each blocked attacker's excess over its blockers (`trample`; not the one
        a first striker killed before it struck), what lands with the first unblocked hit, and the
        life the triggers still waiting on those blocks take from the defender, less what they
        give it and what its blockers' own strikes do (`lifelink`): under 0 when it ends up with more
        life than it had. Only where `abstains` is None."""
        declared, marking = marking, self.resolved(marking)
        total = poison = 0.0
        if marking is not declared:
            defender = self.effects.defender
            poison = marking.get(f"poison:{defender}", 0.0) - declared.get(f"poison:{defender}", 0.0)
            for place, sign in ((f"lifeLost:{defender}", 1.0), (f"lifeGained:{defender}", -1.0)):
                total += sign * (marking.get(place, 0.0) - declared.get(place, 0.0))
        marking = self.as_damage_begins(marking)
        free = False
        for arcs in self.attackers.values():
            count = marking.get(arcs.place, 0.0)
            through = self.tramples(arcs, marking)
            if count > 0:
                free = True
                for weight in arcs.hits:
                    through += count * weight.value(marking)
            if arcs.poison:
                poison += through
            else:
                total += through
            total -= self.healed(arcs, marking)
        if free:
            for weight in self.riders:
                total += weight.value(marking)
        return Dealt(total, poison)

    def healed(self, arcs: AttackerArcs, marking: Mapping[str, float]) -> float:
        """The life the blockers of one kind's attackers give the defender by striking them."""
        return sum(owed * gain.weight.value(marking) for gain in arcs.gains if (owed := marking.get(gain.owed, 0.0)) > 0)

    def tramples(self, arcs: AttackerArcs, marking: Mapping[str, float]) -> float:
        """What the blocked attackers of one kind deal over their blockers at `marking`."""
        over = [(blocked, strike) for strike in arcs.strikes if (blocked := marking.get(strike.pair, 0.0)) > 0]
        if over and arcs.first and arcs.killed_first(marking, marking):
            over = [(blocked, strike) for blocked, strike in over if strike.first]
        return sum(blocked * strike.weight.value(marking) for blocked, strike in over)

    def unmet(self, marking: Mapping[str, float]) -> set[str]:
        """The places of the block requirements that do not hold at `marking`: attackers still to
        block (`atk:`), creatures that still have to block (`bf:`). Empty: the declaration is legal."""
        return {g.place for g in self.required if not g.holds(marking)}

    def least(self, marking: Mapping[str, float]) -> tuple[float, tuple[str, ...]] | None:
        """The declaration found that lets the least damage through, no block included where that is
        legal: (damage through, its blocks' ids). None when none found obeys the block requirements."""
        best = self.strongest(marking, 1)
        if self.unmet(marking):
            return best[0] if best else None
        none = self.damage_through(marking)
        return best[0] if best and best[0][0] < none else (none, ())

    def strongest(self, marking: Mapping[str, float], limit: int) -> list[tuple[float, tuple[str, ...]]]:
        """The block declarations that let the least damage through, the least first (among
        equals the fewest blocks): (damage through, the blocks' ids in the order to fire them,
        first blocks before joins). At most `limit`; the empty declaration is not listed.

        A beam over the net's own blocks: from each declaration kept, every enabled block that
        lowers the damage (or, at equal damage, the other of life and poison: `_through`), or that a
        requirement asks for (`unmet`), is tried, and the `2 * limit` best go on (at least 4). A declaration that leaves a requirement unmet goes on but is not
        listed: the defender cannot make it. The search is
        greedy, so the least listed is an upper bound on the true least; it never lists a
        declaration the net does not allow, and a block that stops nothing is not added."""
        order = [t for arcs in self.attacking(marking) for t in arcs.blocks]
        order.sort(key=lambda t: (join(t), t.id))
        at = {t.id: i for i, t in enumerate(order)}
        width = max(4, 2 * limit)
        beam: list[tuple[tuple[float, float], tuple[str, ...], dict[str, float]]] = [(self._through(marking), (), dict(marking))]
        found: dict[tuple[str, ...], tuple[float, float]] = {}
        for _ in range(64):
            reached: dict[tuple[str, ...], tuple[tuple[float, float], dict[str, float]]] = {}
            for (value, other), chosen, current in beam:
                asked = self.unmet(current)
                for t in order:
                    if not self.net.enabled(current, t):
                        continue
                    key = tuple(sorted((*chosen, t.id), key=at.__getitem__))
                    if key in reached or key in found:
                        continue
                    child = self.net.fire(current, t)
                    through = self._through(child)
                    if through[0] < value - EPS or through[0] <= value + EPS and through[1] < other - EPS or any(place in asked for place, _ in t.inputs):
                        reached[key] = (through, child)
            if not reached:
                break
            ranked = sorted(reached.items(), key=lambda item: (item[1][0], item[0]))
            for key, (through, child) in ranked:
                if not self.unmet(child):
                    found[key] = through
            beam = [(through, key, child) for key, (through, child) in ranked[:width]]
        best = sorted(found.items(), key=lambda item: (item[1], len(item[0]), item[0]))[:limit]
        return [(through[0], key) for key, through in best]
