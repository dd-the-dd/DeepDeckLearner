"""Locks: lines that do not kill but stop the other deck's plan, read from the Rule IR.

A *lock piece* is a static modifier of a permanent that takes resources away from the other player:

- `prohibitActivation` of activated abilities of sources matching a filter (Null Rod, Collector Ouphe,
  Stony Silence: artifacts). Mana abilities stop too unless the filter exempts them (Pithing Needle).
- `addCardType` on every permanent (Mycosynth Lattice): with an artifact prohibition, every land is an
  artifact whose mana ability can't be activated.
- `setLandSubtype` on lands (Blood Moon): nonbasic lands are Mountains, they tap for R and lose their
  other abilities (fetches, Dark Depths, Field of the Dead, Thespian's Stage, Wasteland).
- `minimumCastingMana` (Trinisphere) and `additionalCastingCost` (Thorn of Amethyst): taxes.

A *lock line* is the opponent assembling a set of pieces (one piece, or a type change plus the prohibition
it extends), with the exact odds of any line (`LineModel`). Against a given deck it is applied to that
deck's resources (`locked_view`): mana units and pieces whose abilities stop, costs taxed. My *outs* are
LINES searched with the lock in place (the same A* search over the locked decklist, `LineSearch(deck=...)`),
plus *answer lines*: a card of mine that removes a lock piece (`cuts.answers_of` + `feasible`) and is still
usable under the lock (Otawara's channel works from hand under Blood Moon, paid by a basic Island's blue).
Creatures already deployed keep attacking (combat is not an activated ability). When no out kills by the
horizon in a sample, the lock is the opponent's win on the turn it is assembled.

A free-casting engine (Aluren: cast creatures without paying their mana cost, a static permission) with no
answer of mine in time is counted the same way: a win on its assembly turn (`engine_lines`).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from .cast_profile import parse_cost
from .cuts import _walk, answers_of, feasible, targets_of
from .line_odds import (
    Alternative,
    Cost,
    DeckView,
    Group,
    LineModel,
    add_costs,
    cost_key,
    cost_total,
    exact_curve,
)

if TYPE_CHECKING:
    from .lines import FoundLine, LineSearch
    from .matchup_report import Side

LAND_MANA = {"Plains": "W", "Island": "U", "Swamp": "B", "Mountain": "R", "Forest": "G"}
CAST_ROLES_SKIPPED = {"inHand", "pitch", "land", "supportLand", "copy"}
ABILITY_ROLES = {"land", "copy"}
"""Roles whose card works through its own abilities in play (Dark Depths, Thespian's Stage, Field of the Dead)."""
HURTS = 0.5
"""A lock line is reported against a deck when, assembled from turn 1, it removes half of its lethal odds."""


@dataclass(frozen=True)
class LockEffect:
    card: str
    kind: str
    """prohibit, typeChange, landSubtype, minimumCost or extraCost."""
    where: Any = None
    """prohibit: the source filter; typeChange/landSubtype/extraCost: the affected objects' filter."""
    value: Any = None
    """typeChange: the type; landSubtype: the subtype; minimumCost: the total; extraCost: the cost."""
    exempt_mana: bool = False

    def signature(self) -> str:
        return json.dumps([self.kind, self.where, self.value, self.exempt_mana], sort_keys=True, default=str)


def lock_effects(card: Mapping[str, Any]) -> list[LockEffect]:
    """The lock modifiers of a card's static abilities (while it is on the battlefield)."""
    name = str(card["name"])
    out: list[LockEffect] = []
    for rule in card.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility":
            continue
        for modifier in rule.get("modifiers") or []:
            if not isinstance(modifier, Mapping):
                continue
            kind = modifier.get("kind")
            if kind == "prohibitActivation":
                abilities = modifier.get("abilities") or {}
                source = abilities.get("sourceWhere")
                if abilities.get("kind") != "activatedAbilities" or "storedDecision" in json.dumps(source):
                    continue  # a chosen name (Pithing Needle) is not a class of permanents
                exempt = "isManaAbility" in json.dumps(abilities.get("where"))
                out.append(LockEffect(name, "prohibit", source, None, exempt))
            elif kind == "addCardType" and (modifier.get("objects") or {}).get("kind") == "permanents":
                out.append(LockEffect(name, "typeChange", (modifier.get("objects") or {}).get("where"),
                                      str(modifier.get("cardType"))))
            elif kind == "setLandSubtype":
                out.append(LockEffect(name, "landSubtype", (modifier.get("objects") or {}).get("where"),
                                      str(modifier.get("subtype"))))
            elif kind == "minimumCastingMana":
                amount = (modifier.get("amount") or {}).get("value")
                if isinstance(amount, int):
                    out.append(LockEffect(name, "minimumCost", modifier.get("where"), amount))
            elif kind == "additionalCastingCost" and (modifier.get("cost") or {}).get("kind") == "payMana":
                cost = cost_key(parse_cost((modifier.get("cost") or {}).get("manaCost")))
                out.append(LockEffect(name, "extraCost", modifier.get("where"), cost))
    return out


# -- what a set of effects does to a deck ---------------------------------------------------------------


def _types(card: Mapping[str, Any]) -> set[str]:
    head = str(card.get("typeLine") or "").split("—")[0]
    return set(head.split())


def _subtypes(card: Mapping[str, Any]) -> set[str]:
    _, _, tail = str(card.get("typeLine") or "").partition("—")
    return set(tail.split())


def _matches(where: Any, card: Mapping[str, Any], types: set[str]) -> bool:
    """A card filter against a permanent with these (possibly changed) types."""
    if not isinstance(where, Mapping):
        return True
    kind = where.get("kind")
    if kind == "and":
        return all(_matches(w, card, types) for w in where.get("operands") or [])
    if kind == "or":
        return any(_matches(w, card, types) for w in where.get("operands") or [])
    if kind == "not":
        return not _matches(where.get("operand"), card, types)
    if kind == "cardTypeContains":
        return str(where.get("value")) in types
    if kind == "typeLineContains":
        return str(where.get("value")) in str(card.get("typeLine") or "") or str(where.get("value")) in types
    if kind == "subtypeContains":
        return str(where.get("value")) in _subtypes(card)
    return True


@dataclass
class LockedDeck:
    """A deck under a lock: its mana view, the cards whose abilities stop, and the spell taxes."""

    deck: DeckView
    dead: set[str] = field(default_factory=set)
    """Permanents whose activated abilities (or all abilities, Blood Moon) stop."""
    mana_dead: set[str] = field(default_factory=set)
    """Mana sources that stop."""
    minimum: int = 0
    extra: list[tuple[Any, Cost]] = field(default_factory=list)
    words: list[str] = field(default_factory=list)

    def tax(self, card: Mapping[str, Any], cost: Cost) -> Cost:
        """A spell's cost under the lock."""
        out = cost
        for where, extra in self.extra:
            if _matches(where, card, _types(card)):
                out = add_costs([out, extra])
        if self.minimum and cost_total(out) < self.minimum:
            out = (out[0] + self.minimum - cost_total(out), out[1])
        return out


def _hand_mana(card: Mapping[str, Any]) -> bool:
    """Its mana ability is used from hand (Simian Spirit Guide): no permanent, nothing to prohibit."""
    return any(isinstance(r, Mapping) and r.get("kind") == "manaAbility" and r.get("activationZone") == "hand"
               for r in card.get("rules") or [])


def _activates(card: Mapping[str, Any], makes_mana: bool, *, mana: bool) -> bool:
    """It has an activated ability on the battlefield that the prohibition stops (its mana ability with `mana`)."""
    every = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]
    if not every:
        return mana and makes_mana  # not read: assume its mana is an ability of the permanent
    rules = [r for r in every if r.get("activationZone") != "hand"]
    kinds = {r.get("kind") for r in rules}
    return "activatedAbility" in kinds or (mana and "manaAbility" in kinds)


