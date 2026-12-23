"""Where a subgoal comes from: what would have to change for an all-out attack to be lethal.

The subgoal planner (`subgoal.py`) looks for a way to reach a condition; this module proposes the
conditions. It asks the combat bound (`combat_bound.py`) how much an all-out attack from here
deals against the block that lets the least through. When that falls short of the defender's
life, each block primitive has one generator (`GENERATORS`) that reads, from the net's own block
and damage arcs, the conditions that would close the gap:

| Primitive | Subgoal proposed |
|---|---|
| `unblocked` | an attacker strong enough, with nothing left that can block it; or enough of the pumps that land with the first unblocked hit |
| `evasion` | the same for a kind of the attacker's card that fewer creatures can block (it gained flying, say) |
| `menace` | the same for a kind only two creatures can block together: at most one of them left |
| `single_block` | so few untapped creatures able to block that the attackers they leave alone are lethal |
| `trample` | the attacker's power over the toughness left in front of it: all its possible blockers together, or each one alone when only one may block it |
| `blocker_cap` | the guard that lets a second creature join the block closed, and then the `trample` condition for each blocker alone |
| `cant_block` | a prohibition guard on a block, true now, made false: one that makes the attack lethal alone, else a set of them that does |
| `empty_library` | the opponent's library down to what the attack and the cards I keep still take out of it, a draw among them |
| `kept_home` | what keeps a creature of mine from attacking gone, when the attack with it is lethal: a prohibition on the attack lifted, the mana an attack tax asks for kept (or its source gone) |
| `direct_damage` | the defender's life down to what the attack takes anyway, by losses outside combat (a ping, a drain, burn); and down to nothing, with no attack at all; the same for its poison counters |

**Life lost outside combat** counts with combat damage: where a move of mine or a trigger can take life
before combat, the conditions on an attacker's damage read it too (`Shortfall.drained`), so a pump and
a ping add up. `direct_damage` is the one subgoal proposed where there is no attack to read.

**Two totals.** An attacker with infect gives poison counters, the others take life, and each condition
aims at the total its attacker deals to (`Shortfall.short`): what is missing there, what the other
attackers add to that same total, and what moves outside combat add to it (`drained`: proliferate or
a poison counter given count with infect as a ping does with life). A kind that gains infect
is asked for the whole of the other total.

**The library.** The opponent also loses by drawing from an empty library (`library_total.py`): a third total,
the cards left plus one draw. What each source takes is not all known before it is used, so its subgoals
(`library_goals`) name the sources they keep: each still there, the mana for them all, and the
cards already out of the library, with what those sources and the attack will take, enough. Nothing is
proposed where every source together cannot reach the total. The same subgoals are read once blocks are
declared (`SubgoalPlanner._after_blocks`), where a move may add to what a kept card takes.

**An attack tax.** Where my attack costs mana, every condition on the attack comes with one more: my
sources left can still pay for the attackers it counts (`Shortfall.paid`). Where they cannot pay for
all my creatures, the number is that of the best attack found, an estimate (`attackTax`).

A subgoal is a list of `Guard`s over the places of the main phase, all of which must hold. It is
neither sufficient (the opponent then blocks otherwise) nor claimed to be necessary: the planner
only looks for it, and the proof search judges each position reached.

**An estimate is enough here.** The bound abstains (`CombatModel.abstains`) when its number could
be wrong. A gate needs the right number; a subgoal only needs to point somewhere, and the proof
search judges what it leads to. So where the reason is an effect on top of a combat the bound does
read (`ESTIMATED`), the subgoals are read as if that effect did nothing, and counted
(`Shortfall.estimated`). Where the damage or the blocks themselves are not read (`mixed`, a cost to
block, a weight that is not linear) nothing is proposed; a kind with such arcs is left out; a guard
whose right side is not linear has no opposite here. Each is counted under its name. First and
double strike and the block triggers the bound reads change the numbers in these conditions, not
their shape (`Shortfall.excess`). `join` has no generator: one more creature on an attacker matters only
through `trample` and `blocker_cap`.

**A win after combat.** Every condition above asks that the attack alone be lethal. `after_combat` asks
the other question of a position: once the attack is over, blocked as well as it can be, do my cards
left finish it this turn? (A blocker damaged in combat that a small burn spell now kills, a creature
whose death deals damage, burn for the life left.) Yes, and the planner has the proof search
judge the attack from there.
"""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from functools import cached_property

from .adversarial import AndOrSearch
from .block_answers import block_parts
from .combat_bound import MUST_BLOCK, AttackerArcs, Dealt, blocker_cap, cant_block, join, menace
from .library_total import LibrarySources, Source
from .mover import Mover
from .petri import POISON, Guard, Lin, Transition, expr_reads
from .relaxed import INF

