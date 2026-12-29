"""Net builder, layer 2: static abilities and the guards they put on moves.

Owns the four families of statics (permission, prohibition, cost, timing), anthems and count
bonuses, conditional statics and their gates, activation conditions, and the attack, block and
targeting restrictions.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from itertools import product
from typing import Any

from .cast_profile import card_colors
from .petri_build_core import STATIC_FLAGS, TOKEN_TIMES
from .petri_build_names import NamesBuilder
from .petri_ir import (
    FLAG_KEYWORDS,
    OWN_COUNTERS_ELSEWHERE,
    PROTECTED,
    _blocks_only_flyers,
    _creature_count_guards,
    _events_this_turn,
    _gives_free_casts,
    _is_type,
    _keyword_abilities,
    _land_color,
    _number,
    _threshold_guards,
)
from .petri_kinds import (
    BLOCKS_ONLY_FLYERS,
    COLOR_WORDS,
    COMBAT_KEYWORDS,
    GRANTED,
    UNKNOWN_KINDS,
    UNTARGETABLE,
    derive_kind,
    lineage,
    power_of,
    protected_colors,
)
from .petri_net import BIG_GUARD, Expr, Guard, Least, Lin, Transition, carried_const, const, tokens
from .petri_zones import (
    BATTLEFIELD_ZONES,
    ENGINE_STEPS,
    IDLE_ZONES,
    SORCERY_STEPS,
    STEPS,
    UNOFFERED_STEPS,
    phase_place,
    sorcery_window,
)

PERMISSIONS = {"additionalLandPlay", "noMaximumHandSize", "playLandsFromGraveyard", "castingPermission",
               "modifyMaximumHandSize", "playCardsFromTopLibrary"}
PROHIBITIONS = {
    "prohibitCast": "cast", "castLimitPerTurn": "cast", "prohibitCastFromZones": "cast",
    "prohibitEnterBattlefieldFromZones": "enter", "prohibitUncastBattlefieldEntry": "enter",
    "prohibitActivation": "activate", "prohibitPlayerAction": "action", "prohibitDraw": "draw",
    "drawLimitPerTurn": "draw", "cantAttackSourceController": "attack", "doesNotUntap": "untap",
    "suppressTriggerCreation": "trigger", "replaceDraw": "draw",
}
LEAVING = ("extraLand:", "landDrops:", "noMaxHand:", "perm:", "keep:", "gyExile:", "entersTapped:", "untargetable:",
           "prohibit:attack:", "prohibit:abilities:")
"""What a permanent gives or forbids with a place of its own, taken back as it leaves (`anthems_leave`)."""
COSTS = {"reduceCastingCost": "reducer", "reduceOwnGenericCastingCost": "reducer",
         "increaseOwnCastingCost": "tax", "minimumCastingMana": "tax", "additionalCastingCost": "tax",
         "attackTax": "tax", "modifyActivationCost": "tax"}
BANS = {"prohibitCast", "castLimitPerTurn", "prohibitCastFromZones", "prohibitActivation", "prohibitEnterBattlefieldFromZones",
        "prohibitUncastBattlefieldEntry", "castOnlyAtSorceryTiming", "minimumCastingMana"}
"""The statics put on the moves they close (`LocksBuilder.locks`)."""
IN_PLAY, READY = "inPlay", "ready"
"""`inPlay:side:card`: the copies of a card on the battlefield; `ready:`: the untapped ones (`sources_in_play`)."""
COST_TERMS = ("condition", "targetWhere", "targetCandidates", "spellTarget", "firstEachTurn", "castOrdinal", "sourceZone",
              "sourceZoneOwner", "sourceZoneNot", "spellOwner", "coloredMana")
"""What limits a cost change to some casts, or to some of its mana, and no cast here reads."""
TIMING = {"grantFlashCasting", "castAsThoughFlash", "activateAsThoughInstant", "castOnlyAtSorceryTiming"}


def _object_sources(modifier: Mapping[str, Any]) -> str | None:
    """The kind of object whose activated abilities a `prohibitActivation` names
    (`abilities.sources`: "attachedPermanent" for an Aura's enchanted creature), or None when it
    names none (a player's activations)."""
    abilities = modifier.get("abilities")
    sources = abilities.get("sources") if isinstance(abilities, Mapping) else None
    return str(sources.get("kind")) if isinstance(sources, Mapping) and sources.get("kind") else None


TOKEN_COPIES = 2
"""How many token multipliers count together for a player (`_token_multiplier`): a third one's
tokens are left out (fewer tokens than there are, never more)."""


CONTINUOUS = {"modifyPowerToughness"}
"""Not one of the four families, but read as a product: an anthem adds power while it stays."""


CARD_TYPES = frozenset({"Artifact", "Battle", "Creature", "Enchantment", "Instant", "Kindred", "Land",
                        "Planeswalker", "Sorcery", "Tribal"})
"""The card types (CR 300.1, Tribal the old name of Kindred)."""


def _card_types(definition: Mapping[str, Any]) -> set[str]:
    """The card types its type line names (before the dash: supertypes and subtypes left out)."""
    line = re.split(r"\s[\u2014-]\s", str(definition.get("typeLine") or ""), maxsplit=1)[0]
    return {"Kindred" if word == "Tribal" else word for word in line.split() if word in CARD_TYPES}


def _own_grant(modifier: Any) -> bool:
    """A static's grant of a combat keyword to its own permanent ("this creature has flying")."""
    return isinstance(modifier, Mapping) and modifier.get("kind") == "grantKeyword" and \
        (modifier.get("objects") or {}).get("kind") == "self" and \
        GRANTED.get(str(modifier.get("keyword")), str(modifier.get("keyword"))) in COMBAT_KEYWORDS


def _every_creature(modifier: Mapping[str, Any]) -> bool:
    """A modifier of every creature in play, of both players and with no other test."""
    objects = modifier.get("objects") or {}
    return objects.get("kind") == "permanents" and not objects.get("controller") and not objects.get("excludeSource") and \
        objects.get("where") == {"kind": "cardTypeContains", "value": "Creature"}


def _smaller_cant_block(modifier: Mapping[str, Any]) -> bool:
    """A `blockRestriction` on its own creature whose blockers are the creatures with power less
    than its power ("creatures with power less than this creature's power can't block it")."""
    from .cast_profile import _walk

    if modifier.get("kind") != "blockRestriction" or (modifier.get("attackers") or {}).get("kind") != "self":
        return False
    return any(node.get("kind") == "compare" and node.get("operator") == "<"
               and (node.get("left") or {}).get("kind") == "powerOf"
               and ((node.get("left") or {}).get("object") or {}).get("kind") == "candidate"
               and (node.get("right") or {}).get("kind") == "powerOf"
               and ((node.get("right") or {}).get("object") or {}).get("kind") == "self"
               for node in _walk((modifier.get("blockers") or {}).get("where")))


def _counter_grant(modifier: Mapping[str, Any]) -> bool:
    """A grant to its controller's creatures with a +1/+1 counter on them."""
    from .cast_profile import _walk

    objects = modifier.get("objects") or {}
    return objects.get("kind") == "permanents" and (objects.get("controller") or {}).get("kind") == "controllerOf" and \
        any(node.get("kind") == "hasCounter" and node.get("counter") == "+1/+1" for node in _walk(objects.get("where")))


def _poison_condition(condition: Any) -> float | None:
    """`an opponent has at least n poison counters` (a player quantifier over the opponents of
    the source's controller): n; None for any other condition."""
    if not isinstance(condition, Mapping) or condition.get("kind") != "playerQuantifier" or \
            condition.get("quantifier") != "some" or (condition.get("players") or {}).get("kind") != "opponentsOf":
        return None
    inner = condition.get("condition") or {}
    left, right = inner.get("left") or {}, inner.get("right") or {}
    if inner.get("kind") != "compare" or left.get("kind") != "countPlayerCounters" or \
            left.get("counter") != "poison" or right.get("kind") != "integer":
        return None
    least = _number(right.get("value"))
    return {">=": least, ">": least + 1}.get(str(inner.get("operator")))


def _own_card_count_guards(condition: Any, side: str) -> tuple[list[Guard], list[Guard]] | None:
    """Guards for a condition comparing the cards in a zone of the source's controller with a
    number ("as long as you have one or fewer cards in hand", "seven or more cards in your
    graveyard"), holding and not holding, on that player's zone count; None for another."""
    if not isinstance(condition, Mapping) or condition.get("kind") != "compare":
        return None
    left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
    zone = left.get("zone") or {}
    player = zone.get("player") or {}
    short = {"hand": "hand", "graveyard": "gy", "library": "lib"}.get(str(zone.get("kind")))
    if left.get("kind") != "countCards" or left.get("where") or short is None or right.get("kind") != "integer" or \
            player.get("kind") not in {"controllerOf", "you"} or \
            (player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") != "self"):
        return None
    return _threshold_guards(f"{short}:{side}", op, _number(right.get("value")))


def _scaled_count(quantity: Any) -> tuple[float, Mapping[str, Any]] | None:
    """`count` or `k * count` of permanents: (k, the count)."""
    if not isinstance(quantity, Mapping):
        return None
    if quantity.get("kind") == "countPermanents" and "attachedTo" not in str(quantity.get("where")):
        return 1.0, quantity
    if quantity.get("kind") in {"countOpponentCounters", "countPlayerCounters"} and quantity.get("counter") == "poison":
        return 1.0, quantity
    if quantity.get("kind") == "multiply":
        left, right = quantity.get("left") or {}, quantity.get("right") or {}
        for factor, count in ((left, right), (right, left)):
            inner = _scaled_count(count)
            if isinstance(factor, Mapping) and factor.get("kind") == "integer" and inner is not None:
                return _number(factor.get("value")) * inner[0], inner[1]
    return None


def _signed_count(quantity: Any) -> tuple[float, Mapping[str, Any]] | None:
    """`_scaled_count` of a quantity that may be written as a loss (`-count`, `0 - count`)."""
    if isinstance(quantity, Mapping):
        inner = quantity.get("operand") if quantity.get("kind") == "negate" else \
            quantity.get("right") if quantity.get("kind") == "subtract" and _is_zero(quantity.get("left")) else None
        if inner is not None:
            found = _signed_count(inner)
            return None if found is None else (-found[0], found[1])
    return _scaled_count(quantity)


def _is_zero(quantity: Any) -> bool:
    return isinstance(quantity, Mapping) and quantity.get("kind") == "integer" and _number(quantity.get("value")) == 0


Linear = tuple[float, dict[str, float]]
"""(a constant, the coefficient of each amount): `StaticsBuilder._linear`."""


def _combined(a: Linear | None, b: Linear | None, sign: float = 1.0) -> Linear | None:
    """a + sign * b; None when either is not read."""
    if a is None or b is None:
        return None
    amounts = {k: a[1].get(k, 0.0) + sign * b[1].get(k, 0.0) for k in {**a[1], **b[1]}}
    return a[0] + sign * b[0], {k: c for k, c in amounts.items() if c}


def _conjuncts(condition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The operands of a condition read as a conjunction (nested `and` flattened): each becomes
    its own guard, and the guards together admit what all of them admit."""
    if condition.get("kind") != "and":
        return [condition]
    return [part for operand in condition.get("operands") or [] if isinstance(operand, Mapping)
            for part in _conjuncts(operand)]


def _of_player(condition: Any, players: Any) -> Any:
    """A condition asked of "an opponent" (`quantifiedPlayer`), said of that player."""
    if isinstance(condition, Mapping):
        return players if condition.get("kind") == "quantifiedPlayer" else {k: _of_player(v, players) for k, v in condition.items()}
    return [_of_player(v, players) for v in condition] if isinstance(condition, list) else condition


def _while_untapped(condition: Any) -> bool:
    """"As long as this artifact is untapped"."""
    inner = condition.get("operand") or {} if isinstance(condition, Mapping) and condition.get("kind") == "not" else {}
    return inner.get("kind") == "isTapped" and (inner.get("object") or {"kind": "self"}).get("kind") == "self"


def _mana_asked(modifier: Mapping[str, Any]) -> float | None:
    """The generic mana a static adds to a cost; None when it asks for something else, or for a number that depends."""
    raw = modifier.get("amount")
    if raw is not None:
        return _number(raw.get("value")) if isinstance(raw, Mapping) and raw.get("kind") == "integer" else None
    held = modifier.get("cost")
    found = re.fullmatch(r"\{(\d+)\}", str((held if isinstance(held, Mapping) else modifier).get("manaCost") or ""))
    return float(found[1]) if found else None


def _hand_at_most(condition: Any) -> float | None:
    """"As long as you have N or fewer cards in hand": N (no limit without a condition); None for another one."""
    if not condition:
        return BIG_GUARD
    left, right = condition.get("left") or {}, condition.get("right") or {}
    zone = left.get("zone") or {}
    if condition.get("kind") != "compare" or condition.get("operator") != "<=" or left.get("kind") != "countCards" or \
            left.get("where") or zone.get("kind") != "hand" or right.get("kind") != "integer" or \
            (zone.get("player") or {}).get("kind") != "controllerOf":
        return None
    return _number(right.get("value"))


COUNTED = frozenset({"integer", "sumPowers", "countDistinctCardTypes", "countCards", "countPermanents", "countEventsThisTurn", "spellsCastThisTurn", "devotion", "boundValue",
                     "countOpponentCounters", "countPlayerCounters", "lifeGainedThisTurn", "lifeLostThisTurn", "add", "subtract", "multiply"})
"""The quantities a condition may compare: what the net counts, and numbers."""


def _may_target(definition: Mapping[str, Any] | None) -> bool:
    """Whether a card may target: a spell or ability of its says so, or it is an Aura. Unknown reads as yes."""
    return definition is None or "hosenTarget" in (rules := repr(definition.get("rules"))) or \
        "'chooseTargets'" in rules or "Aura" in str(definition.get("typeLine") or "")


def _is_permanent(definition: Mapping[str, Any]) -> bool:
    return not any(_is_type(definition, a) for a in ("Instant", "Sorcery"))


class StaticsBuilder(NamesBuilder):
    """Static abilities: permissions, prohibitions, costs, timing, and their gates."""

    def _new_controller_statics(self, t: Transition, side: str, owner: str, kind: str,
                                info: Mapping[str, Any]) -> list[Transition]:
        """`t`, a move that gains `side` control of a creature of `owner`'s `kind`, with what the
        creature's own conditional statics give it read for its new controller (CR 611.3a, 613:
        "you" in a static is its source's controller, whoever that is now). The kind's lasting
        bonus carried over (`boost`, `tough`: the live value, read for its old controller) loses
        a static's bonus where its condition held for the old controller and gains it where it
        holds for the new one: one variant per outcome of each condition for each of them. A
        condition the net does not read leaves the carried bonus as it is."""
        definition = self.definitions.get(owner, {}).get(str(info.get("card") or kind)) or {}
        statics: list[tuple[tuple[list[Guard], list[Guard]], tuple[list[Guard], list[Guard]], float, float]] = []
        for rule in definition.get("rules") or []:
            if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility" or not rule.get("condition"):
                continue
            power = toughness = 0.0
            for modifier in rule.get("modifiers") or []:
                if isinstance(modifier, Mapping) and modifier.get("kind") in CONTINUOUS and \
                        (modifier.get("objects") or {}).get("kind") == "self":
                    for key, value in (("power", modifier.get("power")), ("toughness", modifier.get("toughness"))):
                        if isinstance(value, Mapping) and value.get("kind") == "integer":
                            if key == "power":
                                power += _number(value.get("value"))
                            else:
                                toughness += _number(value.get("value"))
            if not power and not toughness:
                continue
            before, after = (self._controller_condition(rule["condition"], p) for p in (owner, side))
            if before is None or after is None:
                self.net.unclassified["stolen:conditionNotRead"] += 1
                continue
            statics.append((before, after, power, toughness))
        if not statics or len(statics) > 2:
            return [t]
        stolen = next((p.split(":", 2)[2] for p, _ in t.outputs if p.startswith(f"bf:{side}:")), None)
        if stolen is None:
            return [t]
        out: list[Transition] = []
        for outcomes in product(*([(True, True), (True, False), (False, True), (False, False)] for _ in statics)):
            guards: list[Guard] = []
            power = toughness = 0.0
            for (before, after, p, tough), (held, holds) in zip(statics, outcomes, strict=True):
                guards += before[0 if held else 1] + after[0 if holds else 1]
                power += p * (holds - held)
                toughness += tough * (holds - held)
            shifted = {f"boost:{side}:{stolen}": power, f"tough:{side}:{stolen}": toughness}
            outputs = [(p, Lin(w.const + shifted[p], w.terms, floor=-1e9) if p in shifted and isinstance(w, Lin) else w)
                       for p, w in t.outputs]
            tag = "".join(f"{int(held)}{int(holds)}" for held, holds in outcomes)
            out.append(replace(t, id=f"{t.id}#rule{tag}", inputs=list(t.inputs), reads=list(t.reads),
                               guards=[*t.guards, *guards], outputs=outputs,
                               provenance={**t.provenance, "newController": tag,
                                           "readAfter": sorted({g.place for g in guards})}))
        return out

    def conditions_read_after_costs(self) -> None:
        """A gain of control's conditions read for the creature's controllers (`_new_controller_statics`)
        hold as the move resolves (CR 608.2h), once its costs are paid: a guard on a count the
        move itself changes (the spell's card leaving its caster's hand) reads that count after
        the change. A move held on the stack (`held_targets`) is cast first: its resolution's own
        arcs change nothing of it. Run once the held moves are split."""
        for t in self.net.transitions.values():
            places = set(t.provenance.get("readAfter") or ())
            if not places:
                continue
            change: dict[str, float] = defaultdict(float)
            for sign, arcs in ((-1.0, t.inputs), (1.0, t.outputs)):
                for place, weight in arcs:
                    if place in places and (value := weight.constant()) is not None:
                        change[place] += sign * value
            t.guards = [Guard(g.place, g.op, Lin(g.rhs.const - change[g.place], g.rhs.terms, floor=-BIG_GUARD), g.family)
                        if change[g.place] and isinstance(g.rhs, Lin) else g for g in t.guards]

    def _controller_condition(self, condition: Any, player: str) -> tuple[list[Guard], list[Guard]] | None:
        """A static's condition read for `player` as its source's controller: the guards that hold
        while it does and while it does not (its controller's life, cards in a zone, the
        creatures its opponents control); None for a condition the net does not read."""
        life = self._life_gate(player, condition)
        if life is not None:
            return [life[0]], [life[1]]
        return _creature_count_guards(condition, player) or _own_card_count_guards(condition, player)

    def condition_read(self, condition: Any, side: str, name: str, index: int) -> tuple[list[Guard], list[Guard]] | None:
        """An effect's own condition, read as it resolves: the guards that hold while it does and while it does
        not (events counted this turn, cards in a zone, creatures or life, permanents a filter accepts, the
        counters on the source); None for a condition the net does not read."""
        if not isinstance(condition, Mapping):
            return None
        if condition.get("kind") == "not" and isinstance(condition.get("operand"), Mapping):
            inner = self.condition_read(condition["operand"], side, name, index)
            return None if inner is None else (inner[1], inner[0])
        if condition.get("kind") == "controlsPermanent":
            condition = {"kind": "compare", "operator": ">=", "right": {"kind": "integer", "value": 1}, "left": {
                "kind": "countPermanents", "player": condition.get("player"), "where": condition.get("where")}}
        if (check := _events_this_turn(condition, side)) is not None:
            place = self.net.place(check[0], "counter", None, conserved=False) if check[0] not in self.net.places else check[0]
            return _threshold_guards(place, ">=", check[1])
        if (found := self._controller_condition(condition, side)) is not None:
            return found
        where = condition.get("where") or {}
        if condition.get("kind") == "objectMatchesFilter" and (condition.get("object") or {}).get("kind") == "self" and \
                where == {"kind": "attackedThisTurn"}:
            # "only if this creature attacked this turn" (boast): counted by card (`own_attacks_counted`)
            place = self.net.place(f"attackedThisTurn:{side}:{name}", "counter", side, conserved=False)
            return _threshold_guards(place, ">=", 1.0)
        left, right = condition.get("left") or {}, condition.get("right") or {}
        if condition.get("kind") == "compare" and left.get("kind") == "countCounters" and right.get("kind") == "integer" and \
                (left.get("object") or {}).get("kind") == "self" and left.get("counter") not in OWN_COUNTERS_ELSEWHERE:
            # as many of its own counters ("no ice counters on it")
            place, least = self.net.place(f"pctr:{side}:{name}:{left.get('counter')}", "counter", side), _number(right.get("value"))
            if condition.get("operator") in {"==", "<="} and least == 0:
                return [Guard(place, "<=", const(0))], [Guard(place, ">=", const(1))]
            if condition.get("operator") == ">=":
                return _threshold_guards(place, ">=", least)
        if condition.get("kind") == "objectMatchesFilter" and (condition.get("object") or {}).get("kind") == "self" and \
                where.get("kind") == "hasCounter" and where.get("counter") not in OWN_COUNTERS_ELSEWHERE:
            place = self.net.place(f"pctr:{side}:{name}:{where.get('counter')}", "counter", side)
            return _threshold_guards(place, ">=", _number(where.get("minimum", 1)))
        gate = self._count_gate(side, name, index, condition)
        if gate is None or not isinstance(gate.rhs, Lin):
            return self._compared(condition, side)
        return [gate], [Guard(gate.place, "<=", Lin(gate.rhs.const - 1.0, gate.rhs.terms, floor=-BIG_GUARD))]

    def _compared(self, condition: Mapping[str, Any], side: str) -> tuple[list[Guard], list[Guard]] | None:
        """Two counts compared (`_counted`): the guard that holds while they do, and the one while they do not."""
        op = condition.get("operator")
        if condition.get("kind") != "compare" or op not in {">=", ">", "<=", "<"}:
            return None
        left, right = self._counted(condition.get("left"), side), self._counted(condition.get("right"), side)
        if left is None or right is None:
            return None
        # `more` is at least `less` (+ 1)
        more, less, least = (left, right, float(op == ">")) if op in {">=", ">"} else (right, left, float(op == "<"))
        terms = [*more.terms, *((-c, p, h) for c, p, h in less.terms)]
        lead = next((k for k, (c, _, _) in enumerate(terms) if abs(c) == 1.0), None)
        if lead is None:
            return None
        sign, place, _ = terms[lead]
        # sign * place + rest >= bound
        rest = tuple((-c * sign, p, h) for k, (c, p, h) in enumerate(terms) if k != lead)
        bound = (less.const + least - more.const) * sign
        holds = Guard(place, ">=" if sign > 0 else "<=", Lin(bound, rest, floor=-BIG_GUARD))
        fails = Guard(place, "<=" if sign > 0 else ">=", Lin(bound - sign, rest, floor=-BIG_GUARD))
        return [holds], [fails]

    def _counted(self, quantity: Any, side: str) -> Lin | None:
        """A count the net keeps exactly, or a number; None for any other quantity."""
        if not isinstance(quantity, Mapping) or quantity.get("kind") not in COUNTED:
            return None
        unread = Counter(self.net.unclassified)
        count = self.quantity(quantity, side)
        if self.net.unclassified != unread:
            self.net.unclassified.clear()
            self.net.unclassified.update(unread)
            return None
        return count if isinstance(count, Lin) and not any(p.startswith("bound:") for p in count.places()) else None

    def untargetable_targets(self) -> None:
        """Hexproof and shroud (CR 702.11b, 702.18a): a move that targets another player's creature
        (a removal or a fight's target, the target its counters go on, or an Aura cast's: the
        creature it enchants) of a kind with either keyword (printed or granted to the kind) is
        not made; one on a
        creature a static grants it to ("other creatures you control have hexproof") waits until
        the static's source leaves (`untargetable:` empty). Run once the targets and fights are
        expanded."""
        from .graph import other

        targeting: dict[tuple[str, str], bool] = {}
        for t in list(self.net.transitions.values()):
            side = str(t.side)
            source = (side, str(t.card))
            if source not in targeting:
                targeting[source] = _may_target(self.definitions.get(side, {}).get(source[1]))
            if not targeting[source]:
                continue  # it chooses as it resolves, and targets nothing (CR 115.10a)
            aimed: list[tuple[str, str]] = []
            target, fight = t.provenance.get("target"), t.provenance.get("fight")
            # the places that hold the target: read or taken, or (an Aura cast on a creature in
            # any zone, `_present`) guarded present
            holding = [p for p, _ in (*t.inputs, *t.reads)]
            if target is None and t.kind == "cast" and not t.provenance.get("returns"):
                # an Aura spell targets the creature it will enchant (CR 303.4a, 115.1b)
                target = t.provenance.get("enchants")
                holding += [g.place for g in t.guards if g.op == ">="]
            if isinstance(fight, list) and len(fight) == 2:
                aimed.append((other(side), str(fight[1])))
            elif isinstance(target, str):
                aimed += [(parts[1], target) for parts in (p.split(":", 2) for p in holding)
                          if len(parts) == 3 and parts[0] in BATTLEFIELD_ZONES and parts[2] == target
                          and parts[1] != side][:1]
                self._protected_target(t, side, target, holding)
                if t.id not in self.net.transitions:
                    continue
            held = t.provenance.get("countersSide")
            if t.provenance.get("countersTarget") is not None and held not in (None, side):
                aimed.append((str(held), str(t.provenance.get("counters"))))  # counters on a target of theirs
            for q, kind in aimed:
                info = self.net.kinds.get((q, kind))
                if info is None:
                    continue
                definition = self.definition_of(q, kind, info) or \
                    self.definitions.get(other(q), {}).get(str(info.get("card")))
                printed = {str(a.get("kind")) for a in _keyword_abilities(definition or {})}
                if UNTARGETABLE & ({*info["keywords"]} | printed):
                    del self.net.transitions[t.id]
                    break
                for owner, place, where, left_out in self.untargetable:
                    if owner == q and info.get("card") != left_out and \
                            (not where or self.kind_accepts(definition, info, where)):
                        t.guards.append(Guard(place, "<=", const(0), "prohibition"))

    def _protected_target(self, t: Transition, side: str, target: str, holding: Sequence[str]) -> None:
        """Protection (CR 702.16b): no spell or ability whose source has the quality targets the creature, whoever
        controls it: the move is not made. A quality that only names spells leaves the abilities alone."""
        q = next((p.split(":", 2)[1] for p in holding if p.count(":") >= 2 and p.split(":", 1)[0] in BATTLEFIELD_ZONES
                  and p.split(":", 2)[2] == target), None)
        info = self.net.kinds.get((str(q), target))
        source = self.definitions[side].get(str(t.card)) if side in self.definitions else None
        if q is None or info is None or info.get("blank") or source is None:
            return
        printed = [] if info.get("token") else _keyword_abilities(self.definition_of(q, target, info) or {})
        qualities = [quality for a in printed if a.get("kind") == "protection" for quality in a.get("from") or []]
        spell = t.kind == "cast" and (not _is_permanent(source) or "enchants" in t.provenance)
        if protected_colors(info["keywords"]) & card_colors(source) or \
                any(self._has_quality(source, quality, spell) for quality in qualities):
            del self.net.transitions[t.id]

    def _has_quality(self, source: Mapping[str, Any], quality: Any, spell: bool) -> bool:
        """Whether a source has the quality a creature is protected from: a colour, a card type, a filter on it."""
        if isinstance(quality, str):
            return quality == "everything" or COLOR_WORDS.get(quality.lower()) in card_colors(source) or _is_type(source, quality)
        if not isinstance(quality, Mapping) or quality.get("kind") == "chosenColor":
            return False
        if quality.get("kind") == "sourceInDomain":
            return spell and quality.get("domain") == "spell" and self._matches(source, quality.get("where"))
        return self._matches(source, quality)

    def poison_grants(self) -> None:
        """A creature that has a combat keyword while an opponent has at least n poison counters
        (`_poison_condition`), or while another condition of its static holds (`_static_gate`,
        `gated_grants`): its kind with the keyword, moved to and back as the condition changes
        (urgent, as a static applies, CR 611.3a): on the battlefield, and as an unblocked
        attacker (`atk`, `struck`, `done`: a poison counter from a first strike gives it the keyword
        for the regular damage step). A blocked attacker or a blocker keeps its kind (its pair)."""
        from .graph import other

        grants: list[tuple[str, str, tuple[str, ...], tuple[Guard, Guard]]] = []
        for side in self.net.players:
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                for rule in definition.get("rules") or []:
                    if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility":
                        continue
                    least = _poison_condition(rule.get("condition"))
                    keywords = [str(m.get("keyword")) for m in rule.get("modifiers") or []
                                if isinstance(m, Mapping) and m.get("kind") == "grantKeyword" and
                                (m.get("objects") or {}).get("kind") == "self" and m.get("keyword") in COMBAT_KEYWORDS]
                    if least is None or not keywords:
                        continue
                    self.net.poison_keywords[(side, name)] = (least, tuple(keywords))
                    poison = f"poison:{other(side)}"
                    grants.append((side, name, tuple(keywords), (Guard(poison, ">=", const(least)),
                                                                 Guard(poison, "<=", const(least - 1)))))
        gated = len(grants)
        for at, (side, name, granted, (holds, fails)) in enumerate([*grants, *self.gated_grants]):
            for (q, kind), info in sorted(self.net.kinds.items()):
                # a gated grant reaches the kinds derived from the card too (an Aura's keyword:
                # the lattice joins both ways, `derive_kind`)
                if q != side or info.get("card") != name or info.get("parents") and at < gated or \
                        not set(granted) - set(info["keywords"]):
                    continue
                derived = derive_kind(self.net, q, kind, granted, power=info["power"], toughness=info["toughness"])
                if derived == kind:
                    continue
                for zone in (*IDLE_ZONES, "atk", "struck", "done"):
                    for place in (f"{zone}:{q}:{kind}", f"{zone}:{q}:{derived}"):
                        self.net.place(place, "combat" if zone not in IDLE_ZONES else "card", q)
                    for tid, src, dst, guard in ((f"gains:{q}:{kind}@{zone}", kind, derived, holds),
                                                 (f"loses:{q}:{derived}@{zone}", derived, kind, fails)):
                        self.net.add(Transition(tid, "static", q, name, f"{src} becomes {dst}", urgent=True,
                                                inputs=[(f"{zone}:{q}:{src}", const(1))], guards=[guard],
                                                outputs=[(f"{zone}:{q}:{dst}", const(1))],
                                                provenance={"card": name, "path": "condition"}))

    def graveyard_types(self) -> None:
        """The card types among the cards in a player's graveyard ("four or more card types among
        cards in your graveyard", `_static_gate`): per card type, `gyHas:player:type` is 1 while a
        card of that type is in the graveyard by name (`gy:player:card`), and `gyTypes:player`
        counts those types; urgent moves keep both as the graveyard changes. Cards the net does not
        name there (an unlisted card) add no type: the count may be short, never long. `any` for the
        player: the cards in every graveyard together (`gyTypes:any`)."""
        for q in sorted(self.graveyard_type_counts):
            by_type: dict[str, list[str]] = defaultdict(list)
            for owner in self.net.players if q == "any" else (q,):
                for name, definition in sorted(self.definitions.get(owner, {}).items()):
                    kind = self.net.kinds.get((owner, name)) or {}
                    if kind.get("token") or definition.get("isToken") or name in self.pieces[owner]:
                        continue  # a token never stays in a graveyard (CR 111.7)
                    for card_type in _card_types(definition):
                        by_type[card_type].append(self.net.place(f"gy:{owner}:{name}", "card", owner))
            count = self.net.place(f"gyTypes:{q}", "rule", q, conserved=False)
            for card_type, places in sorted(by_type.items()):
                has = self.net.place(f"gyHas:{q}:{card_type}", "rule", q, conserved=False)
                first, rest = places[0], tuple((-1.0, p, False) for p in places[1:])
                self.net.add(Transition(
                    f"gyType:{q}:{card_type}:gains", "static", q, None, f"a {card_type} card is in the graveyard",
                    urgent=True, guards=[Guard(has, "<=", const(0)), Guard(first, ">=", Lin(1.0, rest, floor=-BIG_GUARD))],
                    outputs=[(has, const(1)), (count, const(1))], provenance={"cardType": card_type}))
                self.net.add(Transition(
                    f"gyType:{q}:{card_type}:loses", "static", q, None, f"no {card_type} card is in the graveyard",
                    urgent=True, inputs=[(has, const(1)), (count, const(1))],
                    guards=[Guard(first, "<=", Lin(0.0, rest, floor=-BIG_GUARD))], provenance={"cardType": card_type}))
        for q, least in sorted(self.type_thresholds):
            enough = f"gyTypesFrom:{q}:{least}"
            for change, there, op, bound in (("gains", "<=", ">=", least), ("loses", ">=", "<=", least - 1)):
                self.net.add(Transition(
                    f"{enough}:{change}", "static", None, None, f"{least} card types in a graveyard: {change}", urgent=True,
                    guards=[Guard(enough, there, const(float(change == "loses"))), Guard(f"gyTypes:{q}", op, const(bound))],
                    inputs=[(enough, const(1))] if change == "loses" else [],
                    outputs=[(enough, const(1))] if change == "gains" else []))

    def types_from(self, side: str, condition: Any) -> str | None:
        """The place that is 1 while there are N or more card types in a graveyard, for a condition that asks it."""
        if not isinstance(condition, Mapping) or condition.get("kind") != "compare" or condition.get("operator") != ">=" or \
                (condition.get("right") or {}).get("kind") != "integer":
            return None
        count = self.graveyard_types_of(condition.get("left"), side)
        if count is None:
            return None
        q, least = count.split(":")[1], int(_number(condition["right"].get("value")))
        self.type_thresholds.add((q, least))
        return self.net.place(f"gyTypesFrom:{q}:{least}", "rule", None if q == "any" else q, conserved=False)

    def _own_body(self, side: str, name: str, modifier: Mapping[str, Any]) -> bool:
        """A power and a toughness the card counts from the game (CR 604.3: "equal to the number of card types among
        cards in all graveyards", and that number plus 1): its printed body is the constant part, the rest its bonus."""
        info = self.net.kinds.get((side, name))
        rest: dict[str, Any] = {}
        for key in ("power", "toughness"):
            quantity = modifier.get(key)
            form = self._linear(quantity, side)
            if info is None or form is None or form[0] != info[key]:
                return False
            rest[key] = {"kind": "subtract", "left": quantity, "right": {"kind": "integer", "value": form[0]}}
        return self._linear_bonus(side, name, rest)

    def classify_statics(self) -> None:
        """Sort every static modifier; permissions and prohibitions become places the source's
        entering fills; reducers and taxes become arc terms; timing adds a flash cast."""
        from .graph import other

        self.bans: list[tuple[str, str, str, Mapping[str, Any]]] = []
        self.land_mana: list[tuple[str, Mapping[str, Any]]] = []  # (`land_mana_replaced`)
        self.taxed_per_cast: dict[str, tuple[str, str]] = {}  # (`taxes_per_spell`)
        """(modifier kind, the place that says it holds, side, modifier) of each of `BANS`."""
        self.holds: list[tuple[str, str, str, str, int, Mapping[str, Any]]] = []
        """(modifier kind, the place that says it holds, side, card, rule, modifier) of what keeps permanents tapped or
        cards from being drawn (`untap_locks`, `draw_locks`)."""
        self.reducers: dict[str, list[tuple[Any, tuple[float, str, bool]]]] = defaultdict(list)
        self.flash: dict[str, list[tuple[Any, str]]] = defaultdict(list)
        self.prohibited: dict[str, list[str]] = defaultdict(list)
        self.named_effects = {}
        self.named_moves = defaultdict(lambda: defaultdict(set))
        self.attached_prohibitions: list[tuple[str, str]] = []
        """(side, Aura) of each "enchanted creature's activated abilities can't be activated"."""
        self.attack_filters: dict[str, Any] = {}
        """Per `prohibit:attack:` place: the creatures it keeps from attacking (None: every one)."""
        self.attack_taxes: dict[str, list[tuple[float, str]]] = defaultdict(list)
        """Per attacking player: (mana per attacker, what counts its sources) of each attack tax."""
        self.permissions: dict[str, str] = {}
        self.attached: dict[str, dict[str, Any]] = {}
        self.life_gain_plus: list[tuple[str, str, str, float]] = []
        self.anthem_others: list[tuple[str, str, float, float, tuple[str, ...]]] = []
        """(side, card, +X, +Y, its battlefield places): "other <filter> you control get +X/+Y"
        reaching the card's own copies."""
        """(player whose gains grow, side, card, amount): "you gain that much plus N instead"."""
        self.attach_arcs: dict[tuple[str, str], list[tuple[str, list[tuple[str, Expr]], list[tuple[str, Expr]],
                                                          list[tuple[str, Expr]]]]] = defaultdict(list)
        """Per Aura, the arcs of each attachment its cast makes: (kind, inputs, reads, outputs)."""
        self.activation_conditions: list[tuple[str, str, int, Mapping[str, Any]]] = []
        """Per side and Aura: the power and keywords it gives the creature it enchants."""
        self.count_filters: dict[str, tuple[tuple[str, ...], Any]] = {}
        """`counted:i` -> the sides and filter of the permanents a count bonus counts."""
        self.count_bonuses_of: list[tuple[str, str, str, str, float, float]] = []
        """(counted place, "self" or "attached", side, card, power, toughness per permanent)."""
        self.gy_exile: set[str] = set()
        self.gated_grants: list[tuple[str, str, tuple[str, ...], tuple[Guard, Guard]]] = []
        """(side, card, keywords, gate): combat keywords a static gives its own creature while its
        condition holds (`conditional_grants`)."""
        self.counter_plus: dict[str, float] = {}
        """Per player, how many more counters each placement on their permanents gets per copy of
        a replacement static ("that many plus one"); `ctrPlus:<player>` counts it in play."""
        """The sides whose cards go to exile instead of their graveyard while a source stays."""
        for at, (side, name, rule) in enumerate(self.statics):
            gate = self._static_gate(side, rule.get("condition"))
            presence = [] if gate else self.net.cards[f"{side}:{name}"]["presence"]
            always = len(presence)
            if gate:
                own = tuple(GRANTED.get(str(m.get("keyword")), str(m.get("keyword")))
                            for m in rule.get("modifiers") or [] if _own_grant(m))
                if own:
                    self.gated_grants.append((side, name, own, gate))
            own_size: list[tuple[str, Expr]] = []  # what each copy has of its own, not once per copy
            here = f"on:{side}:{name}:{at}" if gate else \
                f"{READY if _while_untapped(rule.get('condition')) else IN_PLAY}:{side}:{name}"
            for modifier in rule.get("modifiers") or []:
                if not isinstance(modifier, Mapping):
                    continue
                kind = str(modifier.get("kind", ""))
                if self.named_static(side, name, modifier):
                    continue  # on the sources with a chosen name only
                player = (modifier.get("player") or modifier.get("players") or {})
                player_kind = player.get("kind") if isinstance(player, Mapping) else None
                targets = [other(side)] if player_kind in {"opponent", "opponentsOf"} else \
                    [side, other(side)] if player_kind == "eachPlayer" else [side]
                if kind in PERMISSIONS:
                    self.net.families[f"permission:{kind}"] += 1
                    if kind == "additionalLandPlay":
                        amount = self.quantity(modifier.get("count"), side)
                        presence += [(f"extraLand:{side}", amount), (f"landDrops:{side}", amount)]
                    elif kind == "noMaximumHandSize":
                        presence.append((f"noMaxHand:{side}", const(1)))
                    elif kind == "playLandsFromGraveyard":
                        place = self.net.place(f"perm:{side}:landsFromGraveyard", "permission", side,
                                               conserved=False)
                        self.permissions[f"landsFromGraveyard:{side}"] = place
                        presence.append((place, const(1)))
                    elif not _gives_free_casts(modifier) or rule.get("condition"):  # those: `_free_casts`
                        self.net.unclassified[f"permission:{kind}:noArc"] += 1
                elif kind == "retainUnspentMana":
                    # "you don't lose unspent green mana as steps and phases end" (`mana_kept`)
                    for s in targets:
                        presence += [(self.net.place(f"keep:{s}:{symbol}", "permission", s, conserved=False), const(1))
                                     for symbol in modifier.get("symbols") or []]
                elif kind == "prohibitActivation" and _object_sources(modifier) is not None:
                    # "its activated abilities can't be activated": the abilities of an object, not
                    # every activation of a player. An Aura's enchanted creature: a guard on that
                    # creature's own activations (`attached_activation_prohibitions`); another
                    # object is not read
                    if _object_sources(modifier) == "attachedPermanent":
                        self.net.families[f"prohibition:{kind}:attached"] += 1
                        self.attached_prohibitions.append((side, name))
                    else:
                        self.net.unclassified[f"prohibition:{kind}:{_object_sources(modifier)}"] += 1
                elif kind == "untapLimitPerUntapStep":
                    self.net.families[f"prohibition:{kind}"] += 1
                    self.holds.append((kind, here, side, name, self._rule_index(side, name, rule), modifier))
                elif kind in BANS:
                    self.net.families[f"prohibition:{kind}"] += 1
                    self.bans.append((kind, here, side, modifier))
                    if kind == "castLimitPerTurn":
                        for q in self.net.players:  # (its count is there before the casts are built)
                            self.count_casts(q, "turn", modifier.get("where"))
                elif kind in PROHIBITIONS:
                    self.net.families[f"prohibition:{kind}"] += 1
                    scope = PROHIBITIONS[kind]
                    if kind == "prohibitPlayerAction" and modifier.get("action") == "gainLife":
                        scope = "gainLife"  # "players can't gain life" (`life_gain_prohibited`)
                    if scope in {"draw", "untap", "action"}:
                        objects = modifier.get("objects") or {}
                        if scope == "draw" or kind == "doesNotUntap" and objects.get("kind") == "permanents":
                            self.holds.append((kind, here, side, name, self._rule_index(side, name, rule), modifier))
                            for q in self.net.players if kind == "drawLimitPerTurn" else ():
                                self.counted_draws.add(q)
                        elif kind != "doesNotUntap" or objects.get("kind") != "self" or rule.get("condition"):
                            self.net.unclassified[f"prohibition:{modifier.get('action') or kind}"] += 1  # no move reads it
                        continue
                    caused = modifier.get("causedBy") or {}
                    # a trigger suppression with no player named stops every player's triggers
                    for s in (targets if player_kind else [side, other(side)] if scope == "trigger" else [other(side)]):
                        place = self.net.place(f"prohibit:{scope}:{s}:{name}", "prohibition", s, conserved=False)
                        self.prohibited[f"{scope}:{s}"].append(place)
                        presence.append((place, const(1)))
                        if scope == "trigger" and isinstance(caused, Mapping) and caused.get("kind") == "enterBattlefield":
                            self.enter_suppressions.append(
                                (place, s, side, name, (caused.get("object") or {}).get("where")))
                        if scope == "attack":
                            objects = modifier.get("objects") or {}
                            self.attack_filters[place] = objects.get("where") if isinstance(objects, Mapping) else None
                elif kind == "loseAllAbilities" and _every_creature(modifier):
                    # "creatures lose all abilities": their enter triggers stay silent (`_quiet_places`,
                    # `enters_signal`); their keywords and activated abilities are not read as lost
                    self.net.families["prohibition:abilities"] += 1
                    self.net.unclassified["lost:keywordsAndActivated"] += 1
                    place = self.net.place(f"prohibit:abilities:{side}:{name}", "prohibition", side, conserved=False)
                    self.abilities_lost.add(place)
                    presence.append((place, const(1)))
                    self.enter_suppressions += [(place, s, side, name, modifier["objects"]["where"]) for s in (side, other(side))]
                elif kind == "attackTax":
                    # each creature attacking the source's controller costs its controller this much
                    # (CR 508.1h): a generic cost on its attack, not on any spell
                    self.net.families[f"cost:{kind}"] += 1
                    raw = modifier.get("amount")
                    k = (self.quantity(raw, side).constant() or 1.0) if raw is not None else 1.0
                    self.attack_taxes[other(side)].append((k, here))
                elif kind in {"modifyActivationCost", "increaseOwnCastingCost"}:
                    self.net.unclassified[f"cost:{kind}"] += 1  # on an ability, or per target: not on every cast
                elif kind in COSTS and (limits := [k for k in COST_TERMS if modifier.get(k)]):
                    self.net.unclassified[f"cost:{kind}:{limits[0]}"] += 1  # not on every cast
                elif kind in COSTS:
                    self.net.families[f"cost:{kind}"] += 1
                    if COSTS[kind] == "reducer":
                        raw = modifier.get("amount")
                        per = self.quantity(raw, side) if raw is not None else const(1)
                        where = modifier.get("where") or ({"kind": "self", "name": name}
                                                          if kind == "reduceOwnGenericCastingCost" else None)
                        if kind == "reduceOwnGenericCastingCost" and per.constant() is None:
                            # affinity-like: the reduction counts what the side has
                            for coef, place, _ in getattr(per, "terms", ()):
                                self.reducers[side].append((where, (-coef, place, False)))
                        else:
                            k = per.constant() or 1.0
                            owner = side if kind == "reduceOwnGenericCastingCost" else side
                            self.reducers[owner].append((where, (-k, here, False)))
                    else:
                        more = _mana_asked(modifier)
                        if more is None:
                            self.net.unclassified[f"cost:{kind}"] += 1
                            continue
                        event = modifier.get("perEvent") or {}
                        if event and (event.get("kind"), event.get("event"), (event.get("player") or {}).get("kind")) != (
                                "countEventsThisTurn", "spellCast", "castingPlayer"):
                            self.net.unclassified[f"cost:{kind}:perEvent"] += 1
                            continue
                        for s in targets if player_kind else [other(side), side]:
                            if event:  # {1} more for each other spell that player has cast this turn
                                asked = self.net.place(f"perCast:{s}:{side}:{name}:{at}", "rule", side, conserved=False)
                                self.taxed_per_cast[asked] = (self.count_casts(s, "turn", event.get("where")), here)
                                self.reducers[s].append((modifier.get("where"), (more, asked, True)))
                                continue
                            during, asked = modifier.get("duringCasterTurn"), here
                            if during is not None:  # on the caster's turn only, or on every other one
                                asked = f"on:{side}:{name}:{at}:{s}"
                                self._gated_static(side, name, f"{at}:{s}", self._turn_gate(s if during else other(s)), [], here)
                            self.reducers[s].append((modifier.get("where"), (more, asked, True)))
                elif kind in TIMING:
                    self.net.families[f"timing:{kind}"] += 1
                    if kind in {"grantFlashCasting", "castAsThoughFlash"}:
                        place = self.net.place(f"perm:{side}:flash:{name}", "permission", side, conserved=False)
                        self.flash[side].append((modifier.get("where"), place))
                        presence.append((place, const(1)))
                elif _smaller_cant_block(modifier):
                    # "creatures with power less than this creature's can't block it": a guard on
                    # each block of it (`power_block_restrictions`)
                    self.net.families["block:smallerPower"] += 1
                    self.smaller_cant_block.add((side, name))
                elif _blocks_only_flyers(modifier) and (modifier.get("blockers") or {}).get("kind") in \
                        {"self", "attachedPermanent"}:
                    # "can block only creatures with flying": a keyword of the kind (`_keywords`),
                    # or of the creature an Aura enchants
                    self.net.families["block:onlyFlyers"] += 1
                    if (modifier.get("blockers") or {}).get("kind") == "attachedPermanent":
                        self.attached.setdefault(f"{side}:{name}", {"power": 0.0, "toughness": 0.0, "keywords": set()})[
                            "keywords"].add(BLOCKS_ONLY_FLYERS)
                elif kind == "grantKeyword" and _counter_grant(modifier) and \
                        str(modifier.get("keyword")) in COMBAT_KEYWORDS:
                    # "each creature you control with a +1/+1 counter on it has ...": read in
                    # combat, from its kind's counters (`ctr`) while the source is there
                    self.net.families["grant:withCounter"] += 1
                    self.net.counter_grants[side].append((str(modifier.get("keyword")), name))
                elif kind == "grantKeyword" and str(modifier.get("keyword")) in UNTARGETABLE and \
                        (modifier.get("objects") or {}).get("kind") in {"permanents", "union"}:
                    # "other creatures you control have hexproof": a target move on one of them waits
                    # until the source leaves (`untargetable_targets`)
                    self.net.families["grant:untargetable"] += 1
                    place = self.net.place(f"untargetable:{side}:{name}:{at}", "prohibition", side, conserved=False)
                    presence.append((place, const(1)))
                    objects = modifier["objects"]
                    for selector in objects.get("selectors") or [] if objects.get("kind") == "union" else [objects]:
                        if not isinstance(selector, Mapping) or selector.get("kind") != "permanents":
                            continue
                        controller = (selector.get("controller") or {}).get("kind")
                        for q in [side] if controller in {"controllerOf", "you"} else \
                                [other(side)] if controller in {"opponentsOf", "opponent"} else [side, other(side)]:
                            self.untargetable.append((q, place, selector.get("where"),
                                                      name if selector.get("excludeSource") else None))
                elif kind == "permanentsEnterTapped" and (modifier.get("objects") or {}).get("kind") == "permanents":
                    # creatures (a filter's permanents) enter tapped while the source is there
                    self.net.families["enters:tapped"] += 1
                    objects = modifier["objects"]
                    controller = (objects.get("controller") or {}).get("kind")
                    for q in [side] if controller in {"controllerOf", "you"} else \
                            [other(side)] if controller in {"opponentsOf", "opponent"} else [side, other(side)]:
                        place = self.net.place(f"entersTapped:{q}:{name}:{at}", "rule", q, conserved=False)
                        presence.append((place, const(1)))
                        self.enter_tapped.append((place, q, objects.get("where")))
                elif kind == "grantKeyword" and str(modifier.get("keyword")) in FLAG_KEYWORDS and \
                        (modifier.get("objects") or {}).get("kind") == "permanents" and \
                        ((modifier["objects"].get("controller") or {}).get("kind") in {"controllerOf", "you"}):
                    # "other Cats you control have lifelink": a flag on their kinds (`read_flags`)
                    self.net.families["grant:flag"] += 1
                    objects = modifier["objects"]
                    place = self.net.place(f"staticKw:{side}:{name}:{at}:{modifier['keyword']}", "rule", side, conserved=False)
                    presence.append((place, const(1)))
                    self.keyword_flags.append((place, str(modifier["keyword"]), side, objects.get("where"), None,
                                               name if objects.get("excludeSource") else None))
                elif (modifier.get("objects") or {}).get("kind") == "attachedPermanent" and \
                        kind in {*CONTINUOUS, "grantKeyword"}:
                    # an Aura's bonus goes to the creature it enchants (`attach_variants`), not to all
                    self.net.families[f"attached:{kind}"] += 1
                    attached = self.attached.setdefault(f"{side}:{name}",
                                                        {"power": 0.0, "toughness": 0.0, "keywords": set()})
                    power, toughness = modifier.get("power"), modifier.get("toughness")
                    if kind in CONTINUOUS and self._count_bonus(side, name, modifier, "attached"):
                        attached["counted"] = True
                    if kind in CONTINUOUS and isinstance(power, Mapping) and power.get("kind") == "integer":
                        attached["power"] += _number(power.get("value"))
                    if kind in CONTINUOUS and isinstance(toughness, Mapping) and toughness.get("kind") == "integer":
                        attached["toughness"] += _number(toughness.get("value"))
                    elif kind == "grantKeyword":
                        keyword = GRANTED.get(str(modifier.get("keyword")), str(modifier.get("keyword")))
                        if keyword in COMBAT_KEYWORDS:
                            attached["keywords"].add(keyword)
                elif gate and _own_grant(modifier):
                    # "this has flying as long as ...": its kind moves to the kind with the keyword
                    # while the condition holds (`conditional_grants`)
                    self.net.families["grant:selfConditional"] += 1
                elif gate and kind in CONTINUOUS and (modifier.get("objects") or {}).get("kind") == "self" and \
                        all((modifier.get(key) or {"kind": "integer"}).get("kind") == "integer"
                            for key in ("power", "toughness")) and (side, name) in self.net.kinds:
                    # "this gets +N/+N as long as ...": a lasting bonus of its own kind while the
                    # condition holds (`_gated_static`); a kind derived from it reads it (`power_of`)
                    self.net.families["pump:selfConditional"] += 1
                    own_size += [(place, carried_const(_number((modifier.get(key) or {}).get("value"))))
                                 for place, key in ((f"boost:{side}:{name}", "power"), (f"tough:{side}:{name}", "toughness"))
                                 if _number((modifier.get(key) or {}).get("value"))]
                elif kind == "increaseDrawReplacementCount" and (most := _hand_at_most(rule.get("condition"))) is not None:
                    self.more_drawn.append((side, name, _number(modifier.get("amount") or 1), most))
                elif kind == "replaceDamage" and self._damage_shield(side, name, modifier, presence):
                    self.net.families["replaceDamage:prevent"] += 1
                elif kind == "replaceEventQuantity" and self._counter_plus(side, modifier, presence):
                    self.net.families["replace:counterPlacement"] += 1
                elif kind == "replaceEventQuantity" and self._token_multiplier(side, name, modifier, presence):
                    self.net.families["replace:tokenCreation"] += 1
                elif kind == "replaceGraveyardDestination" and (modifier.get("to") or {}).get("kind") == "exile":
                    # a card that would go to these graveyards goes to exile instead, while the
                    # source stays (CR 614.1a): an urgent move from the graveyard to exile
                    owners = (modifier.get("graveyardOwners") or {}).get("kind")
                    for q in [other(side)] if owners in {"opponent", "opponentsOf"} else \
                            [side] if owners in {"you", "controllerOf"} else [side, other(side)]:
                        place = self.net.place(f"gyExile:{q}", "rule", q, conserved=False)
                        presence.append((place, const(1)))
                        self.gy_exile.add(q)
                elif kind in CONTINUOUS and (modifier.get("objects") or {}).get("kind") == "self" and \
                        self._count_bonus(side, name, modifier, "self"):
                    self.net.families["count:self"] += 1
                elif kind in CONTINUOUS and (modifier.get("objects") or {}).get("kind") == "self" and \
                        any((modifier.get(key) or {"kind": "integer"}).get("kind") != "integer"
                            for key in ("power", "toughness")):
                    # a bonus of its own that depends on the game ("gets -X/-X, where X is your life total")
                    if not rule.get("condition") and self._linear_bonus(side, name, modifier):
                        self.net.families["linear:self"] += 1
                    else:  # its size stays the printed one
                        self.net.unclassified[f"modifier:{kind}:self"] += 1
                elif kind in CONTINUOUS:
                    power = modifier.get("power")
                    if isinstance(power, Mapping) and power.get("kind") == "integer":
                        objects = modifier.get("objects") or {}
                        if objects.get("kind") != "self":
                            filtered = self._filtered_anthem(side, name, modifier)
                            presence += filtered if filtered is not None else \
                                [(f"anthem:{side}", const(float(power.get("value") or 0)))]
                elif kind == "setPower" and (modifier.get("objects") or {}).get("kind") == "self" and \
                        self._count_bonus(side, name, {"power": modifier.get("power")}, "self"):
                    # a power counted from the board (a characteristic-defining ability, CR 604.3):
                    # its printed "*" is 0, and the count is its bonus
                    self.net.families["count:setPower"] += 1
                elif kind == "setBasePowerToughness" and (modifier.get("objects") or {}).get("kind") == "self" and \
                        not rule.get("condition") and self._own_body(side, name, modifier):
                    self.net.families["count:setBasePowerToughness"] += 1
                elif _land_color(rule, modifier):
                    self.net.families["landType:given"] += 1  # `given_land_types`
                elif kind == "replaceLifeGain" and self._life_gain_plus(side, name, modifier):
                    self.net.families["replace:lifeGain"] += 1
                elif kind == "prohibitManaPayment" and (modifier.get("object") or {}).get("kind") == "self":
                    self.net.families["cost:noMana"] += 1  # (`manaless_casts`)
                elif kind == "grantWard":
                    self.net.families["ward:granted"] += 1  # (`targeting_paid`)
                elif kind == "replaceLandManaType" and (modifier.get("mana") or {}).get("symbol") and \
                        modifier.get("quantity") in {"one", "unchanged"} and modifier.get("tapper") == "anyPlayer" and \
                        (modifier.get("objects") or {}).get("kind") == "permanents" and not modifier["objects"].get("controller"):
                    self.net.families["mana:landReplaced"] += 1
                    self.land_mana.append((here, modifier))
                else:
                    self.net.unclassified[f"modifier:{kind}"] += 1
            if rule.get("condition") and gate is None and _poison_condition(rule["condition"]) is None and \
                    _hand_at_most(rule["condition"]) is None and \
                    (len(presence) > always or not _while_untapped(rule["condition"])):  # (`here` reads the untapped ones)
                self.net.unclassified[f"staticCondition:{rule['condition'].get('kind')}"] += 1
            if gate:
                self._gated_static(side, name, str(at), gate, presence, f"{IN_PLAY}:{side}:{name}")
                self._own_size(side, name, at, gate, own_size)

    def _life_gate(self, side: str, condition: Any) -> tuple[Guard, Guard] | None:
        """A static's own condition on a player's life ("as long as you have at least N life",
        "N more life than you started with", CR 611.3a: it applies only while that holds), as the
        guards that hold while it does and while it does not. None without a condition, or one
        the net does not read (the static then always applies)."""
        from .graph import other

        if not isinstance(condition, Mapping) or condition.get("kind") != "compare":
            return None
        left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
        if right.get("kind") != "integer" or op not in {">=", ">", "<=", "<"}:
            return None
        start = left.get("kind") == "subtract" and (left.get("right") or {}).get("kind") == "startingLifeTotal"
        life = left.get("left") or {} if start else left
        if life.get("kind") != "lifeTotal" or start and (left.get("right") or {}).get("player") != life.get("player"):
            return None
        player = (life.get("player") or {}).get("kind")
        if player not in {"controllerOf", "opponentsOf"}:
            return None
        q = side if player == "controllerOf" else other(side)
        # life = startLife + lifeGained - lifeLost: the condition is a bound on what was gained
        terms = ((-1.0, f"startLife:{q}", False), (1.0, f"lifeLost:{q}", False),
                 *(((1.0, self.net.place(f"startTotal:{q}", "rule", q, conserved=False), False),) if start else ()))
        n = _number(right.get("value")) + (1 if op == ">" else -1 if op == "<" else 0)
        gained = f"lifeGained:{q}"
        if op in {">=", ">"}:
            return (Guard(gained, ">=", Lin(n, terms, floor=-1e9)), Guard(gained, "<=", Lin(n - 1, terms, floor=-1e9)))
        return (Guard(gained, "<=", Lin(n, terms, floor=-1e9)), Guard(gained, ">=", Lin(n + 1, terms, floor=-1e9)))

    def _static_gate(self, side: str, condition: Any) -> tuple[Guard, Guard] | None:
        """A static's own condition the net reads (CR 611.3a: it applies only while that holds),
        as the guards that hold while it does and while it does not: a player's life
        (`_life_gate`), whose turn it is, the cards in a hand or a graveyard, the life a player lost this turn ("as long as you've lost life this
        turn": `lifeLost` less `lostAtTurn`), the card types among the cards in a player's
        graveyard (delirium: `gyTypes`, `graveyard_types`), how many permanents its controller has
        that a filter accepts ("as long as you control a Mountain", `tally_guard`). "An opponent" is the other player.
        None otherwise (the static is then reported, `classify_statics`)."""
        from .graph import other

        asked = condition.get("kind") if isinstance(condition, Mapping) else None
        if asked == "not":
            held = self._static_gate(side, condition.get("operand"))
            return None if held is None else (held[1], held[0])
        if asked == "playerQuantifier" and (condition.get("players") or {}).get("kind") == "opponentsOf":
            return self._static_gate(side, _of_player(condition.get("condition"), condition["players"]))
        if asked in {"duringControllerTurn", "notYourTurn"}:
            mine = self._turn_gate(side)
            return mine if asked == "duringControllerTurn" else (mine[1], mine[0])
        life = self._life_gate(side, condition)
        if life is not None or not isinstance(condition, Mapping) or condition.get("kind") != "compare":
            return life
        left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
        if right.get("kind") != "integer":
            return None
        n = _number(right.get("value")) + (1 if op == ">" else 0)
        player = (left.get("player") or (left.get("zone") or {}).get("player") or {}).get("kind")
        if player not in {"controllerOf", "you", "opponentsOf", "opponent"}:
            return None
        q = side if player in {"controllerOf", "you"} else other(side)
        bounds = {">=": (">=", n, "<=", n - 1), ">": (">=", n, "<=", n - 1), "<=": ("<=", n, ">=", n + 1),
                  "<": ("<=", n - 1, ">=", n)}.get(str(op))
        zone = left.get("zone") or {}
        if bounds is not None and left.get("kind") == "countCards" and zone.get("kind") in {"hand", "graveyard"} and \
                (zone["kind"] == "graveyard" or not left.get("where")):
            if not left.get("where"):
                total = f"{'gy' if zone['kind'] == 'graveyard' else 'hand'}:{q}"
                return Guard(total, bounds[0], const(bounds[1])), Guard(total, bounds[2], const(bounds[3]))
            named = [self.net.place(f"gy:{q}:{name}", "card", q) for name, d in sorted(self.definitions.get(q, {}).items())
                     if name not in self.pieces[q] and not d.get("isToken") and self._matches(d, left["where"])]
            if not named:
                named = [self.net.place(f"none:{q}", "rule", q, conserved=False)]
            rest = tuple((-1.0, place, False) for place in named[1:])
            return (Guard(named[0], bounds[0], Lin(bounds[1], rest, floor=-1e9)),
                    Guard(named[0], bounds[2], Lin(bounds[3], rest, floor=-1e9)))
        if bounds is not None and left.get("kind") == "countPermanents" and not left.get("excludeSource"):
            return (self.tally_guard(q, left.get("where"), bounds[0], bounds[1]),
                    self.tally_guard(q, left.get("where"), bounds[2], bounds[3]))
        if op not in {">=", ">"}:
            return None
        if left.get("kind") == "lifeLostThisTurn" or left.get("kind") == "countEventsThisTurn" and \
                left.get("event") == "lifeLost" and left.get("measure") == "amount" and not left.get("where"):
            since = ((1.0, f"lostAtTurn:{q}", False),)
            return (Guard(f"lifeLost:{q}", ">=", Lin(n, since, floor=-1e9)),
                    Guard(f"lifeLost:{q}", "<=", Lin(n - 1, since, floor=-1e9)))
        if left.get("kind") == "lifeGainedThisTurn":
            since = ((1.0, self.net.place(f"gainedAtTurn:{q}", "rule", q, conserved=False), False),)
            return (Guard(f"lifeGained:{q}", ">=", Lin(n, since, floor=-1e9)),
                    Guard(f"lifeGained:{q}", "<=", Lin(n - 1, since, floor=-1e9)))
        if left.get("kind") == "countDistinctCardTypes" and (left.get("zone") or {}).get("kind") == "graveyard" \
                and not left.get("where"):
            self.graveyard_type_counts.add(q)
            count = self.net.place(f"gyTypes:{q}", "rule", q, conserved=False)
            return Guard(count, ">=", const(n)), Guard(count, "<=", const(n - 1))
        return None

    def _rule_index(self, side: str, name: str, rule: Mapping[str, Any]) -> int:
        return next((n for n, r in enumerate(self.definitions[side][name].get("rules") or []) if r is rule or r == rule), -1)

    def _turn_gate(self, side: str) -> tuple[Guard, Guard]:
        """The guards that hold during `side`'s turn, and outside it."""
        steps = [self.net.place(phase_place(side, step), "phase", side) for step in STEPS]
        rest = tuple((-1.0, place, False) for place in steps[1:])
        return Guard(steps[0], ">=", Lin(1.0, rest, floor=-1e9)), Guard(steps[0], "<=", Lin(0.0, rest, floor=-1e9))

    def _gated_static(self, side: str, name: str, at: str, gate: tuple[Guard, Guard],
                      arcs: list[tuple[str, Expr]], here: str) -> None:
        """What a static with a condition (`_static_gate`) adds (`arcs`) comes and goes with it: an urgent move adds the
        arcs for a copy in play (`here`) while the condition holds (`on:` counts those), and another takes them back once
        it fails or the copy has left. Arcs that read the marking stay with the presence (always on)."""
        card = self.net.cards[f"{side}:{name}"]
        if any(weight.constant() is None for _, weight in arcs):
            self.net.unclassified["staticCondition:weightNotConstant"] += 1
            card["presence"] += arcs
            return
        on = self.net.place(f"on:{side}:{name}:{at}", "rule", side, conserved=False)
        holds, fails = gate
        card.setdefault("gated", []).append((on, holds, arcs))
        self.net.add(Transition(
            f"{on}:holds", "static", side, name, f"{name}'s condition holds", urgent=True,
            guards=[holds, Guard(on, "<=", Lin(-1.0, ((1.0, here, False),), floor=-1e9))],
            outputs=[(on, const(1)), *arcs], provenance={"card": name, "path": "staticAbility.condition"}))
        self.net.add(Transition(
            f"{on}:fails", "static", side, name, f"{name}'s condition no longer holds", urgent=True,
            guards=[fails], inputs=[(on, const(1)), *arcs],
            provenance={"card": name, "path": "staticAbility.condition"}))
        self.net.add(Transition(
            f"{on}:left", "static", side, name, f"{name} is no longer there", urgent=True,
            guards=[holds, Guard(on, ">=", Lin(1.0, ((1.0, here, False),), floor=-1e9))], inputs=[(on, const(1)), *arcs],
            provenance={"card": name, "path": "staticAbility.condition"}))

    def _own_size(self, side: str, name: str, at: int, gate: tuple[Guard, Guard], arcs: list[tuple[str, Expr]]) -> None:
        """"This gets +N/+N as long as ...": the bonus is on the kind, once however many copies there are, and goes as the
        condition fails (`own:` says it is there)."""
        if not arcs:
            return
        on = self.net.place(f"own:{side}:{name}:{at}", "rule", side, conserved=False)
        self.net.cards[f"{side}:{name}"].setdefault("ownSize", []).append((on, gate[0], arcs))
        given = {"card": name, "path": "staticAbility.condition"}
        self.net.add(Transition(f"{on}:holds", "static", side, name, f"{name}'s condition holds", urgent=True,
                                guards=[gate[0], Guard(on, "<=", const(0))], outputs=[(on, const(1)), *arcs], provenance=given))
        self.net.add(Transition(f"{on}:fails", "static", side, name, f"{name}'s condition no longer holds", urgent=True,
                                guards=[gate[1]], inputs=[(on, const(1)), *arcs], provenance=given))

    def protections(self, side: str) -> list[str]:
        """The places that say player `side` has protection from everything, one per side damage comes from, each a
        shield every damage arc to that player reads (`shielded`)."""
        places = []
        for source in self.net.players:
            place = self.net.place(f"prevent:{side}:{source}:{PROTECTED}", "rule", side, conserved=False)
            if (place, False) not in self.net.shields[(side, source)]:
                self.net.shields[(side, source)].append((place, False))
            places.append(place)
        return places

    def player_protection(self) -> None:
        """Protection from everything lasts until the player's next turn begins, and meanwhile the player is no
        legal target (CR 702.16b): a spell or an ability that chooses a target player does not choose them."""
        for q in self.net.players:
            place = f"prevent:{q}:{q}:{PROTECTED}"
            if place not in self.net.places:
                continue
            both = self.protections(q)
            for t in self.net.transitions.values():
                if t.kind == "pass" and any(p == phase_place(q, "untap") for p, _ in t.outputs):
                    t.resets += both
                elif t.side is not None and t.kind in {"cast", "activate"} and self._aims_at(t) == q:
                    t.guards.append(Guard(place, "<=", const(0)))

    def _aims_at(self, t: Transition) -> str | None:
        """The player a move's spell or ability must target ("target player", "target opponent"), or None."""
        from .graph import other

        definition = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
        index = t.provenance.get("ability")
        for i, rule in enumerate(definition.get("rules") or []):
            if not isinstance(rule, Mapping) or (index != i if t.kind == "activate" else rule.get("kind") != "spellAbility"):
                continue
            for choice in (rule.get("declaration") or {}).get("decisions") or []:
                if isinstance(choice, Mapping) and choice.get("kind") == "chooseTargets" and not choice.get("condition") and \
                        choice.get("minimum") and (choice.get("candidates") or {}).get("kind") == "players":
                    return str(t.side) if "^self" in t.id else other(str(t.side))
        return None

    def _damage_shield(self, side: str, name: str, modifier: Mapping[str, Any], presence: list[Any]) -> bool:
        """"If a source an opponent controls would deal damage to you, prevent N of that damage"
        (`replaceDamage` with a `prevent` replacement of a constant amount, to players): a place
        its source's presence fills with N per protected player, which every damage arc from the
        sources it names to that player subtracts (`shielded`). False when unread."""
        from .graph import other

        event = modifier.get("event") or {}
        replacement = modifier.get("replacement") or {}
        amount = replacement.get("amount") or {}
        recipients = event.get("recipients") or []
        if replacement.get("kind") != "prevent" or amount.get("kind") != "integer" or \
                event.get("damage") not in {"any", "combat"} or not recipients:
            return False
        protected: list[str] = []
        for recipient in recipients:
            player = recipient.get("player") or {} if isinstance(recipient, Mapping) else {}
            if not isinstance(recipient, Mapping) or recipient.get("kind") != "player" or \
                    player.get("kind") not in {"controllerOf", "opponentsOf"}:
                return False
            protected.append(side if player.get("kind") == "controllerOf" else other(side))
        source = event.get("source") or {}
        controller = (source.get("controller") or {}).get("kind")
        if source and (source.get("kind") != "objects" or controller not in {None, "opponentsOf"}):
            return False
        for q in protected:
            for s in [other(q)] if controller == "opponentsOf" else [q, other(q)]:
                place = self.net.place(f"prevent:{q}:{s}:{name}", "rule", q, conserved=False)
                self.net.shields[(q, s)].append((place, event.get("damage") == "combat"))
                presence.append((place, const(_number(amount.get("value")))))
        return True

    def _counter_plus(self, side: str, modifier: Mapping[str, Any], presence: list[Any]) -> bool:
        """"If one or more counters would be put on a creature you control, that many plus N are
        put on it instead" (`replaceEventQuantity` of a `counterPlacement` on permanents, adding a
        constant): while its source is there, `ctrPlus:<player>` holds N (`counter_variants`).
        False when unread (on players, or another quantity)."""
        from .graph import other

        event = modifier.get("event") or {}
        quantity = modifier.get("quantity") or {}
        right = quantity.get("right") or {}
        player = (event.get("player") or {}).get("kind")
        if event.get("kind") != "counterPlacement" or event.get("recipientKind") != "permanent" or \
                quantity.get("kind") != "add" or (quantity.get("left") or {}).get("kind") != "eventQuantity" or \
                right.get("kind") != "integer" or player not in {"controllerOf", "opponentsOf"}:
            return False
        q = side if player == "controllerOf" else other(side)
        extra = _number(right.get("value"))
        presence.append((self.net.place(f"ctrPlus:{q}", "rule", q, conserved=False), const(extra)))
        self.counter_plus[q] = extra
        return True

    def _token_multiplier(self, side: str, name: str, modifier: Mapping[str, Any], presence: list[Any]) -> bool:
        """"If an effect would create one or more tokens under your control, it creates twice that
        many instead" (`replaceEventQuantity` of a `tokenCreation`, the quantity a whole number of
        times the event's): while its source is there, `tokenTimes:<player>` counts it, and
        every token the net makes for that player comes that many times (`times_tokens`). At most
        `TOKEN_COPIES` copies count together. False when unread."""
        from .graph import other

        event, quantity = modifier.get("event") or {}, modifier.get("quantity") or {}
        player = (event.get("player") or {}).get("kind")
        sides = [quantity.get("left") or {}, quantity.get("right") or {}]
        factor = next((int(_number(s.get("value"))) for s in sides if s.get("kind") == "integer"), 0)
        if event.get("kind") != "tokenCreation" or event.get("where") or quantity.get("kind") != "multiply" or \
                not any(s.get("kind") == "eventQuantity" for s in sides) or factor not in {2, 3} or \
                player not in {"controllerOf", "opponentsOf"}:
            return False
        q = side if player == "controllerOf" else other(side)
        copies = min(TOKEN_COPIES, max(1, self.counts[side][name]))
        known = self.token_times.get(q)
        if known is not None and known[0] != factor:
            return False  # two different factors at once
        self.token_times[q] = (factor, min(TOKEN_COPIES, copies + (known[1] if known else 0)))
        presence.append((self.net.place(f"{TOKEN_TIMES}{q}", "rule", q, conserved=False), const(1)))
        return True

    def _plus_cases(self, sides: Sequence[str]) -> list[tuple[str, dict[str, float], list[Guard]]]:
        """The counter bonuses a placement on these sides' permanents may get (`counter_plus`):
        one case per number of replacement copies in play (0 to 2) on each side that has one, as
        (id suffix, extra counters per side, guards on `ctrPlus`)."""
        cases: list[tuple[str, dict[str, float], list[Guard]]] = [("", {}, [])]
        for q in sides:
            step = self.counter_plus.get(q)
            if not step:
                continue
            cases = [(f"{suffix}{'' if not k else f'+ctr{q}{k}'}", {**extra, q: step * k},
                      [*guards, Guard(f"ctrPlus:{q}", ">=", const(step * k)),
                       Guard(f"ctrPlus:{q}", "<=", const(step * k))])
                     for suffix, extra, guards in cases for k in range(3)]
        return cases

    def _count_bonus(self, side: str, name: str, modifier: Mapping[str, Any], target: str) -> bool:
        """+X/+X for each permanent a filter accepts ("for each Aura on the battlefield", "for
        each enchantment you control", `k * count`), on itself or on the creature it enchants:
        kept for `count_bonuses`. The count reads every player's permanents (`allPlayers`) or its
        controller's. The affected creature left out of the count (`excludeAffectedObject`) is
        not told apart: it counts only when it matches the filter itself."""
        read = _signed_count if target == "self" else _scaled_count
        parsed = [read(modifier.get(key)) for key in ("power", "toughness")]
        for i in (0, 1):
            if parsed[i] is None and parsed[1 - i] is not None and target == "self" and \
                    _is_zero(modifier.get(("power", "toughness")[i]) or {"kind": "integer", "value": 0}):
                parsed[i] = (0.0, parsed[1 - i][1])  # type: ignore[index]  # "+X/+0": the same count, none of it here
        counts = [count for _, count in (p for p in parsed if p is not None)]
        if any(p is None for p in parsed) or any(c != counts[0] for c in counts):
            return False
        count = counts[0]
        if target == "self" and parsed[1][0] < 0:  # type: ignore[index]
            self.own_shrinks.add((side, name))
        player = count.get("player") or {}
        if count.get("kind") in {"countOpponentCounters", "countPlayerCounters"}:
            # a player's poison counters: the count reads their place
            from .graph import other

            whose = side if player.get("kind") in {"controllerOf", "you"} else other(side)
            poisoned = other(whose) if count.get("kind") == "countOpponentCounters" else whose
            place = self.net.place(f"counted:{len(self.count_filters)}", "rule", None, conserved=False)
            self.count_filters[place] = ((), {"poison": poisoned})
            self.count_bonuses_of.append((place, target, side, name, parsed[0][0], parsed[1][0]))  # type: ignore[index]
            return True
        if count.get("allPlayers"):
            sides: tuple[str, ...] = tuple(self.net.players)
        elif not player or (player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") == "self"):
            sides = (side,)
        else:
            return False
        key = json.dumps([sides, count.get("where")], sort_keys=True)
        place = next((p for p, f in self.count_filters.items() if json.dumps([f[0], f[1]], sort_keys=True) == key),
                     None) or self.net.place(f"counted:{len(self.count_filters)}", "rule", None, conserved=False)
        self.count_filters[place] = (sides, count.get("where"))
        self.count_bonuses_of.append((place, target, side, name, parsed[0][0], parsed[1][0]))  # type: ignore[index]
        return True

    def _linear_bonus(self, side: str, name: str, modifier: Mapping[str, Any]) -> bool:
        """A creature's own +X/+Y where X and Y are multiples of amounts the net tracks (`_linear`: a
        life total, the cards in a zone): kept for `count_bonuses`, which brings the bonus along as
        the amount changes, up or down. False, and nothing kept, when one of them is not read, has a
        constant beside the amounts, or mixes amounts added and taken off (the net keeps the amount
        followed as tokens, never below 0)."""
        if (stepped := self._stepped(side, name, modifier)) is not None:
            return stepped
        found: list[tuple[float, list[tuple[float, str]]]] = []
        for key in ("power", "toughness"):
            form = self._linear(modifier.get(key) or {"kind": "integer", "value": 0}, side)
            if form is None or form[0] or len({c > 0 for c in form[1].values()}) > 1:
                return False
            sign = -1.0 if any(c < 0 for c in form[1].values()) else 1.0
            found.append((sign, [(abs(c) * unit, place) for amount, c in sorted(form[1].items())
                                 for unit, place in self._amount_terms(amount)]))
        power, toughness = found
        bonuses = [(power[1], power[0], toughness[0])] if power[1] == toughness[1] else \
            [(power[1], power[0], 0.0), (toughness[1], 0.0, toughness[0])]
        for terms, per_power, per_toughness in bonuses:
            if not terms:
                continue
            where = {"amount": terms}
            place = next((p for p, (_, f) in self.count_filters.items() if f == where), None) or \
                self.net.place(f"counted:{len(self.count_filters)}", "rule", None, conserved=False)
            self.count_filters[place] = ((), where)
            self.count_bonuses_of.append((place, "self", side, name, per_power, per_toughness))
            if per_toughness < 0:
                self.own_shrinks.add((side, name))
        return True

    def _stepped(self, side: str, name: str, modifier: Mapping[str, Any]) -> bool | None:
        """+X/+0 (or +0/+X) where X is k for each N of an amount ("+2/+0 for every seven cards in
        your graveyard": `k * (amount / N)`, rounded down): kept for `count_bonuses`, whose count
        is the whole groups of N. None for a bonus of another form."""
        parsed: list[tuple[float, list[tuple[float, str]], float] | None] = []
        for key in ("power", "toughness"):
            quantity = modifier.get(key) or {"kind": "integer", "value": 0}
            factor = 1.0
            if quantity.get("kind") == "multiply":
                sides = [quantity.get("left") or {}, quantity.get("right") or {}]
                number = next((s for s in sides if s.get("kind") == "integer"), None)
                if number is not None:
                    factor = _number(number.get("value"))
                    quantity = sides[1] if number is sides[0] else sides[0]
            if quantity.get("kind") == "divide" and quantity.get("round") == "down" and \
                    (quantity.get("right") or {}).get("kind") == "integer":
                per = _number((quantity.get("right") or {}).get("value"))
                form = self._linear(quantity.get("left"), side)
                if per >= 1 and form is not None and not form[0] and all(c > 0 for c in form[1].values()):
                    parsed.append((factor, [(c * unit, place) for amount, c in sorted(form[1].items())
                                            for unit, place in self._amount_terms(amount)], per))
                    continue
            parsed.append(None)
            if not _is_zero(quantity):
                return None
        read = next((p for p in parsed if p is not None), None)
        if read is None or any(p is not None and p[1:] != read[1:] for p in parsed):
            return None
        where = {"amount": read[1], "per": read[2]}
        place = next((p for p, (_, f) in self.count_filters.items() if f == where), None) or \
            self.net.place(f"counted:{len(self.count_filters)}", "rule", None, conserved=False)
        self.count_filters[place] = ((), where)
        power, toughness = (p[0] if p is not None else 0.0 for p in parsed)
        self.count_bonuses_of.append((place, "self", side, name, power, toughness))
        return True

    def _linear(self, quantity: Any, side: str) -> Linear | None:
        """An IR quantity as a constant plus multiples of amounts, each `<amount>:<player>` (`life`, or
        `hand`, `gy`, `lib` for the cards there); None when it is not of that form."""
        from .graph import other

        if not isinstance(quantity, Mapping):
            return None
        kind = quantity.get("kind")
        if kind == "integer":
            return _number(quantity.get("value")), {}
        if kind == "negate":
            return _combined((0.0, {}), self._linear(quantity.get("operand"), side), -1.0)
        if kind in {"add", "subtract"}:
            return _combined(self._linear(quantity.get("left"), side), self._linear(quantity.get("right"), side),
                             1.0 if kind == "add" else -1.0)
        if kind == "multiply":
            left, right = self._linear(quantity.get("left"), side), self._linear(quantity.get("right"), side)
            if left is None or right is None or left[1] and right[1]:
                return None
            (factor, _), form = (right, left) if left[1] else (left, right)
            return _combined((0.0, {}), form, factor)
        zone = quantity.get("zone") or {}
        player = quantity.get("player") or zone.get("player") or {}
        own = player.get("kind") in {"you", "abilityController"} or \
            player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") == "self"
        if (types := self.graveyard_types_of(quantity, side)) is not None:
            return 0.0, {types: 1.0}
        if kind == "lifeTotal" and (own or player.get("kind") in {"opponent", "opponentsOf"}):
            return 0.0, {f"life:{side if own else other(side)}": 1.0}
        short = {"hand": "hand", "graveyard": "gy", "library": "lib"}.get(str(zone.get("kind")))
        if kind == "countCards" and own and short is not None and not quantity.get("where") and \
                not quantity.get("allPlayers"):
            return 0.0, {f"{short}:{side}": 1.0}
        return None

    @staticmethod
    def _amount_terms(amount: str) -> list[tuple[float, str]]:
        """The places an amount of `_linear` is the sum of."""
        what, _, player = amount.partition(":")
        if what != "life":
            return [(1.0, amount)]
        return [(1.0, f"startLife:{player}"), (1.0, f"lifeGained:{player}"), (-1.0, f"lifeLost:{player}")]

    def count_bonuses(self) -> None:
        """The bonus a count static gives follows its count: `counted:i` holds the count the
        bonuses were brought to, and an urgent move brings them one step up or down while it
        differs from the permanents the filter accepts on the battlefield (the kinds' zones for a
        creature card). A creature's own count static adds to its kind's `boost` and `tough`
        (kept while none is out, so one that enters has it); an Aura's adds per Aura on the kinds
        it enchants (`enchants`), and its cast gives the count at once (`attach_variants`)."""
        for place, (sides, where) in sorted(self.count_filters.items()):
            terms: list[tuple[float, str, bool]] = []
            if isinstance(where, Mapping) and set(where) == {"poison"}:
                terms.append((1.0, f"poison:{where['poison']}", False))
            per = 1.0
            if isinstance(where, Mapping) and "amount" in where:
                terms += [(unit, amount, False) for unit, amount in where["amount"]]  # (`_linear_bonus`)
                per = float(where.get("per") or 1.0)  # the whole groups of `per` (`_stepped`)
            for q in sides:
                terms += self.permanent_terms(q, where)
            self.net.counted[place] = Lin(0.0, tuple(terms))
            if per > 1.0:
                self.net.counted_per[place] = per
            unit: list[tuple[str, Lin]] = []
            for counted, target, side, name, power, toughness in self.count_bonuses_of:
                if counted != place:
                    continue
                if target == "self":
                    for (q, kind), info in sorted(self.net.kinds.items()):
                        if q == side and str(info.get("card") or kind) == name and not info.get("parents"):
                            unit += [(f"boost:{q}:{kind}", carried_const(power)), (f"tough:{q}:{kind}", carried_const(toughness))]
                            self.net.count_unborn += [(place, f"{q}:{kind}", f"boost:{q}:{kind}", power),
                                                      (place, f"{q}:{kind}", f"tough:{q}:{kind}", toughness)]
                    continue
                for enchants in sorted(p for p in self.net.places if p.startswith(f"enchants:{side}:{name}:")):
                    q, kind = enchants.split(":", 4)[3:]
                    unit += [(f"boost:{q}:{kind}", Lin(0.0, ((power, enchants, False),), floor=-1e9)),
                             (f"tough:{q}:{kind}", Lin(0.0, ((toughness, enchants, False),), floor=-1e9))]
            if not unit or not terms:
                continue
            down: list[tuple[str, Expr]] = [(p, Lin(-w.const, tuple((-c, x, h) for c, x, h in w.terms), floor=-1e9))
                                            for p, w in unit]
            card = next(n for c, _, _, n, _, _ in self.count_bonuses_of if c == place)
            if per > 1.0:
                # c is the whole groups when c * per <= amount < (c + 1) * per; the amounts are whole
                terms = [(unit / per, amount, h) for unit, amount, h in terms]
            up = Guard(place, "<=", Lin(-1.0 + (1e-6 if per > 1.0 else 0.0), tuple(terms), floor=-1e9))
            down_from = Lin(1.0 if per == 1.0 else 1.0 / per - 1e-6, tuple(terms))
            self.net.add(Transition(f"{place}:up", "count", None, card, f"{card}'s count goes up", urgent=True,
                                    guards=[up],
                                    outputs=[(place, const(1)), *[(p, w) for p, w in unit]]))
            self.net.add(Transition(f"{place}:down", "count", None, card, f"{card}'s count goes down", urgent=True,
                                    guards=[Guard(place, ">=", down_from)],
                                    inputs=[(place, const(1))], outputs=down))

    def _filtered_anthem(self, side: str, name: str, modifier: Mapping[str, Any]) -> list[tuple[str, Expr]] | None:
        """+X/+Y to the creatures of its controller that a filter accepts ("other Vampires you
        control get +1/+1"): the lasting bonus of each creature kind of that side the filter
        accepts, the source's own kind left out for "other" (CR 613.4c). None (the side-wide
        anthem) when the modifier has no filter or reaches another player's creatures."""
        objects = modifier.get("objects") or {}
        where, another = objects.get("where"), bool(objects.get("excludeSource"))
        controller = objects.get("controller") or {}
        if objects.get("kind") != "permanents" or not (where or another) or \
                controller.get("kind") != "controllerOf" or (controller.get("object") or {}).get("kind") != "self":
            return None
        values = [modifier.get(key) or {} for key in ("power", "toughness")]
        if any(not isinstance(v, Mapping) or v.get("kind") != "integer" for v in values):
            return None
        power, toughness = (_number(v.get("value")) for v in values)
        # "creatures you control get +X/+Y": every creature of the side, an unlisted card or token
        # included (`UNKNOWN_KINDS`: a token made this turn), whatever its card
        every = not another and where == {"kind": "cardTypeContains", "value": "Creature"}
        accepted: dict[str, Mapping[str, Any]] = {}
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definition_of(q, kind, info)
            if q == side and every and kind in UNKNOWN_KINDS:
                accepted[kind] = info
                continue
            if q != side or kind in UNKNOWN_KINDS or definition is None or another and info.get("card") == name or \
                    where and not self.kind_accepts(definition, info, where):
                continue
            accepted[kind] = info
        arcs: list[tuple[str, Expr]] = []
        for kind, kept in accepted.items():
            if any(parent in accepted for parent in lineage(kind, kept)[1:]):
                continue  # a derived kind reads its parents' lasting bonus (`power_of`): not twice
            arcs += [(place, carried_const(amount)) for place, amount in
                     ((f"boost:{side}:{kind}", power), (f"tough:{side}:{kind}", toughness)) if amount]
        own = self.definitions.get(side, {}).get(name)
        if another and (side, name) in self.net.kinds and own is not None and \
                (not where or self.kind_accepts(own, self.net.kinds[(side, name)], where)):
            # "other ... you control": each copy gives the others; one entering gets it from a copy
            # already there (read before it enters), and `anthems_leave` takes it back
            zones = tuple(f"{zone}:{side}:{name}" for zone in BATTLEFIELD_ZONES)
            self.anthem_others.append((side, name, power, toughness, zones))
            arcs += [(place, Least(const(amount), Lin(0.0, tuple((amount, z, False) for z in zones))))
                     for place, amount in ((f"boost:{side}:{name}", power), (f"tough:{side}:{name}", toughness))
                     if amount > 0]
        return arcs

    def activation_gates(self) -> None:
        """An ability's `activationCondition` (CR 602.5b) guards every activation of it, a mana ability's too. The
        condition is read as the conjunction of its `and` operands; each one the net can read
        becomes a guard, any other is counted unread and left open:
        - "only if you control N permanents a filter accepts" (`compare` of `countPermanents` with
          a number): the count, read on the battlefield places of the cards and creature kinds the
          filter accepts (a kind derived by a grant or an Aura with the keywords it gained);
        - a timing window ("only during your turn", "only before attackers are declared":
          `duringControllerTurn`, `notYourTurn`, `duringControllerMainPhase`, `duringSteps`, and
          `and` / `or` / `not` of them): the phase token in one of the steps it admits;
        - `sorceryTiming`: the controller's sorcery window;
        - what `condition_read` reads.
        Run once every kind is registered."""
        for side, name, index, condition in self.activation_conditions:
            guards: list[Guard] = []
            for part in _conjuncts(condition):
                guard = self._activation_gate(side, name, index, part)
                read = [guard] if guard is not None else (self.condition_read(part, side, name, index) or (None,))[0]
                if read is None:
                    self.net.unclassified[f"activationCondition:{part.get('kind')}"] += 1
                else:
                    guards += read
            if not guards:
                continue
            # the untargeted moves too: the activations with a target are held on the stack from them (`held_targets`)
            for t in (*self.net.transitions.values(), *self.target_bases.values()):
                if t.kind in {"activate", "mana"} and t.side == side and t.provenance.get("card") == name and \
                        t.provenance.get("ability") == index:
                    t.guards = [*t.guards, *guards]

    def _activation_gate(self, side: str, name: str, index: int, condition: Mapping[str, Any]) -> Guard | None:
        """The guard of one conjunct of an `activationCondition`, or None when the net cannot read it."""
        if condition.get("kind") == "sorceryTiming":
            self.net.families["activationCondition:sorceryTiming"] += 1
            return Guard(sorcery_window(side), ">=", const(1))
        window = self._timing_window(side, condition)
        if window is not None:
            self.net.families["activationCondition:window"] += 1
            phases = sorted(phase_place(p, step) for p, step in window if phase_place(p, step) in self.net.places)
            if not phases:
                return Guard(self.net.place(f"never:{side}:{name}:{index}", "rule", side), ">=", const(1))
            # one phase token runs through the turns: it lies in one of the admitted steps
            return Guard(phases[0], ">=", Lin(1.0, tuple((-1.0, p, False) for p in phases[1:]), floor=0.0))
        return self._count_gate(side, name, index, condition)

    def _timing_window(self, side: str, condition: Mapping[str, Any]) -> set[tuple[str, str]] | None:
        """The (active player, step) pairs a timing condition admits, as the Engine reads it
        (`duringSteps` names its steps; the end of combat step is not one it offers), or None when
        the condition is not only about the turn and the step."""
        from .graph import other

        players = tuple(self.net.players)
        kind = condition.get("kind")
        if kind == "duringControllerTurn":
            who = (condition.get("player") or {}).get("kind")
            if who not in {None, "controller", "controllerOf", "you"}:
                return None
            return {(side, step) for step in STEPS}
        if kind == "notYourTurn":
            return {(other(side), step) for step in STEPS}
        if kind == "duringControllerMainPhase":
            return {(side, step) for step in SORCERY_STEPS}
        if kind == "duringSteps":
            named = [str(step) for step in condition.get("steps") or []]
            steps = {ENGINE_STEPS[step] for step in named if step in ENGINE_STEPS and step not in UNOFFERED_STEPS}
            for step in named:
                if step not in ENGINE_STEPS and step not in UNOFFERED_STEPS:
                    self.net.unclassified[f"activationCondition:duringSteps:{step}"] += 1
            return {(p, step) for p in players for step in steps}
        if kind == "not":
            inner = condition.get("operand")
            window = self._timing_window(side, inner) if isinstance(inner, Mapping) else None
            return None if window is None else {(p, step) for p in players for step in STEPS} - window
        if kind in {"and", "or"}:
            windows: list[set[tuple[str, str]]] = []
            for operand in condition.get("operands") or []:
                window = self._timing_window(side, operand) if isinstance(operand, Mapping) else None
                if window is None:
                    return None
                windows.append(window)
            if not windows:
                return None
            return set.intersection(*windows) if kind == "and" else set.union(*windows)
        return None

    def _count_gate(self, side: str, name: str, index: int, condition: Mapping[str, Any]) -> Guard | None:
        """"Activate only if you control N permanents a filter accepts"."""
        from .graph import other

        left, right = condition.get("left") or {}, condition.get("right") or {}
        op = condition.get("operator")
        if condition.get("kind") != "compare" or left.get("kind") != "countPermanents" or \
                right.get("kind") != "integer" or op not in {">=", ">"}:
            return None
        need = _number(right.get("value")) + (1.0 if op == ">" else 0.0)
        who = (left.get("player") or {}).get("kind")
        q = other(side) if who in {"opponentsOf", "opponent"} else side
        where = left.get("where")
        terms: list[tuple[float, str, bool]] = []
        for place in sorted(self.net.places):
            zone, _, rest = place.partition(":")
            owner, _, kind = rest.partition(":")
            if zone not in BATTLEFIELD_ZONES or owner != q or not kind:
                continue
            info = self.net.kinds.get((q, kind))
            card = str((info or {}).get("card") or kind)
            definition = self.definitions.get(q, {}).get(card)
            if definition is None or (left.get("excludeSource") and card == name and q == side):
                continue
            if (self.kind_accepts(definition, info, where) if info is not None
                    else where is None or self._matches(definition, where)):
                terms.append((1.0, place, False))
        self.net.families["activationCondition:count"] += 1
        if terms:
            first, rest_terms = terms[0][1], tuple((-c, p, h) for c, p, h in terms[1:])
            return Guard(first, ">=", Lin(need, rest_terms, floor=0.0))
        return Guard(self.net.place(f"never:{side}:{name}:{index}", "rule", side), ">=", const(1))

    def attached_activation_prohibitions(self) -> None:
        """An Aura's "enchanted creature's activated abilities can't be activated" (CR 602.5):
        each activation (mana abilities included) whose source is a creature kind the Aura may
        enchant waits while the Aura is on more creatures of the kind than the zone the ability is
        activated from holds besides one: `enchants:side:Aura:q:kind <= <source zone> - 1`. Which
        creature of a kind wears it is not told apart, so the enchanted ones are counted in that
        zone. Activations of every other permanent are left alone. Run once every activation and
        `enchants:` place is built."""
        if not self.attached_prohibitions:
            return
        for t in self.net.transitions.values():
            if t.kind not in {"activate", "mana"} or t.side is None or t.card is None or t.id.startswith("equip:"):
                continue
            q = str(t.side)
            kind = str(t.provenance.get("grantedTo") or t.provenance.get("sourceKind") or t.card)
            places = [f"enchants:{side}:{aura}:{q}:{kind}" for side, aura in self.attached_prohibitions]
            places = [p for p in places if p in self.net.places]
            if not places:
                continue
            own = [f"{zone}:{q}:{kind}" for zone in BATTLEFIELD_ZONES]
            source = next((p for p, w in (*t.inputs, *t.reads) if p in own and (w.constant() or 0) > 0), None)
            terms = ((1.0, source, False),) if source else tuple((1.0, p, False) for p in own)
            for place in places:
                t.guards.append(Guard(place, "<=", Lin(-1.0, terms), "prohibition"))

    def power_block_restrictions(self) -> None:
        """A creature that creatures with less power can't block (`smaller_cant_block`): each
        block of it by a kind is guarded on that kind's power reaching the attacker's, as the
        blockers' end-of-turn bonus: `boostEot:blocker >= power(attacker) - (power(blocker) less it)`."""
        if not self.smaller_cant_block:
            return
        for t in self.net.transitions.values():
            if t.kind != "block" or not t.id.startswith("block:"):
                continue
            p, a = t.id.split(":")[1:3]
            info = self.net.kinds.get((p, a))
            if info is None or (p, str(info.get("card"))) not in self.smaller_cant_block:
                continue
            q = str(t.side)
            attacker = power_of(p, a, info)
            for place, _ in t.inputs:
                zone, owner, b = (place.split(":", 2) + ["", ""])[:3]
                binfo = self.net.kinds.get((owner, b)) if zone == "bf" and owner == q else None
                if binfo is None:
                    continue
                blocker = power_of(q, b, binfo)
                own = f"boostEot:{q}:{b}"
                rhs = Lin(attacker.const - blocker.const,
                          (*attacker.terms, *((-c, pl, h) for c, pl, h in blocker.terms if pl != own)), floor=-1e9)
                t.guards.append(Guard(own, ">=", rhs))

    def attack_restrictions(self) -> None:
        """What keeps a creature from attacking, or makes it cost (CR 508.1c, 508.1h): a "can't
        attack" static blocks each attack whose creature its filter accepts while its source stays
        (`prohibit:attack:` > 0); an attack tax is a generic cost on each attack, per copy of its
        source on the battlefield. Run once the control net has the attacks."""
        from .graph import other

        for t in self.net.transitions.values():
            if t.kind != "attack" or t.side is None:
                continue
            side, kind = str(t.side), t.id.split(":", 2)[2]
            info = self.net.kinds.get((side, kind))
            if info is None:
                continue
            definition = next((self.definitions.get(q, {}).get(str(name)) for q in (side, other(side))
                               for name in (info.get("base") or kind, info.get("card") or kind)
                               if self.definitions.get(q, {}).get(str(name)) is not None), None)
            for place in self.prohibited.get(f"attack:{side}", []):
                where = self.attack_filters.get(place)
                if where and not (definition is not None and self.kind_accepts(definition, info, where)):
                    continue
                t.guards.append(Guard(place, "<=", const(0), "prohibition"))
            terms = tuple((k, source, False) for k, source in self.attack_taxes.get(side, []))
            if terms:
                t.generic = (side, Lin(0.0, terms, floor=0.0))

    def _life_gain_plus(self, side: str, name: str, modifier: Mapping[str, Any]) -> bool:
        """"If <player> would gain life, they gain that much plus N instead" (a `replaceLifeGain`
        whose quantity adds an integer to the event's): recorded for `life_gain_bonuses`."""
        from .graph import other

        quantity = modifier.get("quantity") or {}
        left, right = quantity.get("left") or {}, quantity.get("right") or {}
        if quantity.get("kind") != "add" or left.get("kind") != "eventQuantity" or right.get("kind") != "integer":
            return False
        who = ((modifier.get("event") or {}).get("player") or {}).get("kind")
        players = [side] if who in {"controllerOf", "you"} else [other(side)] if who in {"opponentsOf", "opponent"} \
            else [] if who else [side, other(side)]
        for q in players:
            self.life_gain_plus.append((q, side, name, _number(right.get("value"))))
        return bool(players)

    def life_gain_bonuses(self) -> None:
        """Each life gain of a player grows by N per copy of a "that much plus N" card on the
        battlefield (CR 614.1a): a move that gains life (a constant or a count that may be 0, only
        when it is not) gains that much more. Run before `player_signals`, which reads the gain."""
        for q, side, name, plus in self.life_gain_plus:
            copies = Lin(0.0, tuple((plus, f"{zone}:{side}:{name}", False) for zone in ("bf", "tapped")))
            place = f"lifeGained:{q}"
            for t in self.net.transitions.values():
                gained = [w for p, w in t.outputs if p == place and w.constant() != 0]
                if not gained:
                    continue
                w = gained[0]
                if w.constant() is not None:
                    t.outputs.append((place, copies))
                elif isinstance(w, Lin):  # the bonus only when the gain is not 0
                    some = Lin(w.const * 1e6, tuple((c * 1e6, p, h) for c, p, h in w.terms))
                    t.outputs.append((place, Least(copies, some)))

    def anthems_leave(self) -> None:
        """A permanent whose static gives other creatures a lasting +X/+Y (`presence` on their
        kinds' `boost` and `tough`) takes it back as it leaves the battlefield (CR 611.3a); the
        +X/+Y its other copies got from it, only when one of them stays (read before it leaves).
        A counter replacement's "plus N" (`ctrPlus`) and a token multiplier (`tokenTimes`) go with
        their source the same way."""
        others = {(side, card): (power, toughness, zones) for side, card, power, toughness, zones in self.anthem_others}
        for t in list(self.net.transitions.values()):
            for side, kind, _ in self._leaving(t):
                card = str((self.net.kinds.get((side, kind)) or {}).get("card") or kind)
                own = others.get((side, card))
                for place, weight in self.net.cards.get(f"{side}:{card}", {}).get("presence", []):
                    if place.startswith(("ctrPlus:", TOKEN_TIMES, *STATIC_FLAGS, *LEAVING)) and weight.constant():
                        t.inputs.append((place, Least(weight, tokens(place))))
                        continue
                    if place.split(":", 1)[0] not in ("boost", "tough", "anthem") or \
                            own is not None and place in (f"boost:{side}:{card}", f"tough:{side}:{card}"):
                        continue
                    amount = weight.constant()
                    if amount:
                        t.outputs.append((place, carried_const(-amount)))
                if own is None:
                    continue
                power, toughness, zones = own
                for place, amount in ((f"boost:{side}:{card}", power), (f"tough:{side}:{card}", toughness)):
                    if amount > 0:
                        # -X when a copy stays: max(-X, X - X * copies there before it leaves)
                        t.outputs.append((place, Lin(amount, tuple((-amount, z, False) for z in zones), floor=-amount)))

    def suppressions_leave(self) -> None:
        """A static's prohibition holds while its source is on the battlefield (CR 611.3a): a
        trigger suppression and "players can't gain life" (`prohibit:trigger:`, `prohibit:gainLife:`)
        lose the source's token on every move that takes it off the battlefield (`_leaving`),
        whatever took it away."""
        sources: dict[tuple[str, str], list[str]] = defaultdict(list)
        for scope, places in self.prohibited.items():
            if scope.split(":")[0] not in {"trigger", "gainLife"}:
                continue
            for place in places:
                _, _, _, card = place.split(":", 3)
                for side in self.net.players:
                    if any(p == place for p, _ in self.net.cards.get(f"{side}:{card}", {}).get("presence", [])):
                        sources[(side, card)].append(place)
        if not sources:
            return
        for t in list(self.net.transitions.values()):
            for side, kind, _ in self._leaving(t):
                card = str((self.net.kinds.get((side, kind)) or {}).get("card") or kind)
                for place in sources.get((side, card), []):
                    if not any(p == place for p, _ in t.outputs):
                        t.outputs.append((place, Lin(0.0, ((-1.0, place, False),), floor=-1.0)))

    def life_gain_prohibited(self) -> None:
        """"Players can't gain life" (`prohibitPlayerAction` of `gainLife`, CR 119.7): while it is
        there, no move gains its player life (lifelink, gain effects) nor signals that they did."""
        for side in self.net.players:
            places = self.prohibited.get(f"gainLife:{side}", [])
            if not places:
                continue
            gate = Lin(BIG_GUARD, tuple((-BIG_GUARD, p, False) for p in places))  # 0 once one is there
            signalled = {place for place, _, _ in self.listeners.get(f"lifeGained:{side}", [])}
            for t in self.net.transitions.values():
                if not any(p == f"lifeGained:{side}" for p, _ in t.outputs):
                    continue
                t.outputs = [(p, Least(w, gate)) if p == f"lifeGained:{side}" or p.split("@")[0] in signalled else (p, w)
                             for p, w in t.outputs]