def locked_view(search: LineSearch, effects: Sequence[LockEffect]) -> LockedDeck:
    """`search`'s deck with the opponent's lock effects applied to it."""
    deck = search.deck
    definitions = search.definitions
    lands = dict(deck.lands)
    oneshot = dict(deck.oneshot)
    out = LockedDeck(deck)
    added = {e.value for e in effects if e.kind == "typeChange" and e.where is None}
    for name, info in search.cards.items():
        card = {**info, **(definitions.get(name) or {})}
        permanent = bool((info.get("profile") or {}).get("permanent"))
        if not permanent:
            continue
        types = _types(card) | added
        for effect in effects:
            if effect.kind == "prohibit" and _matches(effect.where, card, types):
                if _activates(card, name in lands or name in oneshot, mana=not effect.exempt_mana):
                    out.dead.add(name)
                if not effect.exempt_mana:
                    if name in lands:
                        lands[name] = ()
                        out.mana_dead.add(name)
                    if name in oneshot and not _hand_mana(card):
                        oneshot.pop(name)
                        out.mana_dead.add(name)
            elif effect.kind == "landSubtype" and info["profile"].get("isLand") and _matches(effect.where, card, types):
                out.dead.add(name)
                lands[name] = (LAND_MANA.get(str(effect.value), "C"),)
                out.mana_dead.add(name)
    for effect in effects:
        if effect.kind == "minimumCost":
            out.minimum = max(out.minimum, int(effect.value))
        elif effect.kind == "extraCost":
            out.extra.append((effect.where, effect.value))
    out.deck = replace(deck, lands=lands, oneshot=oneshot)
    out.words = _words(search, effects, out)
    return out