NOT_BEFORE_COMBAT = frozenset({"pass", "attack", "block", "draw", "assign", "strike", "hit"})
"""The transitions that never fire while the planner searches."""
ATTACK_TAX = "attackTax"
"""The estimate's name where a tax keeps some of my creatures home."""
DIRECT_DAMAGE = "direct_damage"
"""The primitive of the subgoals on the defender's life itself."""
EMPTY_LIBRARY = "empty_library"
"""The primitive of the subgoals on the cards left in the opponent's library."""
KEPT_SETS = 2000
"""Sets of sources to keep that `library_goals` looks at."""
LIBRARY_GOALS = 12
"""The subgoals it proposes at most, the nearest to the total first."""
KEPT_COPIES = 3
"""The uses of one source it counts at most."""
KEPT_HOME = "kept_home"
"""The primitive of the subgoals on what keeps my creatures from attacking."""
BIG = 1e6
"""The weight that switches a guard off (as the net's own guards use it)."""
LOW = -1e12
"""The floor of a linear form that may go negative."""
NOTHING = "subgoal:zero"
"""A place that never holds a token: the left side of a condition on a linear form alone."""
ESTIMATED = (MUST_BLOCK, "lifelink", "blockedEffect", "blockTrigger", "firstStrike")
"""The bound's reasons to abstain (their family) that leave its arcs readable: an effect tied to a
block, or a rule on who must block. Subgoals are read without that effect."""
IN_COMBAT = 4
"""What a finish before combat damage counts for in moves, over one after combat (`finish`)."""
MY_ACTIONS = frozenset({"cast", "activate", "land"})
"""The moves `after_combat` counts in a plan."""


@dataclass(frozen=True)
class Subgoal:
    """Conditions to reach before combat, all together."""

    primitive: str
    label: str
    conditions: tuple[Guard, ...]

    def reached(self, marking: Mapping[str, float]) -> bool:
        return all(g.holds(marking) for g in self.conditions)


# -- linear forms and conditions ------------------------------------------------------------------


def add(a: Lin, b: Lin, scale: float = 1.0) -> Lin:
    """a + scale * b, with no floor."""
    terms: dict[str, float] = {}
    for coef, place, _ in a.terms:
        terms[place] = terms.get(place, 0.0) + coef
    for coef, place, _ in b.terms:
        terms[place] = terms.get(place, 0.0) + scale * coef
    return Lin(a.const + scale * b.const, tuple((c, p, False) for p, c in terms.items() if c), LOW)


def at_least(form: Lin, need: float) -> Guard:
    """`form` >= `need`."""
    return Guard(NOTHING, ">=", add(Lin(need), form, -1.0))


def at_most(places: Iterable[str], count: float) -> Guard:
    """The tokens of `places` together <= `count`."""
    return Guard(NOTHING, ">=", Lin(-count, tuple((1.0, p, False) for p in places), LOW))


def negated(guard: Guard) -> Guard | None:
    """The opposite of a guard on whole tokens, None when its right side is not linear."""
    if not isinstance(guard.rhs, Lin):
        return None
    step = 1.0 if guard.op == "<=" else -1.0
    rhs = Lin(guard.rhs.const + step, guard.rhs.terms, guard.rhs.floor + step)
    return Guard(guard.place, ">=" if guard.op == "<=" else "<=", rhs)


def estimable(reason: str) -> bool:
    """The bound abstains for an effect on top of a combat it reads: good enough for a subgoal."""
    return reason.split(":", 1)[0] in ESTIMATED


def mana_yields(mover: Mover, player: str) -> dict[str, float]:
    """The most mana one tap of each source makes, by the place it taps (convoke left out)."""
    out: dict[str, float] = {}
    for ability in mover.mana:
        if not ability.provenance.get("convoke"):
            made = sum(w.constant() or 0.0 for p, w in ability.outputs if p == f"mana:{player}")
            for place, _ in ability.inputs:
                if not place.startswith("mana:"):
                    out[place] = max(out.get(place, 0.0), made)
    return out


# -- the shortfall --------------------------------------------------------------------------------


