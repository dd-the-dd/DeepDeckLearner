"""Net builder, layer 11: what cards add to combat and damage.

Owns fights, damage to each creature and its fates, regeneration, pending destructions, the
moves on blocked creatures, and the marks that follow a creature to another kind.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .petri_build_abilities import AbilitiesBuilder
from .petri_build_core import EachTaken
from .petri_combat import _dies, _gains_life, _strike_steps, _to_graveyard
from .petri_ir import _is_type, _keyword_abilities, _kind_matches, _number, _x_entering
from .petri_kinds import (
    LIFE_ON_DAMAGE,
    MADE_TOKEN,
    UNKNOWN_KINDS,
    _lasting,
    _present,
    in_play_places,
    lineage,
    power_of,
    toughness_left,
    toughness_of,
)
from .petri_net import (
    AFTER_CHECKS,
    BIG_GUARD,
    Expr,
    Guard,
    Least,
    Lin,
    Transition,
    carried_const,
    const,
    tokens,
)
from .petri_unread import approximation_arc
from .petri_zones import (
    BATTLEFIELD_ZONES,
    COMBAT_SCRATCH,
    IDLE_ZONES,
    IN_PLAY_ZONES,
    phase_place,
    sorcery_window,
)


def _indestructible(definition: Mapping[str, Any]) -> bool:
    """Whether a permanent's card has indestructible printed (CR 702.12b)."""
    return any(a.get("kind") == "indestructible" for a in _keyword_abilities(definition))