def _words(search: LineSearch, effects: Sequence[LockEffect], locked: LockedDeck) -> list[str]:
    deck = search.deck
    land_names = [n for n in deck.lands]
    land_copies = sum(deck.copies[n] for n in land_names)
    stopped = [n for n in land_names if n in locked.mana_dead and not locked.deck.lands.get(n)]
    changed = [n for n in land_names if n in locked.mana_dead and locked.deck.lands.get(n)]
    words = []
    if stopped:
        copies = sum(deck.copies[n] for n in stopped)
        words.append("your lands stop producing mana" if copies == land_copies
                     else f"{copies} of your {land_copies} lands stop producing mana")
    if changed:
        copies = sum(deck.copies[n] for n in changed)
        units = sorted({u for n in changed for u in locked.deck.lands[n]})
        words.append(f"{copies} of your {land_copies} lands only make {{{'}{'.join(units)}}} and lose their other abilities")
    other = sorted(n for n in locked.dead if n not in deck.lands)
    if other:
        words.append(f"{', '.join(other[:4])}{'…' if len(other) > 4 else ''}: abilities stop")
    if locked.minimum:
        words.append(f"your spells cost at least {locked.minimum}")
    if locked.extra:
        words.append("your " + " and ".join(f"spells cost {{{cost_total(c)}}} more" for _, c in locked.extra))
    return words


# -- the lock lines of a deck -------------------------------------------------------------------------------


def lock_lines(search: LineSearch, compiled: Sequence[Mapping[str, Any]]) -> list[FoundLine]:
    """The deck's lock lines: each piece class alone, and a type change with the prohibition it extends."""
    from .lines import FoundLine

    pieces: dict[str, list[LockEffect]] = {}
    seen: set[str] = set()
    for card in compiled:
        name = str(card.get("name"))
        if card.get("isSideboard") or name in seen or name not in search.cards:
            continue
        seen.add(name)
        effects = lock_effects(card)
        if effects and (search.cards[name].get("profile") or {}).get("permanent"):
            pieces[name] = effects
    classes: dict[str, list[str]] = {}
    for name, effects in pieces.items():
        classes.setdefault("|".join(sorted(e.signature() for e in effects)), []).append(name)
    combos: list[tuple[list[str], ...]] = []
    by_class = dict(classes)
    for names in by_class.values():
        kinds = {e.kind for e in pieces[names[0]]}
        if kinds != {"typeChange"}:
            combos.append((names,))
    for key, names in by_class.items():
        changes = [e for e in pieces[names[0]] if e.kind == "typeChange"]
        if not changes:
            continue
        for other_key, others in by_class.items():
            if other_key == key:
                continue
            if any(e.kind == "prohibit" and str(c.value) in json.dumps(e.where) for c in changes for e in pieces[others[0]]):
                combos.append((names, others))
    lines = []
    for combo in combos:
        groups = tuple(
            Group("lockPiece", " / ".join(names),
                  tuple(Alternative(n, search.cost(n)) for n in sorted(names)),
                  land=bool(search.cards[names[0]]["profile"].get("isLand")))
            for names in combo)
        model = LineModel(groups, search.deck, search.horizon)
        curve = exact_curve(model, search.horizon, on_the_play=search.on_the_play)
        lock = tuple(e for names in combo for e in pieces[names[0]])
        line = FoundLine(tuple(names[0] for names in combo), "lock", groups, 0.0, curve, "exact", model)
        line.notes = ["Lock: " + "; ".join(sorted({_effect_text(e) for e in lock}))]
        line.lock = lock
        lines.append(line)
    return lines