class Shortfall:
    """An all-out attack from a position, against the block that lets the least through."""

    def __init__(self, search: AndOrSearch, marking: Mapping[str, float]) -> None:
        self.search = search
        self.net = search.net
        self.player = search.player
        self.opponent = search.opponent
        self.marking = marking
        self.model = search._combat_model()
        self.abstained: Counter[str] = Counter()
        self.estimated: Counter[str] = Counter()
        """Why the numbers here are an estimate (`ESTIMATED`), by the bound's reason."""
        self.missing = 0.0
        """The damage the attack lacks to be lethal by the nearer of the two totals, in life
        (`CombatModel.damage_through`; 0: lethal, or no attack to read)."""
        self.blocked: Mapping[str, float] | None = None
        """The attack with the block that lets the least through declared; None: no attack read."""
        self.least = Dealt(0.0, 0.0)
        """The life and the poison the attack deals through that block (0: no attack read)."""
        self.left = self.model.left(marking)
        """The life the defender has as it blocks, and the poison counters it can still take (now,
        when no attack is read)."""
        position = search._blocks_position(marking)
        if position is None:
            return
        reason = self.model.abstains(position)
        if reason is not None:
            if not estimable(reason):
                self.abstained[reason] += 1
                return
            self.estimated[reason] += 1
        if search.unpaid(position):
            self.estimated[ATTACK_TAX] += 1
        self.attacking = self.model.attacking(position)
        self.count = {arcs.place: position.get(arcs.place, 0.0) for arcs in self.attacking}
        declared: Mapping[str, float] = position
        best = self.model.least(position)
        if best is None:  # no declaration found obeys the block requirements
            self.estimated[MUST_BLOCK] += 1
            best = (self.model.damage_through(position), ())
        for tid in best[1]:
            declared = self.net.fire(declared, tid)
        self.position = position
        self.blocked = declared
        self.declared = self.model.as_damage_begins(self.model.resolved(declared))
        self.least = self.model.dealt(declared)
        self.left = self.model.left(position)
        self.missing = max(0.0, self.life - best[0])

    @property
    def life(self) -> float:
        return self.left.life

    def short(self, poison: bool) -> float:
        """What the attack lacks to be lethal by one of the two totals alone."""
        return max(0.0, self.left[poison] - self.least[poison])

    @cached_property
    def burns(self) -> bool:
        """A move of mine or a trigger may take the defender's life before combat. (Read when a
        condition asks: most positions valued ask for none.)"""
        return self._grows(f"lifeLost:{self.opponent}")

    @cached_property
    def poisons(self) -> bool:
        """The same for its poison counters. What only adds to those there (proliferate) counts once
        it has one."""
        return self._grows(f"poison:{self.opponent}")

    def _grows(self, total: str) -> bool:
        some = self.marking.get(total, 0.0) > 0
        return any(p == total and w.constant() != 0 and (some or total not in expr_reads(w))
                   for t in self.net.transitions.values()
                   if (t.urgent or t.side in (None, self.player)) and t.kind not in NOT_BEFORE_COMBAT
                   for p, w in t.outputs)

    def paid(self, position: Mapping[str, float]) -> Guard | None:
        """My mana sources left pay what the attack declared at `position` costs (one unit of mana per
        unit, whatever its colour). None when it costs nothing now."""
        owed = Lin(0.0, (), LOW)
        for place in self.model.attackers:
            t = self.net.transitions.get(place.replace("atk:", "attack:", 1))
            # (a creature put onto the battlefield attacking was not at home: it pays nothing)
            count = min(position.get(place, 0.0), self.marking.get("bf" + place[3:], 0.0))
            if t is not None and count > 0 and t.generic is not None and isinstance(t.generic[1], Lin):
                owed = add(owed, t.generic[1], count)
        if owed.value(self.marking) <= 0:
            return None
        made = mana_yields(self.search.my_moves, self.player)
        sources = Lin(0.0, tuple((n, place, False) for place, n in sorted(made.items()) if n > 0), LOW)
        return at_least(add(sources, owed, -1.0), 0.0)

    def drained(self, form: Lin, poison: bool = False) -> Lin:
        """`form`, a damage, with the life the defender loses from here on outside combat (`poison`:
        with the poison counters it gets)."""
        if poison:
            total = f"poison:{self.opponent}"
            return add(form, Lin(-self.marking.get(total, 0.0), ((1.0, total, False),), LOW)) if self.poisons else form
        if not self.burns:
            return form
        lost, gained = f"lifeLost:{self.opponent}", f"lifeGained:{self.opponent}"
        return add(form, Lin(self.marking.get(gained, 0.0) - self.marking.get(lost, 0.0),
                             ((1.0, lost, False), (-1.0, gained, False)), LOW))

    def closes(self, conditions: Iterable[Guard]) -> bool:
        """Whether the same attack is lethal through every block once `conditions` hold, nothing
        else changed: each one's place set to its right side, the declarations searched again."""
        changed = dict(self.position)
        for g in conditions:
            changed[g.place] = g.rhs.value(self.position)
        return self._least(changed) >= self.life

    def _least(self, position: Mapping[str, float]) -> float:
        best = self.model.least(position)
        return self.model.damage_through(position) if best is None else best[0]

    def lethal_alone(self) -> bool:
        """Whether the attackers of one kind are lethal through every block with the others at
        home: a creature that stays may keep on what its attack, once blocked, turns off."""
        for arcs in self.attacking if len(self.attacking) > 1 else ():
            position = dict(self.position)
            for other in self.attacking:
                if other is not arcs:
                    home = f"bf:{self.player}:{self.kind(other)}"
                    position[home] = position.get(home, 0.0) + position.pop(other.place, 0.0)
            if self._least(position) >= self.life:
                return True
        return False

    def stops_me(self, guard: Guard) -> bool:
        """The guard also closes my own pass out of the main phase: a choice that waits, which holds
        every move until it is made, not a rule about blocks."""
        passing = self.net.transitions.get(f"pass:{self.player}:main1")
        return passing is not None and any(repr(g) == repr(guard) for g in passing.guards)

    def _now(self, form: Lin) -> Lin:
        """A damage weight on the main phase's places."""
        return Lin(form.const, tuple((c, self.model.snapshots.get(p, p), h) for c, p, h in form.terms), LOW)

    def kind(self, arcs: AttackerArcs) -> str:
        return arcs.place.split(":", 2)[2]

    def variants(self, arcs: AttackerArcs) -> list[AttackerArcs]:
        """The kinds the attacker's card may be (`arcs` first): a pump, a counter or a keyword
        gained moves a creature to another kind. Those the bound cannot read are counted."""
        card = self.net.kinds[(self.player, self.kind(arcs))]["card"]
        out = [arcs]
        for other in self.model.attackers.values():
            if other is arcs or self.net.kinds.get((self.player, self.kind(other)), {}).get("card") != card:
                continue
            if other.unknown is not None and not estimable(other.unknown):
                self.abstained[other.unknown] += 1
                continue
            out.append(other)
        return out

    def present(self, arcs: AttackerArcs) -> Guard:
        """One creature of the kind untapped on my side."""
        return Guard(f"bf:{self.player}:{self.kind(arcs)}", ">=", Lin(1.0))

    def power(self, arcs: AttackerArcs) -> Lin:
        total = Lin(0.0, (), LOW)
        for weight in arcs.hits:
            total = add(total, self._now(weight))
        return total

    def need(self, arcs: AttackerArcs, variant: AttackerArcs | None = None) -> float:
        """What one attacker of the kind must get through, the others dealing what they do now.
        `variant`: once it is of that kind, toward the total that one deals to."""
        if variant is not None and variant.poison != arcs.poison:
            return self.short(variant.poison)  # it adds nothing to that total now
        through = sum(self.declared.get(arcs.place, 0.0) * w.value(self.declared) for w in arcs.hits)
        through += self.model.tramples(arcs, self.declared)
        if not arcs.poison:
            through -= self.model.healed(arcs, self.declared)
        return self.short(arcs.poison) + through / max(1.0, self.count.get(arcs.place, 1.0))

    def first_blocks(self, arcs: AttackerArcs) -> list[Transition]:
        return [t for t in arcs.blocks if not join(t)]

    def blockers(self, arcs: AttackerArcs) -> list[str]:
        """The places of the creatures the net lets block the kind."""
        return sorted({f"bf:{self.opponent}:{b}" for t in self.first_blocks(arcs) for b in block_parts(t)[3]})

    def excess(self, arcs: AttackerArcs) -> dict[str, Lin]:
        """Per creature that may block the kind alone, by its place: what still tramples over, in
        every damage step together (none in the second one when that creature's first strike kills
        the attacker as it is now), with what the block's own triggers add."""
        out: dict[str, Lin] = {}
        for t in self.first_blocks(arcs):
            names = block_parts(t)[3]
            made = {p: w.value(self.marking) for p, w in t.outputs}
            strikes = [over for over in arcs.strikes if over.pair in made]
            if len(names) != 1 or not strikes:
                continue
            killed = arcs.killed_first(self.marking, made)
            total = Lin(0.0, (), LOW)
            for over in strikes:
                if over.first or not killed:
                    total = add(total, self._now(self._triggered(over.weight, made)))
            out[f"bf:{self.opponent}:{names[0]}"] = total
        return out

    def healed(self, arcs: AttackerArcs) -> dict[str, float]:
        """Per creature that may block the kind alone, by its place: the life its strikes give the
        opponent (lifelink), as it is now. Only those that give some; none where the kind deals
        poison, which no life makes up for."""
        out: dict[str, float] = {}
        for t in self.first_blocks(arcs) if arcs.gains and not arcs.poison else ():
            names = block_parts(t)[3]
            life = self.model.healed(arcs, {**self.marking, **{p: w.value(self.marking) for p, w in t.outputs}})
            if len(names) == 1 and life > 0:
                out[f"bf:{self.opponent}:{names[0]}"] = life
        return out

    def _triggered(self, form: Lin, made: Mapping[str, float]) -> Lin:
        """A damage weight once the bounded triggers of a block (`made`: what it puts, by place)
        have resolved: their constant bonuses on the places it reads."""
        gained: dict[str, float] = {}
        for trigger, bonuses in self.model.effects.fed.items():
            for place, amount in bonuses.items():
                gained[place] = gained.get(place, 0.0) + amount * made.get(trigger, 0.0)
        return Lin(form.const + sum(c * gained.get(p, 0.0) for c, p, _ in form.terms), form.terms, form.floor)

    def capped(self, arcs: AttackerArcs) -> bool:
        """Only one creature may block the kind now: no join, or each one closed by its cap."""
        joins = [t for t in arcs.blocks if join(t)]
        return all(any(blocker_cap(g) and not g.holds(self.marking) for g in t.guards) for t in joins)