def _fight(definition: Mapping[str, Any]) -> dict[str, Any] | None:
    """A spell's fight between a chosen creature of its caster's and a chosen creature of
    another player's, and the fixed +X/+Y the spell gives the first (0, 0 if none)."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
        fight = next((e for e in effects if e.get("kind") == "fightPermanents"), None)
        first, second = ((fight or {}).get(k) or {} for k in ("first", "second"))
        if fight is None or first.get("kind") != "chosenTarget" or second.get("kind") != "chosenTarget":
            continue
        pump = (0.0, 0.0)
        for e in effects:
            values = [e.get(k) or {} for k in ("power", "toughness")]
            if e.get("kind") == "modifyPowerToughness" and (e.get("object") or {}).get("id") == first.get("id") and \
                    all(v.get("kind") == "integer" for v in values):
                pump = (_number(values[0].get("value")), _number(values[1].get("value")))
        return {"pump": pump, "first": str(first.get("id"))}
    return None


def _deathtouch_mark(dealt: Lin, info: Mapping[str, Any], toughness: Lin) -> Lin:
    """The damage a fighter marks: its power, and for a deathtouch one the other's toughness too
    (any damage it deals is lethal, CR 702.2b), so the marked damage reaches it."""
    if "deathtouch" not in info["keywords"]:
        return dealt
    return Lin(dealt.const + toughness.const, (*dealt.terms, *toughness.terms), floor=dealt.floor)


class CombatBuilder(AbilitiesBuilder):
    """What cards add to combat and damage."""

    def blocked_attacker_shrinks(self) -> None:
        """-X/-X that kills an attacking creature kills a blocked one too (CR 704.5f): a blocked
        attacker waits in its pair place (`pair:`, `add_combat`), not with the unblocked ones
        (`atk`). Per such lethal variant, one per pair place of its kind: it takes the pair (no
        more strikes from it) and one of the kind's blocked attackers, as its death of damage
        does. A pump that moves the attacker to its pumped kind (`_pump_variants`) moves its pair
        (`_blocked_pump`): it stays blocked. Run once combat is made."""
        for t in list(self.net.transitions.values()):
            if t.provenance.get("effect") != "modifyPowerToughness" or t.id not in self.target_bases:
                continue
            at = next((i for i, (p, _) in enumerate(t.inputs) if p.startswith("atk:")), None)
            if at is None:
                continue
            _, q, kind = t.inputs[at][0].split(":", 2)
            blocked = f"blockedKind:{q}:{kind}"
            alive = next((p for p, _ in t.outputs if p.startswith(f"atk:{q}:")), None)
            for pair in sorted(p for p, attacker in self.net.pairs.items() if attacker == (q, kind)):
                if alive is not None:
                    self._blocked_pump(t, at, pair, alive)
                    continue
                variant = replace(
                    t, id=f"{t.id}#blocked:{pair.split(':', 3)[3]}", label=f"{t.label} (blocked)",
                    inputs=[*t.inputs[:at], (pair, const(1)), *t.inputs[at + 1:],
                            (blocked, Least(const(1), tokens(blocked)))],
                    reads=list(t.reads), guards=list(t.guards), outputs=list(t.outputs), resets=list(t.resets),
                    transfers=list(t.transfers), provenance={**t.provenance, "blocked": pair})
                self.net.add(variant)
                self.target_bases[variant.id] = self.target_bases[t.id]

    def _blocked_pump(self, t: Transition, at: int, pair: str, alive: str) -> None:
        """The pump `t` of an attacker (its input `at`) on one blocked in `pair`: it leaves for the
        same pair of its pumped kind (`alive`, the attacking place `t` puts it in), still blocked
        by the same creatures (CR 509.1h). It takes with it what one block of that pair put down
        (the strikes owed both ways, its first blockers, the count of blocked attackers): in the
        declare-blockers step nothing of it is spent yet, so two attackers of the kind blocked
        alike each keep their own. Not once a creature joined the kind's blocks (`helped`): which
        attacker it blocks is not kept."""
        _, q, kind = t.inputs[at][0].split(":", 2)
        into = alive.split(":", 2)[2]
        block = next((b for b in self.net.transitions.values() if b.kind == "block"
                      and any(p == pair for p, _ in b.outputs)), None)
        if block is None or f"pair:{q}:{into}:{pair.split(':', 3)[3]}" not in self.net.places:
            return
        base = f":{q}:{kind}"
        mine = [(p, w) for p, w in block.outputs if p[p.index(":"):].startswith(f"{base}:") or
                p == f"blockedKind{base}"]
        moved = [(f"{p[:p.index(':')]}:{q}:{into}{p[p.index(':') + len(base):]}", w) for p, w in mine]
        if any(p not in self.net.places for p, _ in moved):
            return
        guards = [*t.guards, *(Guard(p, "<=", const(0)) for p in (f"helped{base}",) if p in self.net.places)]
        variant = replace(
            t, id=f"{t.id}#blocked:{pair.split(':', 3)[3]}", label=f"{t.label} (blocked)",
            inputs=[*t.inputs[:at], *t.inputs[at + 1:], *mine],
            reads=[*t.reads, (phase_place(q, "declareBlockers"), const(1))], guards=guards,
            outputs=[*(arc for arc in t.outputs if arc[0] != alive), *moved], resets=list(t.resets),
            transfers=list(t.transfers), provenance={**t.provenance, "blocked": pair})
        self.net.add(variant)
        self.target_bases[variant.id] = self.target_bases[t.id]

    def zero_toughness_dies(self) -> None:
        """A creature with toughness 0 or less is put into its owner's graveyard (CR 704.5f), as a
        state-based check: an urgent move from each place of a kind whose printed toughness is 0
        or less, while its bonuses leave it there (a card whose toughness is not a number, `*`,
        is left out: its toughness is not read). It dies: its dies triggers fire. A kind an
        end-of-turn shrink or -1/-1 counters reach (`shrunk`) dies once that leaves it no toughness.

        The copies of a kind share their toughness, so they all die in the same check, in one
        event (CR 704.3): the net takes them one at a time, and each one that died counts in
        `dying:` until none of the kind is left, so a watcher of "another creature dies" still
        sees the copies that died with it (CR 603.10a, `zone_change_signals`)."""
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card") or kind)) or {}
            printed = str(definition.get("toughness", ""))
            if (q, kind) in self.shrunk and kind not in UNKNOWN_KINDS and (q, kind) not in self.zero_dies_done:
                # toughEot <= -(its body's toughness + its lasting bonuses)
                rhs = Lin(-float(info["toughness"]), tuple((-c, place, h) for c, place, h in _lasting(q, kind, info, "tough")),
                          floor=-1e9)
                self._zero_dies(q, kind, info, Guard(f"toughEot:{q}:{kind}", "<=", rhs))
                self.zero_dies_done.add((q, kind))
                continue
            if kind in UNKNOWN_KINDS or info.get("parents") or not printed.lstrip("-").isdigit() or float(printed) > 0:
                continue
            # tough + toughEot <= -printed; a creature entering with X counters has its toughness
            # read over its kind's (`x_variants`, as a live one's is): tough + toughEot <= -kind's
            base = float(info["toughness"]) if _x_entering(definition) else float(printed)
            left = Lin(-base, ((-1.0, f"toughEot:{q}:{kind}", False),), floor=-1e9)
            self._zero_dies(q, kind, info, Guard(f"tough:{q}:{kind}", "<=", left))

    def _zero_dies(self, q: str, kind: str, info: Mapping[str, Any], zero: Guard) -> None:
        """The urgent deaths of the copies of `kind` with no toughness (`zero`), one per zone they
        may be in, each counted in `dying:` until the check is over (`dying_together`)."""
        dying = self.net.place(f"dying:{q}:{kind}", "counter", q, f"{kind} dying in this check")
        for place, suffix, leaves in self._wheres(q, kind):
            self.net.add(Transition(
                f"zero:{q}:{kind}:dies{suffix}", "die", q, info.get("card"),
                f"{kind} dies with no toughness", urgent=True, guards=[zero],
                inputs=[(place, const(1)), *_dies(q), *leaves],
                outputs=[*_to_graveyard(q, info), (dying, const(1))]))

    def fights(self) -> None:
        """A spell that has a creature of its caster's fight a creature of another player's
        (`fightPermanents` of two chosen targets, CR 701.12): one variant per pair of kinds, both
        there. Each deals damage equal to its power to the other (a pump on the first target in
        the same spell counts, on its kind's end-of-turn bonus); the damage is marked on both
        kinds with a `fought` token, and `fought_deaths` then kills a creature whose marked damage
        reaches its toughness. A fighter whose damage gains life (lifelink, or an Aura's lifegain
        on it) gains its controller that much; one enchanted by another player's such Aura gains
        the Aura's controller that much, in a variant on a creature that Aura enchants (and the
        plain variant on one it doesn't). A deathtouch fighter's damage is lethal (CR 702.2b): it marks
        the other's toughness besides its power. Run once every kind is registered."""
        fought: set[tuple[str, str]] = set()
        foreign = self._foreign_lifegain()
        for side in ("me", "opponent"):
            foe = "opponent" if side == "me" else "me"
            for name, definition in sorted(self.definitions[side].items()):
                fight = _fight(definition)
                if fight is None:
                    continue
                pump = fight["pump"]
                mine = [(k, i) for (q, k), i in sorted(self.net.kinds.items()) if q == side and k not in UNKNOWN_KINDS]
                theirs = [(k, i) for (q, k), i in sorted(self.net.kinds.items()) if q == foe and k not in UNKNOWN_KINDS]
                for t in [t for t in self.net.transitions.values() if t.kind == "cast" and t.side == side
                          and t.card == name]:
                    if not mine or not theirs:
                        break
                    del self.net.transitions[t.id]
                    outputs = list(t.outputs)
                    if pump[0] and (f"powerEot:{side}", const(pump[0])) in outputs:
                        outputs.remove((f"powerEot:{side}", const(pump[0])))  # on the fighter's kind instead
                    # counters the spell puts on the fighter's target go on the fighter (the same
                    # decision): that kind fights, with them; a variant without them (a fighter
                    # that does not meet their condition) is for the kinds that would not get them
                    bound = t.provenance.get("countersTarget") == fight["first"]
                    on = (t.provenance.get("countersSide"), t.provenance.get("counters")) \
                        if bound and t.provenance.get("counters") else None
                    unmet = set(t.provenance.get("uncountered") or ()) if bound else set()
                    placed = float(t.provenance.get("countersPlaced") or 0.0) if on is not None else 0.0
                    for (a, a_info), (b, b_info) in ((x, y) for x in mine for y in theirs):
                        if on is not None and on != (side, a) or f"{side}:{a}" in unmet:
                            continue
                        # with its pump and its counters (the counters are put before the fight)
                        hit_b = Lin(a_info["power"] + pump[0] + placed, power_of(side, a, a_info).terms)
                        hit_a = power_of(foe, b, b_info)
                        marked_b = _deathtouch_mark(hit_b, a_info, toughness_of(foe, b, b_info))
                        marked_a = _deathtouch_mark(hit_a, b_info, toughness_of(side, a, a_info))
                        gains = [*([(f"lifeGained:{side}", hit_b)] if _gains_life(a_info["keywords"]) else []),
                                 *([(f"lifeGained:{foe}", hit_a)] if _gains_life(b_info["keywords"]) else [])]
                        for (a_aura, a_guards), (b_aura, b_guards) in (
                                (x, y) for x in self._enchanted_options(foreign, side, a)
                                for y in self._enchanted_options(foreign, foe, b)):
                            more = [*([(f"lifeGained:{a_aura[0]}", hit_b)] if a_aura else []),
                                    *([(f"lifeGained:{b_aura[0]}", hit_a)] if b_aura else [])]
                            suffix = "".join(f"@{aura[1]}" for aura in (a_aura, b_aura) if aura)
                            self.net.add(Transition(
                                f"{t.id}@fight:{a}:{b}{suffix}", t.kind, t.side, t.card,
                                f"{t.label}: {a} fights {b}",
                                inputs=list(t.inputs), reads=list(t.reads),
                                guards=[*t.guards, _present(side, a), _present(foe, b), *a_guards, *b_guards],
                                outputs=[*outputs, (f"boostEot:{side}:{a}", carried_const(pump[0])),
                                         (f"toughEot:{side}:{a}", carried_const(pump[1])),
                                         (f"dmg:{side}:{a}", marked_a), (f"dmg:{foe}:{b}", marked_b), *gains, *more,
                                         (self.net.place(f"fought:{side}:{a}", "rule", side), const(1)),
                                         (self.net.place(f"fought:{foe}:{b}", "rule", foe), const(1))],
                                resets=list(t.resets), generic=t.generic, max_fires=t.max_fires,
                                provenance={**t.provenance, "fight": [a, b]}))
                        fought |= {(side, a), (foe, b)}
        for q, kind in sorted(fought):
            # the fight's damage is marked: lethal, the creature dies from the place it is in
            info = self.net.kinds[(q, kind)]
            mark, marked, toughness = f"fought:{q}:{kind}", f"dmg:{q}:{kind}", toughness_left(q, kind, info)
            unhurt = "indestructible" in info["keywords"]  # the damage stays marked
            for zone in () if unhurt else BATTLEFIELD_ZONES:
                self.net.add(Transition(
                    f"fought:{q}:{kind}:dies{'' if zone == 'bf' else '@' + zone}", "die", q, info.get("card"),
                    f"{kind} dies of the fight", urgent=True,
                    guards=[Guard(mark, ">=", const(1)), Guard(marked, ">=", toughness)],
                    inputs=[(f"{zone}:{q}:{kind}", const(1)), *_dies(q), (marked, tokens(marked)), (mark, tokens(mark))],
                    outputs=_to_graveyard(q, info)))
            self.net.add(Transition(
                f"fought:{q}:{kind}:lives", "sweep", q, info.get("card"), f"{kind} survives the fight", urgent=True,
                guards=[Guard(mark, ">=", const(1)), *([] if unhurt else [
                    Guard(marked, "<=", Lin(toughness.const - 1, toughness.terms, floor=-1e9))])],
                inputs=[(mark, tokens(mark))]))

    def _foreign_lifegain(self) -> dict[tuple[str, str], list[tuple[str, str, str]]]:
        """The Auras whose controller gains the damage the creature they enchant deals
        (`LIFE_ON_DAMAGE`), on another player's creature kinds: (Aura side, Aura, link place) per
        kind. On their own side's creature the keyword is the kind's own."""
        out: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
        for key, attached in sorted(getattr(self, "attached", {}).items()):
            if LIFE_ON_DAMAGE not in attached["keywords"]:
                continue
            side, name = key.split(":", 1)
            prefix = f"enchants:{side}:{name}:"
            for place in sorted(self.net.places):
                if place.startswith(prefix):
                    q, _, kind = place[len(prefix):].partition(":")
                    if q != side and kind:
                        out[(q, kind)].append((side, name, place))
        return out

    @staticmethod
    def _enchanted_options(foreign: Mapping[tuple[str, str], list[tuple[str, str, str]]], q: str,
                           kind: str) -> list[tuple[tuple[str, str] | None, list[Guard]]]:
        """The creature of a kind a fight takes: one another player's lifegain Aura enchants (that
        player gains its damage), or, when one of the kind is not enchanted by any, a plain one."""
        auras = foreign.get((q, kind)) or []
        if not auras:
            return [(None, [])]
        here = tuple((1.0, f"{zone}:{q}:{kind}", False) for zone in BATTLEFIELD_ZONES)
        plain = [Guard(place, "<=", Lin(-1.0, here, floor=-1e9)) for _, _, place in auras]
        return [(None, plain), *(((side, name), [Guard(place, ">=", const(1))]) for side, name, place in auras)]

    def damage_leaves(self) -> None:
        """Damage marked on a creature leaves with it (CR 120.6: a permanent that leaves the
        battlefield is a new object): once no creature of a kind is left on the battlefield, the
        kind's marked damage is spent, whatever took the last one away (a return to hand, an
        exile, a change of kind). Run after the combat net."""
        pairs: dict[tuple[str, str], list[str]] = defaultdict(list)
        for place, owner in self.net.pairs.items():
            pairs[owner].append(place)
        for (q, kind), info in sorted(self.net.kinds.items()):
            others = tuple((-1.0, p, False) for p in (*(f"{zone}:{q}:{kind}" for zone in (*BATTLEFIELD_ZONES, "struck", "done")
                                                         if zone != "bf"), *pairs.get((q, kind), [])))
            minus = f"mctr:{q}:{kind}"
            if kind not in UNKNOWN_KINDS and minus in self.net.places:
                # its -1/-1 counters leave with the last creature of the kind (a new object, CR 400.7)
                self.net.add(Transition(
                    f"mctr:{q}:{kind}:leaves", "clear", q, info.get("card"), f"the counters on {kind} leave with it",
                    urgent=True, guards=[Guard(minus, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others,
                                                                                                          floor=-1e9))],
                    inputs=[(minus, tokens(minus))]))
            if kind not in UNKNOWN_KINDS:
                # so does the damage on each creature of the kind, with the last one
                each = self.net.place(f"dmgEach:{q}:{kind}", "rule", q)
                self.net.add(Transition(
                    f"dmgEach:{q}:{kind}:leaves", "clear", q, info.get("card"),
                    f"the damage on each {kind} leaves with them", urgent=True,
                    guards=[Guard(each, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others, floor=-1e9))],
                    inputs=[(each, tokens(each))]))
            marked = f"dmg:{q}:{kind}"
            if kind in UNKNOWN_KINDS or marked not in self.net.places:
                continue
            self.net.add(Transition(
                f"dmg:{q}:{kind}:leaves", "clear", q, info.get("card"), f"the damage on {kind} leaves with it",
                urgent=True, guards=[Guard(marked, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others,
                                                                                                         floor=-1e9))],
                inputs=[(marked, tokens(marked))]))

    def take_each(self) -> None:
        """"Destroy each permanent a filter accepts" (CR 701.7), or exile it, or return it to its
        owner's hand, or tap it (`each_destroys`): every creature of each kind the filter accepts and every
        copy of each other permanent card it accepts, on each side it reaches. The move counts
        those there (`taken:zone:side:kind`); each then leaves by an urgent move of its own
        (`taken_leave`), before anything else happens, so each sets off its triggers as any other
        permanent that leaves does. Those tapped change place with the move. A one-mode spell (at most one mode chosen) with such an effect
        in more than one mode: one move per mode."""
        for t in list(self.net.transitions.values()):
            pending = [p for p, _ in t.outputs if p in self.each_destroys]
            if not pending:
                continue
            modes: list[str | None] = [] if t.provenance.get("mode") else \
                [*sorted({str(self.each_destroys[p].mode) for p in pending if self.each_destroys[p].mode is not None})]
            del self.net.transitions[t.id]
            for mode in modes or [None]:
                chosen = [p for p in pending if mode is None or self.each_destroys[p].mode in {None, mode}]
                variant = replace(t, id=t.id if mode is None else f"{t.id}#{mode}",
                                  inputs=list(t.inputs), outputs=[arc for arc in t.outputs if arc[0] not in pending],
                                  transfers=list(t.transfers), resets=list(t.resets),
                                  provenance={**t.provenance, **({"mode": mode} if mode else {})})
                for place in chosen:
                    self._take_each_arcs(variant, self.each_destroys[place])
                self.net.add(variant)

    def _take_each_arcs(self, t: Transition, each: EachTaken) -> None:
        """What `t` counts for `taken_leave`. "Each other": one copy of its source stays; with
        several there the net does not know which, and flags it (`approxEachOther`). The return of
        what is exiled is not read (`approxEachReturns`)."""
        for q in each.sides:
            found: list[tuple[str, bool]] = []  # each kind or card taken, whether it may be the source
            for (k_side, kind), info in sorted(self.net.kinds.items()):
                # a token a card makes with no kind of its own (`token:card:i`) is a creature token,
                # not its maker
                made = kind.startswith("token:")
                definition = MADE_TOKEN if made else self.definitions.get(q, {}).get(str(info.get("card") or kind))
                if k_side == q and kind not in UNKNOWN_KINDS and definition is not None and \
                        self.kind_accepts(definition, info, each.where) and \
                        not (each.zone == "gy" and "indestructible" in info["keywords"]):
                    found.append((kind, info.get("card") == t.card and not info.get("token")))
            found += [(card, card == t.card) for card, definition in sorted(self.definitions.get(q, {}).items())
                      if not any(_is_type(definition, kind) for kind in ("Creature", "Instant", "Sorcery"))
                      and self._matches(definition, each.where) and f"bf:{q}:{card}" in self.net.places
                      and not (each.zone == "gy" and _indestructible(definition))]
            sources: list[tuple[float, str, bool]] = []
            for name, source in found:
                zones = IN_PLAY_ZONES if (q, name) in self.net.kinds else ("bf", "tapped")
                there = tuple((1.0, f"{zone}:{q}:{name}", False) for zone in zones if f"{zone}:{q}:{name}" in self.net.places)
                stays = each.other and source and q == t.side
                sources += there if stays else ()
                if each.zone == "tapped":
                    tapped = self.net.place(f"tapped:{q}:{name}", "card", q)
                    t.transfers += [(p, tapped) for z in ("bf", "new") if not stays
                                    and (p := f"{z}:{q}:{name}") in self.net.places]
                    continue
                t.outputs.append((self.net.place(f"taken:{each.zone}:{q}:{name}", "rule", q),
                                  Lin(-1.0 if stays else 0.0, there, floor=0.0)))
                self.each_taken.add((each.zone, q, name))
            if sources:
                flag, room = approximation_arc(self.net, "EachOther")
                t.outputs.append((flag, Least(room, Lin(-1.0, tuple(sources), floor=0.0))))
        if each.zone == "gy" and t.side == "opponent" and self._no_regeneration(t) and \
                any(p.startswith("shield:me:") for p in self.net.places):
            t.outputs.append(approximation_arc(self.net, "Regeneration"))  # `taken_leave` lets it regenerate
        if each.returns:
            t.outputs.append(approximation_arc(self.net, "EachReturns"))

    def _wheres(self, q: str, kind: str) -> list[tuple[str, str, list[tuple[str, Expr]]]]:
        """(place, id suffix, what else it leaves) of each place a creature of `kind` is in on the
        battlefield: a battlefield zone, an unblocked attacker between or after its strikes
        (`struck`, `done`), or a blocked attacker in its pair place (`pair:`, CR 506.4), which
        leaves the kind's blocked attackers too (`blockedKind`)."""
        blocked = f"blockedKind:{q}:{kind}"
        wheres: list[tuple[str, str, list[tuple[str, Expr]]]] = [
            (f"{zone}:{q}:{kind}", "" if zone == "bf" else f"@{zone}", []) for zone in IN_PLAY_ZONES
            if f"{zone}:{q}:{kind}" in self.net.places]
        return wheres + [(pair, f"@blocked:{pair.split(':', 3)[3]}", [(blocked, Least(const(1), tokens(blocked)))])
                         for pair in sorted(self.net.pairs) if self.net.pairs[pair] == (q, kind)]

    def taken_leave(self) -> None:
        """Each permanent a move took with the others (`take_each`) leaves the battlefield, one
        urgent move per place it may be in, for the graveyard, exile or its owner's hand (a token
        ceases to exist). They all leave before any state-based action or trigger. A destroyed
        creature with a regeneration shield stays (`_regenerate`). A destroyed Aura's links stay:
        `auras_leave` sees it gone. Run once combat exists."""
        for zone, q, name in sorted(self.each_taken):
            taken, info = f"taken:{zone}:{q}:{name}", self.net.kinds.get((q, name))
            card = str((info or {}).get("card") or name)
            definition = self.definitions.get(q, {}).get(card) or {}
            if info is not None:
                wheres, counts, dead = self._wheres(q, name), _dies(q), _to_graveyard(q, info)
            else:
                wheres = [(f"{z}:{q}:{name}", "" if z == "bf" else f"@{z}", []) for z in ("bf", "tapped")
                          if f"{z}:{q}:{name}" in self.net.places]
                counts = [(f"perms:{q}", const(1)), *((f"{count}:{q}", const(1)) for kind, count in (
                    ("Land", "lands"), ("Artifact", "artifacts")) if _is_type(definition, kind))]
                token = name in self.pieces.get(q, set()) - self.borrowed.get(q, set()) or \
                    "Token" in str(definition.get("typeLine") or "")
                dead = [] if token else [(f"gy:{q}", const(1)), (f"gy:{q}:{name}", const(1))]
            # a card exiled is counted only
            outputs = [(f"{zone}{p[2:]}", w) for p, w in dead if zone != "exile" or p == f"gy:{q}"]
            shield = f"shield:{q}:{name}" if zone == "gy" else ""
            for place, suffix, leaves in wheres:
                leaving = Transition(
                    f"{taken}{suffix}", "die" if zone == "gy" and info is not None else "sweep", q, card,
                    f"{name} leaves with the others", urgent=True, priority=1,
                    inputs=[(taken, const(1)), (place, const(1)), *counts, *leaves],
                    guards=[Guard(shield, "<=", const(0))] if shield in self.net.places else [],
                    outputs=[(self.net.place(p, "card" if p.count(":") > 1 else "zone", q), w) for p, w in outputs],
                    provenance={"card": card, "takenTo": zone})
                self.net.add(leaving)
                if shield in self.net.places:
                    kept = self._regenerate(leaving, q, name, place)
                    self.net.add(replace(kept, inputs=[(taken, const(1)), *kept.inputs]))

    def dying_together(self) -> None:
        """Permanents that leave in one event, or in one check of the state-based actions, see each
        other leave (CR 603.10a), but the net takes them one at a time. So each copy of a card that
        watches others leave counts as dying (`dying:`, read by `zone_change_signals`) from then
        until the check is over, before any trigger resolves. Run once every such move is built."""
        watching = {(w["side"], kind) for w in self.watchers if not w["self"]
                    for kind in self._copies_of(w["side"], w["card"])}
        for t in list(self.net.transitions.values()):
            if not t.urgent or t.kind != "die" and not t.provenance.get("takenTo"):
                continue
            for side, kind, _ in self._leaving(t):
                dying = f"dying:{side}:{kind}"
                if (side, kind) in watching and not any(p == dying for p, _ in t.outputs):
                    self.net.place(dying, "counter", side, f"{kind} dying in this check")
                    t.outputs.append((dying, const(1)))
        for dying in sorted(p for p in self.net.places if p.startswith("dying:")):
            self.net.add(Transition(
                f"{dying}:over", "clear", dying.split(":")[1], None, "the check is over", urgent=True, priority=-1,
                guards=[Guard(dying, ">=", const(1))], inputs=[(dying, tokens(dying))]))

    def _same_object_moved(self, a: tuple[str, str], b: tuple[str, str]) -> bool:
        """Whether a creature leaving kind `a` for kind `b` is the same object changing kind: a
        keyword or an Aura, an Equipment or a static moving it along its lineage (either way), or
        a change of control moving it to or from a stolen kind. A new object (a card entering as
        another kind) is none of these."""
        first, second = self.net.kinds.get(a), self.net.kinds.get(b)
        if a == b or first is None or second is None or first.get("card") is None or \
                first.get("card") != second.get("card") or a[1] in UNKNOWN_KINDS or b[1] in UNKNOWN_KINDS:
            return False
        if a[0] == b[0]:
            return a[1] in lineage(b[1], second) or b[1] in lineage(a[1], first)
        return a[1].startswith("stolen:") != b[1].startswith("stolen:")

    def turn_bonuses_leave(self) -> None:
        """A bonus or malus until end of turn is on the creatures there as it was given (CR 611.2c):
        a creature that enters later, or comes back (a new object, CR 400.7), does not have it. A
        kind's (`boostEot`, `toughEot`) is spent once no creature of the kind is left, nor of a kind
        that reads it (derived from it, `lineage`, or that becomes it again in cleanup, `base`).
        One entering while another of its kind is there still shares it. Run once every move that
        gives such a bonus is made: only the kinds one is given to have the move, and not those a
        trigger reads (its last known power, CR 608.2h, once the creature has left)."""
        given = {p for t in self.net.transitions.values() for p, _ in t.outputs
                 if p.startswith(("boostEot:", "toughEot:"))}
        read = {p for t in self.net.transitions.values() if t.kind == "trigger"
                for _, w in (*t.inputs, *t.outputs) for p in w.places()}
        for (q, kind), info in sorted(self.net.kinds.items()):
            places = [p for p in (f"boostEot:{q}:{kind}", f"toughEot:{q}:{kind}") if p in given]
            if not places or kind in UNKNOWN_KINDS or read & set(places):
                continue
            readers = [k for (s, k), other in sorted(self.net.kinds.items())
                       if s == q and (k == kind or kind in lineage(k, other) or other.get("base") == kind)]
            there = [p for k in readers for p in in_play_places(self.net, q, k)]
            gone = Guard(there[0], "<=", Lin(0.0, tuple((-1.0, p, False) for p in there[1:]), floor=-BIG_GUARD))
            for name, op, least in (("up", ">=", 1e-9), ("down", "<=", -1e-9)):
                if name == "down" and (q, kind) not in self.shrunk:
                    continue
                marked = places[0] if name == "up" else places[-1]
                self.net.add(Transition(
                    f"eot:{q}:{kind}:{name}:leaves", "clear", q, info.get("card"),
                    f"what {kind} got until end of turn leaves with it", urgent=True,
                    guards=[Guard(marked, op, carried_const(least)), gone], resets=list(places)))

    def marks_follow(self) -> None:
        """A creature that changes kind stays the same object (CR 613: a grant, an Aura, an
        Equipment or a change of control does not make a new one): what is marked on it per kind
        goes with it. Its damage (`dmg`, and `wilt`, the part dealt as -1/-1 counters this combat)
        and its counters (`ctr`, `mctr`) leave its old kind for its new one. A move of one
        creature (arcs) takes the damage one creature of the old kind can hold alive, at most its
        toughness less 1 (CR 704.5g): all of it with one creature of the kind, never more than
        the moved one can carry with more; its share of the damage on each creature of the kind
        (`dmgEach`) goes with it as its own `dmg`, within the same bound, and stays on the old
        kind for the others. A move of every creature of a kind (transfers) takes all of it,
        `dmgEach` too. Its tapped or attacking state is its zone, which every kind move keeps; its
        lasting bonuses are read from the kinds it came from (`lineage`). Run once every move is
        made."""
        zones = (*BATTLEFIELD_ZONES, "struck", "done")

        def kind_of(place: str) -> tuple[str, str] | None:
            parts = place.split(":", 2)
            return (parts[1], parts[2]) if len(parts) == 3 and parts[0] in zones else None

        for t in list(self.net.transitions.values()):
            if t.kind == "die":
                continue
            touched = {p for p, _ in (*t.inputs, *t.outputs)} | set(t.resets) | \
                {p for pair in t.transfers for p in pair}
            taken = list(dict.fromkeys(k for p, _ in t.inputs if (k := kind_of(p)) is not None))
            put = list(dict.fromkeys(k for p, _ in t.outputs if (k := kind_of(p)) is not None))
            paired: set[tuple[str, str]] = set()
            for a in taken:
                b = next((k for k in put if k not in taken and k not in paired and self._same_object_moved(a, k)), None)
                if b is None:
                    continue
                paired.add(b)
                (q, kind), (to_q, to_kind) = a, b
                marked, carried_to = f"dmg:{q}:{kind}", f"dmg:{to_q}:{to_kind}"
                if marked in touched or carried_to in touched:
                    continue
                toughness = toughness_of(q, kind, self.net.kinds[a])
                alive = Lin(toughness.const - 1.0, toughness.terms, floor=0.0)
                for place, to_place in ((marked, carried_to), (f"wilt:{q}:{kind}", f"wilt:{to_q}:{to_kind}")):
                    if place not in self.net.places:
                        continue
                    weight = Least(tokens(place), alive)
                    self.net.place(to_place, self.net.places[place].kind, to_q)
                    t.inputs.append((place, weight))
                    t.outputs.append((to_place, weight))
                each = f"dmgEach:{q}:{kind}"
                if each in self.net.places and each not in touched:
                    # its share of the damage on each creature of the kind goes with it as damage
                    # on it alone; the others of the kind keep theirs (`dmgEach` stays). Bounded
                    # with what `dmg` carries: at most its toughness less 1 in all
                    share = Least(tokens(each), Lin(alive.const, (*alive.terms, (-1.0, marked, False)), floor=0.0))
                    self.net.place(carried_to, self.net.places[marked].kind if marked in self.net.places else "rule",
                                   to_q)
                    t.outputs.append((carried_to, share))
                for counter in ("ctr", "mctr"):
                    place, to_place = f"{counter}:{q}:{kind}", f"{counter}:{to_q}:{to_kind}"
                    # (a gain of control that adds counters of its own: both are on it)
                    if place in self.net.places and place not in touched and \
                            (to_place not in touched or t.provenance.get("gainedCounters")):
                        self.net.place(to_place, "rule", to_q)
                        t.inputs.append((place, tokens(place)))
                        t.outputs.append((to_place, tokens(place)))
            moved: dict[tuple[str, str], tuple[str, str]] = {}
            for source, target in t.transfers:
                left, entered = kind_of(source), kind_of(target)
                if left is not None and entered is not None and self._same_object_moved(left, entered):
                    moved.setdefault(left, entered)
            sources = {p for p, _ in t.transfers}
            for (q, kind), (to_q, to_kind) in moved.items():
                for mark in ("dmg", "dmgEach", "wilt", "ctr", "mctr"):
                    place, to_place = f"{mark}:{q}:{kind}", f"{mark}:{to_q}:{to_kind}"
                    if place in self.net.places and place not in sources and place not in t.resets:
                        self.net.place(to_place, self.net.places[place].kind, to_q)
                        t.transfers.append((place, to_place))

    def sweeps(self) -> None:
        """Damage to each creature a filter accepts (CR 120.3): the pending amount of a move
        (`swept:side:card:n`) goes to each creature kind of that side that the filter accepts
        (its keywords, as granted, read for `hasKeyword`), as `swept:side:kind`. Then, at once:
        - the amount reaches the toughness each creature of the kind has left
          (`toughness_left`): each creature of the kind dies, one firing per creature, from the
          place it is in;
        - else, the creature that carries the kind's damage (`dmg`, on one creature) dies if the
          amount makes that lethal, and the amount is marked on each creature of the kind
          (`dmgEach`): two creatures of a kind each take it;
        - no creature of the kind is left: the amount is spent.
        The fates are added once combat exists (`sweep_fates`)."""
        from .graph import other

        spread: set[tuple[str, str]] = set()
        for t in list(self.net.transitions.values()):
            pending = [(p, w) for p, w in t.outputs if p in self.sweep_filters]
            if not pending:
                continue
            kept = [arc for arc in t.outputs if arc[0] not in self.sweep_filters]
            for place, weight in pending:
                q, where = place.split(":")[1], self.sweep_filters[place]
                for (side, kind), info in sorted(self.net.kinds.items()):
                    card = str(info.get("card") or kind)
                    definition = self.definitions[q].get(card) or self.definitions[other(q)].get(card)
                    if side != q or kind in UNKNOWN_KINDS or definition is None or \
                            not _kind_matches(definition, info["keywords"], where, self._matches):
                        continue
                    kept.append((self.net.place(f"swept:{q}:{kind}", "rule", q), weight))
                    spread.add((q, kind))
            t.outputs = kept
        self.swept_kinds = sorted(spread)

    def sweep_fates(self) -> None:
        """The fates of the damage a sweep marks on each kind (`sweeps`), as `swept:side:kind`
        holds it. A creature of the kind takes it wherever it is on the battlefield (`_wheres`).
        Run once combat exists."""
        for q, kind in self.swept_kinds:
            info = self.net.kinds[(q, kind)]
            swept, marked = f"swept:{q}:{kind}", f"dmg:{q}:{kind}"
            each = self.net.place(f"dmgEach:{q}:{kind}", "rule", q)
            toughness = toughness_left(q, kind, info)
            under = Lin(toughness.const - 1, toughness.terms, floor=-1e9)  # the amount, not lethal alone
            rest = Lin(toughness.const, (*toughness.terms, (-1.0, swept, False)), floor=-1e9)
            wheres = self._wheres(q, kind)
            unhurt = "indestructible" in info["keywords"]  # the damage is marked, however much
            for place, suffix, leaves in [] if unhurt else wheres:
                # the amount stays for the others once the creature with the kind's damage died
                for fate, guards in (
                        ("dies", [Guard(swept, ">=", toughness), Guard(swept, ">=", const(1e-9))]),
                        ("finished", [Guard(swept, "<=", under), Guard(swept, ">=", const(1e-9)),
                                      Guard(marked, ">=", rest)])):
                    self.net.add(Transition(
                        f"swept:{q}:{kind}:{fate}{suffix}", "die", q, info.get("card"),
                        f"{kind} dies of the damage to each creature", urgent=True, guards=guards,
                        inputs=[(place, const(1)), *_dies(q), (marked, tokens(marked)), *leaves],
                        outputs=_to_graveyard(q, info)))
            gone = Lin(0.0, tuple((-1.0, place, False) for place, suffix, _ in wheres if suffix), floor=-1e9)
            self.net.add(Transition(
                f"swept:{q}:{kind}:marked", "sweep", q, info.get("card"), f"{kind} survives the damage", urgent=True,
                guards=[Guard(swept, ">=", const(1e-9)),
                        *([] if unhurt else [Guard(swept, "<=", under),
                                             Guard(marked, "<=", Lin(rest.const - 1, rest.terms, floor=-1e9))]),
                        Guard(f"bf:{q}:{kind}", ">=", Lin(1.0, gone.terms, floor=-1e9))],
                inputs=[(swept, tokens(swept))], outputs=[(each, tokens(swept))]))
            self.net.add(Transition(
                f"swept:{q}:{kind}:spent", "sweep", q, info.get("card"), f"no {kind} left to take the damage",
                urgent=True, guards=[Guard(swept, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", gone)],
                inputs=[(swept, tokens(swept))]))

    def blocked_grants(self) -> None:
        """A keyword until end of turn on my attacker once it is blocked (it stays blocked, CR
        509.1h): each grant made on an attacker (`expand_grant`'s `@atk` move) gets a variant per
        block pair of the kind (`pair:`), which moves the pair to the derived kind's pair with
        the same blockers, and the attacker's combat bookkeeping with it: the strikes still owed
        (`owedA`, `owedB`), the count of blocked attackers of the kind (`blockedKind`), and any
        other combat place keyed by the attacker kind (its helpers, assignments, pool). Bounded
        approximation: that bookkeeping is shared by the kind's blocked attackers, so with two of
        one kind blocked it moves with the first; a pair the derived kind has no place for (the
        keyword would have kept that block from being made: flying, protection from a blocker's
        colour) gets no variant. Run right after the combat net."""
        scratch = {*COMBAT_SCRATCH, "pair", "firstB", "helpTough"}
        per_pair = {"pair", "owedA", "owedB"}
        places = sorted(self.net.places)
        for t in list(self.net.transitions.values()):
            kind = t.provenance.get("kind")
            if not t.provenance.get("grant") or not isinstance(kind, str) or not t.id.endswith("@atk"):
                continue
            attacking = next((p for p, _ in t.inputs if p.startswith("atk:") and p.split(":", 2)[2] == kind), None)
            ending = next((p for p, _ in t.outputs if p.startswith("atk:") and p != attacking), None)
            if attacking is None or ending is None:
                continue
            q, derived = ending.split(":", 2)[1:]
            base = f"{q}:{kind}"
            for pair in [p for p in places if p.startswith(f"pair:{base}:")]:
                rest = pair[len(f"pair:{base}:"):]
                moved = f"pair:{q}:{derived}:{rest}"
                if moved not in self.net.places:
                    continue
                transfers: list[tuple[str, str]] = []
                for place in places:
                    prefix, _, tail = place.partition(":")
                    if prefix not in scratch or prefix in {"pair", "blockedKind"} or \
                            not (tail == base or tail.startswith(f"{base}:")):
                        continue
                    after = tail[len(base) + 1:]
                    if prefix in per_pair and not (after == rest or after.startswith(f"{rest}:")):
                        continue  # another pair's strikes
                    target = f"{prefix}:{q}:{derived}{tail[len(base):]}"
                    if target in self.net.places:
                        transfers.append((place, target))
                self.net.add(Transition(
                    f"{t.id[:-len('@atk')]}@blocked@{rest.replace(':', '@')}", t.kind, t.side, t.card,
                    f"{t.label} (blocked)",
                    inputs=[*(arc for arc in t.inputs if arc[0] != attacking), (pair, const(1)),
                            (f"blockedKind:{base}", const(1))],
                    reads=list(t.reads), guards=list(t.guards),
                    outputs=[*(arc for arc in t.outputs if arc[0] != ending), (moved, const(1)),
                             (f"blockedKind:{q}:{derived}", const(1))],
                    resets=list(t.resets), transfers=[*t.transfers, *transfers], generic=t.generic,
                    max_fires=t.max_fires, provenance={**t.provenance, "blocked": rest}))

    def regenerations(self) -> None:
        """Destruction of a creature whose kind has a regeneration shield (CR 701.15b): the
        shield is used up and the creature stays, tapped, its damage removed and out of combat
        (its block pairs and the strikes owed to or by it are dropped); from any battlefield
        zone, my own attacking or blocking creature included. A plain destruction of that kind
        waits for no shield. Read on targeted destroy moves; run once combat exists."""
        shielded = {tuple(place.split(":", 2)[1:]) for place in self.net.places if place.startswith("shield:")}
        if not shielded:
            return
        scratch = (*COMBAT_SCRATCH, "pair")

        def involved(place: str, q: str, kind: str) -> bool:
            parts = place.split(":")
            return parts[0] in scratch and any(parts[i:i + 2] == [q, kind] for i in range(1, len(parts) - 1))

        # a blocked attacker sits in its pair place: a shield may go on it there too
        for t in list(self.net.transitions.values()):
            shielded_kind = t.provenance.get("shield")
            attacking = [p for p, _ in t.reads if p.startswith("atk:") and p.split(":", 2)[2] == shielded_kind]
            if shielded_kind is None or not attacking or not t.id.endswith("@atk"):
                continue
            owner = attacking[0].split(":")[1]
            for place in [p for p in self.net.places if p.startswith(f"pair:{owner}:{shielded_kind}:")]:
                self.net.add(replace(
                    t, id=f"{t.id[:-len('@atk')]}@{place.split(':', 3)[3].replace(':', '@')}",
                    inputs=list(t.inputs), outputs=list(t.outputs), guards=list(t.guards),
                    reads=[(place if p == attacking[0] else p, w) for p, w in t.reads]))
        done: set[tuple[str, str, str]] = set()
        for t in list(self.net.transitions.values()):
            kind = t.provenance.get("target")
            base = self.target_bases.get(t.id)
            if t.provenance.get("effect") != "destroyPermanent" or kind is None or base is None:
                continue
            q = next((p.split(":")[1] for p, _ in t.inputs
                      if p.split(":")[0] in BATTLEFIELD_ZONES and p.split(":", 2)[2:] == [kind]), None)
            if q is None or (q, kind) not in shielded:
                continue
            shield = f"shield:{q}:{kind}"
            if self._no_regeneration(base):
                continue  # "it can't be regenerated" (CR 701.15c)
            t.guards.append(Guard(shield, "<=", const(0)))
            if (base.id, q, kind) in done:
                continue
            done.add((base.id, q, kind))
            out = [place for place in self.net.places if involved(place, q, kind)]
            # where the creature is: a battlefield zone, or a blocked attacker's pair place
            pairs = [place for place in out if place.startswith(f"pair:{q}:{kind}:")]
            wheres = [(zone, f"{zone}:{q}:{kind}") for zone in BATTLEFIELD_ZONES] + \
                [(place.split(":", 3)[3].replace(":", "@"), place) for place in pairs]
            for zone, place in wheres:
                # the attacker leaves combat: its blocker no longer blocks and returns to the
                # battlefield, untapped (the Engine's reading)
                blocker = place.split(":")[3:5] if place.startswith("pair:") else []
                back = [(f"blocking:{blocker[0]}:{blocker[1]}", f"bf:{blocker[0]}:{blocker[1]}")] if blocker else []
                regenerated = Transition(
                    f"{base.id}@{kind}:regenerated{'' if zone == 'bf' else '@' + zone}", base.kind, base.side,
                    base.card, f"{base.label} -> {kind} (regenerates)",
                    inputs=[*base.inputs, (shield, const(1)), (place, const(1))],
                    reads=list(base.reads), guards=list(base.guards),
                    outputs=[*base.outputs, (f"tapped:{q}:{kind}", const(1))],
                    resets=[*base.resets, f"dmg:{q}:{kind}", *(out if zone not in IDLE_ZONES else [])],
                    transfers=[*base.transfers, *back],
                    generic=base.generic, max_fires=base.max_fires,
                    provenance={**t.provenance, "regenerated": True})
                self.net.add(regenerated)
                self.target_bases[regenerated.id] = base

    def _no_regeneration(self, t: Transition) -> bool:
        """Whether what the move `t` destroys can't be regenerated."""
        from .cast_profile import _walk

        rules = (self.definitions.get(str(t.side), {}).get(str(t.card)) or {}).get("rules")
        return any(e.get("cannotRegenerate") is True for e in _walk(rules))

    def _regenerate(self, t: Transition, q: str, kind: str, where: str, suffix: str = "#regenerated") -> Transition:
        """`t` where a regeneration shield replaces the creature's destruction (CR 701.15b): the
        shield is used, the creature (taken from `where`) stays, tapped, its damage removed and
        out of combat, instead of dying."""
        scratch = (*COMBAT_SCRATCH, "pair")
        out = [place for place in self.net.places if place.split(":")[0] in scratch and any(
            place.split(":")[i:i + 2] == [q, kind] for i in range(1, len(place.split(":")) - 1))]
        kept = [(p, w) for p, w in t.inputs if p in {where, f"doom:{q}:{kind}"} or p.startswith("blockedKind:")]
        return replace(t, id=f"{t.id}{suffix}", label=f"{t.label} (regenerates)",
                       inputs=[*kept, (f"shield:{q}:{kind}", const(1))],
                       outputs=[(f"tapped:{q}:{kind}", const(1))],
                       guards=[g for g in t.guards if not g.place.startswith("shield:")],
                       resets=[*t.resets, f"dmg:{q}:{kind}", *(out if where.split(":")[0] not in IDLE_ZONES else [])],
                       provenance={**t.provenance, "regenerated": kind})

    def damage_regenerations(self) -> None:
        """A creature that dies of lethal damage (CR 704.5g) is destroyed: a regeneration shield
        on its kind replaces that (`_regenerate`), the damage removed."""
        for t in list(self.net.transitions.values()):
            if t.kind != "die" or not t.urgent:
                continue
            marked = next((p for p, _ in t.inputs if p.startswith("dmg:")), None)
            if marked is None:
                continue
            _, q, kind = marked.split(":", 2)
            shield = f"shield:{q}:{kind}"
            where = next((p for p, _ in t.inputs if p.split(":")[0] in (*BATTLEFIELD_ZONES, "pair")
                          and p.split(":")[1:3] == [q, kind]), None)
            if shield not in self.net.places or where is None:
                continue
            t.guards.append(Guard(shield, "<=", const(0)))
            self.net.add(self._regenerate(t, q, kind, where))

    def dooms(self) -> None:
        """A pending destruction (`doom:side:kind`, a `DESTROYS_DAMAGED` strike): once the combat
        damage and its deaths are done, the creature hit is destroyed (a shield regenerates it,
        `_regenerate`); one already gone owes nothing."""
        for place in sorted(p for p in self.net.places if p.startswith("doom:")):
            _, q, kind = place.split(":", 2)
            info = self.net.kinds.get((q, kind))
            if info is None:
                continue
            shield = f"shield:{q}:{kind}"
            wheres = [f"{zone}:{q}:{kind}" for zone in BATTLEFIELD_ZONES] + \
                [p for p in self.net.places if p.startswith(f"pair:{q}:{kind}:")]
            for where in wheres:
                blocked = [(f"blockedKind:{q}:{kind}", Least(const(1), tokens(f"blockedKind:{q}:{kind}")))] \
                    if where.startswith("pair:") else []
                at = f"pair:{where.split(':', 3)[3]}" if where.startswith("pair:") else where.split(":")[0]
                destroyed = Transition(
                    f"{place}@{at}",
                    "die", q, info["card"], f"{kind} is destroyed (the damage it was dealt)", urgent=True, priority=AFTER_CHECKS,
                    inputs=[(place, const(1)), (where, const(1)), *blocked, *_dies(q)],
                    guards=[Guard(shield, "<=", const(0))] if shield in self.net.places else [],
                    outputs=list(_to_graveyard(q, info)), provenance={"card": kind, "doom": True})
                self.net.add(destroyed)
                if shield in self.net.places:
                    self.net.add(self._regenerate(destroyed, q, kind, where))
            others = tuple((-1.0, p, False) for p in wheres[1:])
            self.net.add(Transition(
                f"{place}:gone", "clear", q, info["card"], f"no {kind} left to destroy", urgent=True, priority=AFTER_CHECKS,
                guards=[Guard(place, ">=", const(1)), Guard(wheres[0], "<=", Lin(0.0, others, floor=-BIG_GUARD))],
                inputs=[(place, tokens(place))]))

    def walkers_die(self) -> None:
        """A planeswalker with no loyalty goes to its owner's graveyard (CR 704.5i), as a
        state-based check, once its loyalty is known (read from its counters, or printed and put
        on it as it enters: the Engine's card has no printed loyalty)."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                loyalty = f"loyalty:{side}:{name}"
                if not _is_type(definition, "Planeswalker") or loyalty not in self.net.places:
                    continue
                known = self.net.place(f"loyaltyKnown:{side}:{name}", "rule", side)
                self.net.add(Transition(
                    f"walkerDies:{side}:{name}", "die", side, name, f"{name} has no loyalty left", urgent=True,
                    guards=[Guard(known, ">=", const(1)), Guard(loyalty, "<=", const(0))],
                    inputs=[(f"bf:{side}:{name}", const(1)), (f"perms:{side}", const(1)), (known, const(1))],
                    outputs=[(self.net.place(f"gy:{side}:{name}", "card", side), const(1)), (f"gy:{side}", const(1))]))

    def attacks_declared_first(self) -> None:
        """Attackers are declared as the declare-attackers step begins, before any player gets
        priority (CR 508.1, 508.2): a move made at instant speed in that step comes after the
        declaration, so it ends the attacks its player has left (`attacks:<side>`, filled as the
        step begins and emptied as it ends: 0 in every other step, where the reset does nothing).
        A move meant before the attacks is made in the beginning of combat. Mana abilities need
        no priority and keep them."""
        for t in self.net.transitions.values():
            if t.kind not in {"cast", "activate"} or t.side not in self.net.players or \
                    any(p == sorcery_window(t.side) for p, _ in (*t.inputs, *t.reads)):
                continue
            place = f"attacks:{t.side}"
            if place not in t.resets:
                t.resets.append(place)

    def removed_blockers(self) -> None:
        """An instant-speed removal (destroy, exile, return to hand) of a creature that blocks one
        of its caster's attackers, once blocks are declared: it leaves combat (CR 506.4), its
        strikes with it, and the attacker stays blocked (CR 509.1h). Per attacker kind it may be
        blocking (`_ways_out`), and only before the attacker's damage is divided (`split`): the
        division is then made among the blockers left. Not covered: a blocker of a pair that takes
        two (menace), the only blocker of a trampler, and my own blocker on the opponent's attack.
        Run once combat exists."""
        for t in list(self.net.transitions.values()):
            base = self.target_bases.get(t.id)
            p, b = t.side, t.provenance.get("target")
            if base is None or p is None or b is None or t.provenance.get("targets") or \
                    t.provenance.get("effect") not in {"destroyPermanent", "exilePermanent", "returnToOwnersHand"} or \
                    not any(place == f"window:instant:{p}" for place, _ in (*t.reads, *t.inputs)):
                continue
            at = next((i for i, (place, _) in enumerate(t.inputs) if place.startswith("bf:")
                       and place.split(":", 2)[2] == b and place.split(":")[1] != p), None)
            if at is None:
                continue
            q = t.inputs[at][0].split(":")[1]
            if (q, str(b)) not in self.net.kinds or f"blocking:{q}:{b}" not in self.net.places:
                continue
            for a in sorted(kind for side, kind in self.net.kinds if side == p):
                for tag, taken, read, given, guards in self._ways_out(p, a, q, str(b)):
                    inputs = list(t.inputs)
                    inputs[at] = (f"blocking:{q}:{b}", const(1))
                    variant = self.net.add(replace(
                        t, id=f"{t.id}@blocking:{a}:{tag}", label=f"{t.label} (blocking {a})",
                        inputs=[*inputs, *taken],
                        reads=[*t.reads, (phase_place(p, "declareBlockers"), const(1)), *read],
                        outputs=[*t.outputs, *given], guards=[*t.guards, *guards], resets=list(t.resets),
                        transfers=list(t.transfers), provenance=dict(t.provenance)))
                    self.target_bases[variant.id] = base

    def _ways_out(self, p: str, a: str, q: str, b: str) -> list[tuple[
            str, list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]], list[Guard]]]:
        """How a creature `b` may leave the block of the attacker kind `a`: (tag, inputs, reads,
        outputs, guards) beyond the creature itself. As a creature that joined (`help`); as the
        only blocker (`only`), its attacker then dealing no damage (CR 510.1c); or as the first of
        several (`first>c`), another blocker `c` taking its place, so the attacker still strikes
        the blockers left. The latter needs one blocked attacker of the kind: with two, `c` may be
        blocking the other one."""
        places, attacker = self.net.places, self.net.kinds[(p, a)]
        trample = "trample" in attacker["keywords"]
        pair = f"{p}:{a}:{q}:{b}"
        undivided = [Guard(f"split:{p}:{a}", "<=", const(0))] if f"split:{p}:{a}" in places else []

        def strikes(kind: str) -> Expr:
            return const(len(_strike_steps(self.net.kinds[(q, kind)]["keywords"])))

        def left(kind: str) -> list[tuple[str, Expr]]:
            """What a creature that joined the block wrote there (`_add_helper`), but its lethal
            share (`helpTough`): its toughness may have changed since, and kept, it only leaves a
            trampler's excess smaller."""
            return [(f"help:{p}:{a}:{q}:{kind}", const(1)), (f"owedH:{p}:{a}:{q}:{kind}", strikes(kind)),
                    (f"helped:{p}:{a}", const(1))]

        joined = [kind for side, kind in sorted(self.net.kinds)
                  if side == q and f"help:{p}:{a}:{q}:{kind}" in places]
        ways: list[tuple[str, list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]],
                         list[Guard]]] = []
        if b in joined:
            ways.append(("help", left(b), [], [], undivided))
        if f"pair:{pair}" not in places:
            return ways
        owed = const(len(_strike_steps(attacker["keywords"])))
        mine: list[tuple[str, Expr]] = [(f"firstB:{pair}", const(1)), (f"owedA:{pair}", owed),
                                        (f"owedB:{pair}:{b}", strikes(b))]
        if not trample:
            alone = [Guard(f"help:{p}:{a}:{q}:{kind}", "<=", const(0)) for kind in joined]
            ways.append(("only", mine, [(f"pair:{pair}", const(1))], [], [*undivided, *alone]))
        for c in joined:
            other = f"{p}:{a}:{q}:{c}"
            if c == b or f"pair:{other}" not in places:
                continue
            ways.append((f"first>{c}", [*mine, (f"pair:{pair}", const(1)), *left(c)], [],
                         [(f"pair:{other}", const(1)), (f"firstB:{other}", const(1)), (f"owedA:{other}", owed),
                          (f"owedB:{other}:{c}", strikes(c))],
                         [*undivided, Guard(f"blockedKind:{p}:{a}", "<=", const(1))]))
        return ways

    def blocked_targets(self) -> None:
        """A move aimed at an attacking creature (its `:attacking` target variant, taken or read
        from `atk:`: "target attacking creature", or removal aimed at an attacker) may aim at it
        once blocked (its pair place), between its strikes (`struck`) or once it has struck
        (`done`): it is still an attacking creature on the battlefield (CR 506.4) until combat
        ends. Taken from its pair, it leaves its blockers blocking nothing (as `dooms` does). Run
        once combat exists. Damage marked on an attacker is not read there (more moves)."""
        for t in list(self.net.transitions.values()):
            base = self.target_bases.get(t.id)
            target = t.provenance.get("target")
            if base is None or target is None or ":attacking" not in t.id:
                continue
            at = next(((i, p) for i, (p, _) in enumerate([*t.inputs, *t.reads])
                       if p.startswith("atk:") and p.split(":", 2)[2] == str(target)
                       and p.split(":")[1] in self.net.players), None)
            if at is None:
                continue
            index, place = at
            q = place.split(":")[1]
            wheres = [f"{zone}:{q}:{target}" for zone in ("struck", "done")] + \
                [pair for pair, held in sorted(self.net.pairs.items()) if held == (q, str(target))]
            for where in wheres:
                if where not in self.net.places:
                    continue
                blocked = [(f"blockedKind:{q}:{target}", Least(const(1), tokens(f"blockedKind:{q}:{target}")))] \
                    if where in self.net.pairs else []
                inputs, reads = list(t.inputs), list(t.reads)
                if index < len(inputs):
                    inputs[index] = (where, inputs[index][1])
                else:
                    reads[index - len(inputs)] = (where, reads[index - len(inputs)][1])
                tag = where.split(":", 3)[3].replace(":", "@") if where in self.net.pairs else where.split(":")[0]
                variant = self.net.add(replace(
                    t, id=f"{t.id}@{tag}", label=f"{t.label} ({tag})", inputs=[*inputs, *blocked], reads=reads,
                    outputs=list(t.outputs), guards=list(t.guards), resets=list(t.resets),
                    transfers=list(t.transfers), provenance=dict(t.provenance)))
                self.target_bases[variant.id] = base
