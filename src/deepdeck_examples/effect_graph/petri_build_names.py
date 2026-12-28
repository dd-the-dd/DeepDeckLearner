"""Net builder: a card name chosen as a permanent enters, and what its statics do to that name.

"As this enters, choose a card name" (CR 201.4) followed by statics on the sources with that name: their
activated abilities can't be activated, or cost more, their spells cost more. Each name a list holds has
a place `named:<side>:<card>:<name>`, the copies of `<card>` that named it. Only the moves of that name
read it, of both players when the static says so, and mana abilities are left alone when it spares them.
The entering moves carry the names that take something from the opponent (`names`, each with its place):
asked for by its id (`petri_net.entered_naming`), the move that chose one is made. A search sees the move
once, with no name that matters: which one is best is read from the turns that follow (`net_naming`).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from .petri_build_core import BuilderCore
from .petri_net import Guard, Lin, Transition, const
from .petri_zones import BATTLEFIELD_ZONES

Json = Mapping[str, Any]


def nodes(value: Any) -> Iterator[Json]:
    """Every mapping inside a rule."""
    if isinstance(value, Mapping):
        yield value
        for part in value.values():
            yield from nodes(part)
    elif isinstance(value, list | tuple):
        for part in value:
            yield from nodes(part)


def is_chosen_name(where: Any) -> bool:
    """A filter that is the chosen name alone: `chosenCardName`, or a name equal to the stored decision."""
    if not isinstance(where, Mapping):
        return False
    return where.get("kind") == "chosenCardName" or where.get("kind") == "nameEquals" and \
        isinstance(where.get("value"), Mapping) and where["value"].get("kind") == "storedDecision"


def naming(definition: Json) -> Json | None:
    """The choice of a card name a permanent keeps, made as it enters or by its enter trigger."""
    for rule in definition.get("rules") or []:
        stored = rule.get("decisions") if rule.get("kind") == "replacementEffect" else \
            [e for e in rule.get("effects") or [] if isinstance(e, Mapping) and e.get("persistOn")]
        found = next((d for d in stored or [] if isinstance(d, Mapping) and d.get("kind") == "chooseCardName"), None)
        if found is not None:
            return found
    return None


@dataclass(frozen=True)
class NamedEffect:
    """What a static does to the sources with the chosen name."""

    kind: str
    """"activate" (can't be activated), "activateTax" or "castTax"."""
    sides: tuple[str, ...]
    """The players whose moves it reads."""
    amount: float = 0.0
    mana: bool = False
    """Whether it reaches mana abilities too."""


def named_effect(modifier: Json, side: str, players: tuple[str, ...]) -> NamedEffect | None:
    """The effect of a static of `side` on the chosen name, None for another static."""
    kind = modifier.get("kind")
    whose = (modifier.get("players") or modifier.get("player") or {}).get("kind")
    foes = tuple(p for p in players if p != side)
    sides = foes if whose in {"opponent", "opponentsOf"} else (side,) if whose in {"controllerOf", "you"} else players
    abilities = modifier.get("abilities") or {}
    if kind in {"prohibitActivation", "modifyActivationCost"} and isinstance(abilities, Mapping) and \
            is_chosen_name(abilities.get("sourceWhere")):
        spared = bool(abilities.get("excludesManaAbilities")) or \
            abilities.get("where") == {"kind": "not", "operand": {"kind": "isManaAbility"}}
        if kind == "prohibitActivation":
            return NamedEffect("activate", sides, mana=not spared)
        return NamedEffect("activateTax", sides, _generic(modifier.get("addManaCost")), not spared)
    if kind == "additionalCastingCost" and is_chosen_name(modifier.get("where")):
        return NamedEffect("castTax", sides, _generic((modifier.get("cost") or {}).get("manaCost")))
    return None


def _generic(cost: Any) -> float:
    return float(sum(int(n) for n in re.findall(r"\{(\d+)\}", str(cost or ""))))


class NamesBuilder(BuilderCore):
    """The chosen card names (the module's docstring)."""

    named_effects: dict[tuple[str, str], list[NamedEffect]]
    """Per side and card: what its statics do to the card name it chose."""
    named_moves: dict[tuple[str, str], dict[str, set[str]]]
    """Per side and card: the names that change something, and whose moves."""
    reducers: dict[str, list[tuple[Any, tuple[float, str, bool]]]]

    def named_static(self, side: str, name: str, modifier: Json) -> bool:
        """Keep a static on the chosen name for `chosen_names`; its casting tax goes on the casts of each
        name as they are built. False for another static."""
        effect = named_effect(modifier, side, tuple(self.net.players))
        if effect is None:
            return False
        self.net.families[f"named:{effect.kind}"] += 1
        self.named_effects.setdefault((side, name), []).append(effect)
        if effect.kind == "castTax" and effect.amount:
            asked = naming(self.definitions[side][name]) or {}
            for q in effect.sides:
                for card, definition in self.definitions.get(q, {}).items():
                    if "Land" in str(definition.get("typeLine") or "").split() or not self._matches(definition, asked.get("where")):
                        continue
                    for face in sorted({card, *card.split(" // ")}):
                        self.reducers[q].append(({"kind": "nameEquals", "value": face},
                                                 (effect.amount, self._named_place(side, name, card), True)))
                    self.named_moves[side, name][card].add(q)
        return True

    def _named_place(self, side: str, name: str, chosen: str) -> str:
        return self.net.place(f"named:{side}:{name}:{chosen}", "prohibition", side, conserved=False)

    def chosen_names(self) -> None:
        """The guards and costs a chosen name puts on the activations of its sources, then the names each
        entering move may choose that take something from the opponent. Run once every activation is built."""
        if not self.named_effects:
            return
        moves: dict[tuple[str, str], list[Transition]] = defaultdict(list)
        for t in self.net.transitions.values():
            if t.kind in {"activate", "mana"} and t.side is not None and t.card is not None:
                kind = str(t.provenance.get("grantedTo") or t.provenance.get("sourceKind") or t.card)
                card = str((self.net.kinds.get((t.side, kind)) or {}).get("card") or kind)
                moves[t.side, card].append(t)
        for (side, name), effects in self.named_effects.items():
            asked = naming(self.definitions[side][name]) or {}
            for effect in effects:
                if effect.kind == "castTax":
                    continue
                for (q, card), found in sorted(moves.items(), key=lambda item: item[0]):
                    reached = [t for t in found if effect.mana or t.kind != "mana"]
                    if q not in effect.sides or not reached or \
                            not self._matches(self.definitions.get(q, {}).get(card) or {"name": card}, asked.get("where")):
                        continue
                    place = self._named_place(side, name, card)
                    self.named_moves[side, name][card].add(q)
                    # the untargeted move of a targeted one too: what it does not have is asked again as the
                    # ability resolves (`held_targets`), and one activated before the name was chosen resolves
                    each = {id(t): t for t in reached}
                    each.update((id(b), b) for t in reached if (b := self.target_bases.get(t.id)) is not None)
                    for t in each.values():
                        if effect.kind == "activate":
                            t.guards.append(Guard(place, "<=", const(0), "prohibition"))
                        else:
                            t.generic = self._taxed(t, effect.amount, place)
        for (side, name), cards in self.named_moves.items():
            useful = tuple((card, self._named_place(side, name, card)) for card, sides in sorted(cards.items()) if sides - {side})
            for t in self.net.transitions.values():
                if useful and self._enters(t, side, name):
                    t.provenance = {**t.provenance, "names": useful}

    @staticmethod
    def _taxed(t: Transition, amount: float, place: str) -> tuple[str, Any] | None:
        """The generic cost of a move with `amount` more per token of `place`."""
        side, cost = t.generic if t.generic is not None else (str(t.side), const(0))
        if not isinstance(cost, Lin):
            return t.generic  # (a cost no sum of the marking tells: left as it is)
        return side, Lin(cost.const, (*cost.terms, (amount, place, True)), floor=cost.floor)

    @staticmethod
    def _enters(t: Transition, side: str, name: str) -> bool:
        """Whether `t` puts a copy of `name` onto the battlefield under `side`'s control."""
        there = {f"{zone}:{side}:{name}" for zone in BATTLEFIELD_ZONES}
        return any(p in there for p, _ in t.outputs) and not any(p in there for p, _ in t.inputs)

    def chosen_names_leave(self) -> None:
        """The names a permanent chose go with it, whatever took it away (CR 611.3a). Two copies that named
        two cards share the kind: both names lose a token."""
        if not self.named_moves:
            return
        for t in list(self.net.transitions.values()):
            for side, kind, _ in self._leaving(t):
                card = str((self.net.kinds.get((side, kind)) or {}).get("card") or kind)
                for chosen in sorted(self.named_moves.get((side, card), ())):
                    place = self._named_place(side, card, chosen)
                    if not any(p == place for p, _ in t.outputs):
                        t.outputs.append((place, Lin(0.0, ((-1.0, place, False),), floor=-1.0)))