# -- one generator per primitive ------------------------------------------------------------------


def _alone(gap: Shortfall, arcs: AttackerArcs, variant: AttackerArcs, primitive: str, left: float) -> Subgoal:
    """`variant` unblocked (at most `left` creatures able to block it) and strong enough."""
    need = gap.need(arcs, variant)
    return Subgoal(primitive, f"{gap.kind(variant)} unblocked for {need:g}",
                   (gap.present(variant), at_most(gap.blockers(variant), left),
                    at_least(gap.drained(gap.power(variant), variant.poison), need)))


def _by_blockers(gap: Shortfall, primitive: str) -> list[Subgoal]:
    """The attackers of every kind sorted by who can block them: `primitive`'s own."""
    able = {place for arcs in gap.model.attackers.values() for place in gap.blockers(arcs)}
    out = []
    for arcs in gap.attacking:
        for variant in gap.variants(arcs):
            two = any(menace(t) for t in gap.first_blocks(variant))
            found = "menace" if two else "evasion" if set(gap.blockers(variant)) < able else "unblocked"
            if found == primitive:
                out.append(_alone(gap, arcs, variant, primitive, 1.0 if two else 0.0))
    return out


def unblocked_goals(gap: Shortfall) -> list[Subgoal]:
    out = _by_blockers(gap, "unblocked")
    blockers = sorted({p for arcs in gap.attacking for p in gap.blockers(arcs)})
    attackers = sum(gap.count.values())
    for rider in gap.model.riders:
        # pumps kept per player land with the first unblocked hit: one attacker must get past
        form = gap._now(rider)
        out.append(Subgoal("unblocked", "the pumps on an unblocked attacker",
                           (at_least(gap.drained(form), form.value(gap.marking) + gap.short(False)), at_most(blockers, attackers - 1))))
    return out