def _effect_text(effect: LockEffect) -> str:
    if effect.kind == "prohibit":
        what = " ".join(str(v).lower() + "s" for v in _values(effect.where)) or "permanents"
        return f"{effect.card}: activated abilities of {what} can't be activated" + (
            " (mana abilities still work)" if effect.exempt_mana else "")
    if effect.kind == "typeChange":
        return f"{effect.card}: every permanent is also an {str(effect.value).lower()}"
    if effect.kind == "landSubtype":
        return f"{effect.card}: nonbasic lands are {effect.value}s"
    if effect.kind == "minimumCost":
        return f"{effect.card}: spells cost at least {effect.value}"
    return f"{effect.card}: spells cost more"


def _values(where: Any) -> list[str]:
    return [str(n.get("value")) for n in _walk(where) if n.get("kind") == "cardTypeContains"]


# -- a lock against my deck ------------------------------------------------------------------------------------


@dataclass
class LockPlan:
    """One of their lock lines applied to my deck: my lines and answers under it."""

    index: int
    """Its index in their lines."""
    label: str
    locked: LockedDeck
    lines: list[FoundLine]
    """My lines searched with the lock in place (deployable under it)."""
    clock: Any
    """`lethal.Clock` over those lines."""
    answers: list[tuple[str, LineModel, list[float]]]
    """(my card, its answer line under the lock, its exact curve)."""
    hurt: float = 0.0
    """Share of my lethal odds by the horizon the lock removes when it is in play from turn 1."""
    out_lines: list[dict[str, Any]] = field(default_factory=list)


def plan_lock(me: Side, them: Side, index: int) -> LockPlan | None:
    """`them.lines[index]` (a lock line) against my deck, or None when it barely hurts me."""
    from .lethal import LETHAL_HORIZON, Clock
    from .lines import LineSearch, line_dict

    line = them.lines[index]
    effects: Sequence[LockEffect] = line.lock
    search = me.search
    locked = locked_view(search, effects)
    if not locked.mana_dead and not locked.dead and not locked.minimum and not locked.extra:
        return None
    under = LineSearch(search.graph, search.side, chains=search.chains, horizon=search.horizon,
                       threshold=search.threshold, on_the_play=search.on_the_play, samples=search.samples,
                       definitions=search.definitions, deck=locked.deck, win=search.win)
    found, _ = under.run(budget=10.0)
    lines = [taxed for line_ in found for taxed in [_under(under, line_, locked)] if taxed is not None][:8]
    clock = Clock(under, lines, horizon=LETHAL_HORIZON)
    answers = _answers(me, them, line, under, locked)
    plan = LockPlan(index, " + ".join(" / ".join(g.cards()) for g in line.groups), locked, lines, clock, answers)
    # How much it hurts: my goldfish lethal with the lock from turn 1, no answer.
    full = me.odds.base[-1]
    if full <= 0:
        return None
    kills = 0
    for order in me.odds.orders:
        if clock.lethal(clock.row(order), order).turn is not None:
            kills += 1
    plan.hurt = round(1 - (kills / len(me.odds.orders)) / full, 4) if me.odds.orders else 0.0
    if plan.hurt < HURTS:
        return None
    from .lethal import line_lethal

    plan.out_lines = [
        {**line_dict(out, under.deck, i, line_lethal(under, out, clock.threats[i - 1])), "out": "clock"}
        for i, out in enumerate(lines, start=1)
    ] + [{"id": f"answer-{k}", "out": "answer", "label": _answer_label(card, model, curve, plan.label, under.deck),
          "card": card,
          "pieces": [{"role": "answer", "alternatives": [{"card": a.card, "cost": _cost_text(a.cost)} for g in model.groups for a in g.alternatives]}],
          "curve": curve, "method": "exact"}
         for k, (card, model, curve) in enumerate(answers, start=1)]
    return plan