def evasion_goals(gap: Shortfall) -> list[Subgoal]:
    return _by_blockers(gap, "evasion")


def menace_goals(gap: Shortfall) -> list[Subgoal]:
    return _by_blockers(gap, "menace")


def single_block_goals(gap: Shortfall) -> list[Subgoal]:
    """How many blockers the attack can face and still be lethal, each stopping the most it can: by
    the attackers that take life, by those that give poison."""
    return [*_single_block(gap, False), *_single_block(gap, True)]


def _single_block(gap: Shortfall, poison: bool) -> list[Subgoal]:
    total = 0.0
    stops: list[tuple[int, float]] = []
    """Per attacker that can be blocked: (the creatures it takes, the damage that stops)."""
    legal: set[str] = set()
    for arcs in gap.attacking:
        if arcs.poison != poison:
            continue
        power = gap.power(arcs).value(gap.marking)
        count = int(gap.count[arcs.place])
        total += count * power
        here = [p for p in gap.blockers(arcs) if gap.marking.get(p, 0.0) > 0]
        if not here:
            continue
        legal |= set(gap.blockers(arcs))
        excess, healed = gap.excess(arcs), gap.healed(arcs)
        over = [max(0.0, excess[p].value(gap.marking) if p in excess else 0.0) - healed.get(p, 0.0) for p in here]
        size = 2 if any(menace(t) for t in gap.first_blocks(arcs)) else 1
        stops += [(size, power - min(over, default=0.0))] * count
    blockers = int(sum(gap.marking.get(p, 0.0) for p in legal))
    if total < gap.left[poison] or not stops:
        return []  # not lethal even with nobody to block
    best = [0.0] * (blockers + 1)
    for size, stopped in stops:
        for n in range(blockers, size - 1, -1):
            best[n] = max(best[n], best[n - size] + stopped)
    left = max(n for n in range(blockers + 1) if total - best[n] >= gap.left[poison])
    if left >= blockers:
        return []  # the count alone does not explain the shortfall (creatures joining a trampler's block)
    return [Subgoal("single_block", f"at most {left} creatures able to block", (at_most(sorted(legal), left),))]


def _over_each(gap: Shortfall, variant: AttackerArcs, need: float) -> tuple[Guard, ...]:
    """`need` goes over whichever creature blocks `variant` alone: per kind that may, none of it
    left untapped or enough excess over it, the life its strikes give made up for (one guard, as
    the net writes such a choice)."""
    healed = gap.healed(variant)
    return tuple(Guard(place, "<=", Lin(BIG * (form.const - need - healed.get(place, 0.0) + 1.0),
                                        tuple((BIG * c, p, False) for c, p, _ in form.terms), 0.0))
                 for place, form in sorted((p, gap.drained(f, variant.poison)) for p, f in gap.excess(variant).items()))


def trample_goals(gap: Shortfall) -> list[Subgoal]:
    out = []
    for arcs in gap.attacking:
        for variant in gap.variants(arcs):
            excess = gap.excess(variant)
            if not excess:
                continue
            need = gap.need(arcs, variant)
            if gap.capped(variant):
                over = _over_each(gap, variant, need)
            else:
                # they may all block it: its power less the toughness of every creature able to
                power = gap.power(variant)
                healed = gap.healed(variant)
                walls = tuple((-max(0.0, add(power, form, -1.0).value(gap.marking)) - healed.get(place, 0.0), place, False)
                              for place, form in sorted(excess.items()))
                over = (at_least(gap.drained(add(power, Lin(0.0, walls, LOW)), variant.poison), need),)
            out.append(Subgoal("trample", f"{gap.kind(variant)} tramples over for {need:g}",
                               (gap.present(variant), *over)))
    return out


def blocker_cap_goals(gap: Shortfall) -> list[Subgoal]:
    out = []
    for arcs in gap.attacking:
        for variant in gap.variants(arcs):
            caps: dict[str, Guard] = {}
            for t in variant.blocks:
                if join(t):
                    caps.update({repr(g): g for g in t.guards if blocker_cap(g) and g.holds(gap.marking)})
            if not caps or not gap.excess(variant):
                continue
            for _, cap in sorted(caps.items()):
                closed = negated(cap)
                if closed is None:
                    gap.abstained["blocker_cap"] += 1
                    continue
                need = gap.need(arcs, variant)
                out.append(Subgoal("blocker_cap", f"one blocker at most on {gap.kind(variant)}, over it for {need:g}",
                                   (gap.present(variant), closed, *_over_each(gap, variant, need))))
    return out


def cant_block_goals(gap: Shortfall) -> list[Subgoal]:
    """The prohibitions that make the attack lethal: each one that does alone; when none does, a set
    of them with none to spare. Nothing when all of them together leave it short."""
    guards: dict[str, Guard] = {}
    for arcs in gap.attacking:
        for t in arcs.blocks:
            if all(gap.marking.get(p, 0.0) >= (w.constant() or 0.0) for p, w in t.inputs if p.startswith("bf:")):
                guards.update({repr(g): g for g in t.guards if cant_block(g) and g.holds(gap.marking) and not gap.stops_me(g)})
    opposite = []
    for _, guard in sorted(guards.items()):
        closed = negated(guard)
        if closed is None:
            gap.abstained["cant_block"] += 1
            continue
        opposite.append(closed)
    if not opposite or not gap.closes(opposite):
        return []
    alone = [Subgoal("cant_block", f"{g.place} forbids a block", (g,)) for g in opposite if gap.closes((g,))]
    if alone:
        return alone
    needed = list(opposite)
    for g in opposite:
        fewer = [x for x in needed if x is not g]
        if gap.closes(fewer):
            needed = fewer
    return [Subgoal("cant_block", f"{len(needed)} blocks forbidden", tuple(needed))]


def kept_home_goals(gap: Shortfall) -> list[Subgoal]:
    """The attack with the creatures that stay home, when it is lethal: every one a tax alone keeps
    there; those a prohibition stops, one kind at a time, else all together."""
    search = gap.search
    at = search.attack_step(gap.marking)
    closed: dict[str, list[Guard]] = {}
    for t in search.attack_moves() if at is not None else ():
        shut = [g for g in t.guards if g.family == "prohibition" and at is not None and not g.holds(at)]
        if shut and at is not None and all(at.get(p, 0.0) >= 1 for p, _ in t.inputs if p.startswith("bf:")):
            closed[t.id] = shut
    unpaid = at is not None and (gap.estimated[ATTACK_TAX] > 0 or gap.blocked is None and search.unpaid(at))
    out: list[Subgoal] = []
    for opened in [*([()] if unpaid else []), *((tid,) for tid in closed), *([tuple(closed)] if len(closed) > 1 else [])]:
        if len(opened) > 1 and out:
            break  # one of them alone is enough
        position = search.attack_regardless(gap.marking, opened)
        if position is None:
            continue
        reason = gap.model.abstains(position)
        if reason is not None and not estimable(reason):
            gap.abstained[reason] += 1
            continue
        if gap._least(position) < gap.life:
            continue
        guards = {repr(g): g for tid in opened for g in closed[tid]}
        price = gap.paid(position)
        conditions = (*(g for _, g in sorted(guards.items())), *([price] if price is not None else ()))
        if conditions:
            names = ", ".join(tid.split(":", 2)[2] for tid in opened) or "every creature"
            out.append(Subgoal(KEPT_HOME, f"{names} may attack", conditions))
    return out