def _answer_label(card: str, model: LineModel, curve: Sequence[float], label: str, deck: DeckView) -> str:
    """"basic Island + Otawara, Soaring City ({3}{U}) removes Blood Moon — 35% by T6"."""
    costs = [a.cost for g in model.groups for a in g.alternatives]
    cheapest = min(costs, key=cost_total) if costs else None
    colors = sorted({c for c, _ in cheapest[1]} - {"C"}) if cheapest else []
    sources = sorted({n for n, units in deck.lands.items() if n != card
                      and any(c in unit for unit in units for c in colors)}) if colors else []
    need = (" + ".join(sources[:2]) + ("…" if len(sources) > 2 else "") + " + ") if sources else ""
    cost = f" ({_cost_text(cheapest)})" if cheapest is not None else ""
    p = curve[-1] if curve else 0.0
    return f"{need}{card}{cost} removes {label} — {round(100 * p)}% by T{len(curve)}"


def _cost_text(cost: Cost) -> str:
    from .line_odds import cost_text

    return cost_text(cost)


def _under(search: LineSearch, line: FoundLine, locked: LockedDeck) -> FoundLine | None:
    """The line with the lock's taxes on its spells, or None when a piece's abilities stop."""
    from .lines import FoundLine

    groups = []
    for group in line.groups:
        alternatives = []
        for alt in group.alternatives:
            if group.role in ABILITY_ROLES and alt.card in locked.dead:
                continue
            card = {**(search.cards.get(alt.card) or {}), **(search.definitions.get(alt.card) or {})}
            cost = alt.cost if group.role in CAST_ROLES_SKIPPED or group.land else locked.tax(card, alt.cost)
            alternatives.append(Alternative(alt.card, cost, alt.then))
        if not alternatives:
            return None
        groups.append(replace(group, alternatives=tuple(alternatives)))
    if line.condition and any(g.alternatives[0].card in locked.dead for g in line.groups if g.role == "land"):
        return None
    model = LineModel(groups, search.deck, search.horizon)
    curve = line.curve if line.condition else exact_curve(model, search.horizon, on_the_play=search.on_the_play)
    if curve[-1] <= 0:
        return None
    return FoundLine(line.goal, line.family, tuple(groups), line.impact, curve, line.method, model, line.condition,
                     line.supports, list(line.notes), damage=line.damage, gain=line.gain)


def _answers(me: Side, them: Side, line: FoundLine, under: LineSearch,
             locked: LockedDeck) -> list[tuple[str, LineModel, list[float]]]:
    """My cards that remove a piece of the lock and can still be used under it, with their exact odds."""
    from .interaction import use_of

    pieces = [targets_of(them.cards[c])[0] for g in line.groups for c in g.cards() if c in them.cards]
    out = []
    for name, card in sorted(me.cards.items()):
        if name not in under.deck.copies:
            continue
        hits = [a for a in answers_of(card) if a.effect in {"destroy", "exile", "bounce", "damage"}
                and any(feasible(a, p)[0] for p in pieces)]
        if not hits:
            continue
        profile = (under.cards.get(name) or {}).get("profile") or {}
        use = use_of(card, profile)
        if use is None:
            continue
        if not use.from_hand and name in locked.dead and (use.land or profile.get("permanent")):
            continue  # its ability is one the lock stops (Wasteland under Blood Moon)
        deck = under.deck
        if use.from_hand:
            deck = replace(deck, lands={k: v for k, v in deck.lands.items() if k != name})
        alternatives = tuple(Alternative(a.card, a.cost if use.land else locked.tax(card, a.cost), a.then)
                             for a in use.alternatives)
        model = LineModel((Group("answer", name, alternatives, land=use.land),), deck, under.horizon)
        curve = exact_curve(model, under.horizon, on_the_play=under.on_the_play)
        if curve[-1] > 0:
            out.append((name, model, curve))
    return out


def engine_lines(side: Side) -> list[int]:
    """Indices of the side's lines whose enabler is a static free-casting permission (Aluren)."""
    out = []
    for i, line in enumerate(side.lines):
        if line.family != "permission":
            continue
        for group in line.groups:
            if group.role != "permission":
                continue
            for alt in group.alternatives:
                card = side.cards.get(alt.card) or {}
                if any(m.get("kind") == "castingPermission" and m.get("withoutPayingManaCost")
                       for r in card.get("rules") or [] if isinstance(r, Mapping) and r.get("kind") == "staticAbility"
                       for m in r.get("modifiers") or [] if isinstance(m, Mapping)):
                    out.append(i)
                    break
            if out and out[-1] == i:
                break
    return out