def direct_damage_goals(gap: Shortfall) -> list[Subgoal]:
    """The defender's life down to what the attack takes through every block; and to nothing, for a win
    that needs no attack (or whose moves tap the attackers). The same for its poison counters."""
    them = gap.opponent
    price = None if gap.blocked is None else gap.paid(gap.position)
    all_life = Lin(0.0, ((1.0, f"startLife:{them}", False), (1.0, f"lifeGained:{them}", False)), LOW)
    totals = [("life", f"lifeLost:{them}", all_life, gap.least.life)] if gap.burns else []
    if gap.poisons:
        totals.append(("poison counters", f"poison:{them}", Lin(float(POISON)), gap.least.poison))
    return [Subgoal(DIRECT_DAMAGE, f"{left:g} {what} left before combat",
                    (Guard(place, ">=", add(whole, Lin(-left))), *([price] if price is not None and left else ())))
            for what, place, whole, dealt in totals for left in sorted({max(0.0, dealt), 0.0}, reverse=True)]


def _keepable(library: LibrarySources, marking: Mapping[str, float]) -> list[list[tuple[int, Source | None]]]:
    """Per source there, the ways to keep it: not at all, or so many uses of one of its moves (those
    that may take the most; two that take the same are one)."""
    out = []
    for (_, spends), group in library.groups.items():
        uses = int(min(library.uses(spends, marking), KEPT_COPIES))
        if uses < 1:
            continue
        most = max(s.most.cards for s in group)
        best = {repr(s.form): s for s in group if s.most.cards == most}
        ways: list[tuple[int, Source | None]] = [(0, None)]
        out.append(ways + [(n, s) for s in best.values() for n in range(1, uses + 1)])
    return out


def library_goals(search: AndOrSearch, marking: Mapping[str, float], *, attack: float = 0.0,
                  draws: bool = False) -> list[Subgoal]:
    """The library emptied, and a draw after that, by what is already done, the `attack` (the cards it
    takes; `draws`: some by a draw) and a set of my sources kept for later: one subgoal per set that the
    mana pays for and that could be enough, the nearest first. The cards a kept source takes are read
    from the marking, so a move that adds to them (a creature returned to the hand a spell empties) is
    progress. Empty when all the sources there cannot reach the total (`LibrarySources.possible`)."""
    library = search._combat_model().library
    if not library.possible(marking):
        return []
    pool = f"mana:{search.player}"
    made = mana_yields(search.my_moves, search.player)
    sources = Lin(0.0, ((1.0, pool, False), *((n, place, False) for place, n in sorted(made.items()) if n > 0)), LOW)
    total = sources.value(marking)
    gone = Lin(0.0, ((1.0, library.out, False), (1.0, library.asked, False)), LOW)
    need = gone.value(marking) + library.left(marking) - attack
    found: list[tuple[float, float, int, Subgoal]] = []
    for kept in itertools.islice(itertools.product(*_keepable(library, marking)), KEPT_SETS):
        chosen = [(n, s) for n, s in kept if s is not None]
        cost = sum(n * s.mana(marking, pool) for n, s in chosen)
        most = sum(n * s.most.cards for n, s in chosen)
        if cost > total or most + attack < library.left(marking) and chosen:
            continue
        if chosen and not draws and not any(s.most.draws for _, s in chosen):
            continue  # nothing left to ask for the last card
        spent: Counter[str] = Counter()
        form = gone
        for n, s in chosen:
            form = add(form, s.form, n)
            for place, amount in s.spends:
                spent[place] += int(n * amount)
        if any(marking.get(place, 0.0) < n for place, n in spent.items()):
            continue
        conditions = (at_least(form, need), *(Guard(p, ">=", Lin(float(n))) for p, n in sorted(spent.items())),
                      *([at_least(sources, cost)] if cost else ()))
        names = ", ".join(f"{n} {s.move.label or s.move.id}" for n, s in chosen) or "nothing"
        found.append((need - form.value(marking), cost, len(found), Subgoal(
            EMPTY_LIBRARY, f"{need:g} cards out of the library, keeping {names}", conditions)))
    found.sort(key=lambda item: item[:3])
    return [goal for *_, goal in found[:LIBRARY_GOALS]]


def empty_library_goals(gap: Shortfall) -> list[Subgoal]:
    """`library_goals` before combat: with the attack against the block that lets the least damage
    through (what its blocks and its unblocked attackers take), and with no attack at all."""
    library = gap.model.library
    if not library.possible(gap.marking):
        return []
    goals = library_goals(gap.search, gap.marking)
    if gap.blocked is not None:
        declared = gap.search.their_moves.settle(gap.blocked)
        hits = library.unblocked(declared)
        asked = declared.get(library.asked, 0.0) - gap.marking.get(library.asked, 0.0)
        attack = library.left(gap.marking) - library.left(declared) + (hits.cards if hits.cards < INF else 0.0)
        if attack > 0:
            price = gap.paid(gap.position)
            more = library_goals(gap.search, gap.marking, attack=attack, draws=asked + hits.draws > 0)
            goals += [replace(g, conditions=(*g.conditions, *([price] if price is not None else ()))) for g in more]
    return goals


GENERATORS: dict[str, Callable[[Shortfall], list[Subgoal]]] = {
    "unblocked": unblocked_goals,
    "evasion": evasion_goals,
    "menace": menace_goals,
    "single_block": single_block_goals,
    "trample": trample_goals,
    "blocker_cap": blocker_cap_goals,
    "cant_block": cant_block_goals,
    KEPT_HOME: kept_home_goals,
    DIRECT_DAMAGE: direct_damage_goals,
    EMPTY_LIBRARY: empty_library_goals,
}
"""Block primitive (`combat_bound.py`), damage outside combat or the library -> the subgoals it proposes for a
shortfall."""


SAY_THEIR_OWN = (KEPT_HOME, DIRECT_DAMAGE, EMPTY_LIBRARY)
"""The generators that need no attack to read, and say themselves what one costs."""


def falls_short(search: AndOrSearch, marking: Mapping[str, float]) -> bool:
    """The bound reads an attack from `marking`, and neither all my attackers nor those of one kind
    alone are lethal. False where the bound says nothing sure (it abstains, or there is no attack)."""
    gap = Shortfall(search, marking)
    return gap.missing > 0 and not gap.estimated and not gap.lethal_alone()


def after_combat(search: AndOrSearch, marking: Mapping[str, float]) -> tuple[int, float] | None:
    """What a win after combat still takes from a main-phase position: (my casts and activations in
    the relaxed plan that finishes it this turn, the life the defender has left then, or the poison
    counters it can still take when those are fewer and it has some, or the cards left in its library
    when my sources could empty it), once I attack with
    everything against the block that lets the least through and both sides pass to the end of
    combat. (0, 0) when that wins by itself; None when my cards left cannot finish it this turn, even
    relaxed, or when there is no attack to read. It orders positions and proves nothing."""
    gap = Shortfall(search, marking)
    return None if gap.blocked is None else finish(search, gap.blocked)


def finish(search: AndOrSearch, blocked: Mapping[str, float]) -> tuple[int, float] | None:
    """`after_combat`'s reading of one attack, from the position with its blocks declared. Where my
    cards left cannot finish once combat is over, they may still do so before the damage (a move
    that only counts while an attacker is blocked or undamaged): the same reading of the declared
    position, `IN_COMBAT` moves further so that it comes after most finishes after combat."""
    declared = search.their_moves.settle(blocked)
    end = search._combat_outcome(declared)[0]
    over = search.terminal(end, horizon=False)
    if over is not None:
        return (0, 0.0) if over == "win" else None
    if not search.my_turn(end):
        return None
    model = search._combat_model()
    life, poison = model.left(end)
    if poison < POISON:
        life = min(life, poison)
    if model.library.possible(end):
        life = min(life, model.library.left(end))
    for position, further in ((end, 0), (declared, IN_COMBAT)):
        left = _this_turn(search, position)
        if left is not None:
            return left + further, life
    return None


def _this_turn(search: AndOrSearch, position: Mapping[str, float]) -> int | None:
    """My casts and activations in the relaxed plan that wins from `position` this turn, if any."""
    found = search.h(position)
    if found.h == INF or f"pass:{search.player}:cleanup" in found.plan:
        return None  # out of reach, or a win of a later turn
    moves = [search.net.transitions[tid] for tid in found.plan if search.net.move(tid) is not None]
    return sum(t.kind in MY_ACTIONS and t.side == search.player for t in moves)


def propose(search: AndOrSearch, marking: Mapping[str, float],
            estimated: Counter[str] | None = None) -> tuple[list[Subgoal], Counter[str]]:
    """The subgoals at a main-phase position that do not hold yet, in the generators' order, and
    what the generators abstained on (by primitive). `estimated`: counts the reasons that made the
    subgoals an estimate (`ESTIMATED`)."""
    gap = Shortfall(search, marking)
    if estimated is not None:
        estimated.update(gap.estimated)
    if gap.blocked is not None and gap.missing <= 0:
        return [], gap.abstained
    makers: Iterable[str] = GENERATORS if gap.blocked is not None else SAY_THEIR_OWN  # (no attack to read)
    price = None if gap.blocked is None else gap.paid(gap.position)
    goals = []
    for name in makers:
        for goal in GENERATORS[name](gap):
            if price is not None and name not in SAY_THEIR_OWN:  # (these say their own)
                goal = replace(goal, conditions=(*goal.conditions, price))
            if not goal.reached(marking):
                goals.append(goal)
    return goals, gap.abstained
