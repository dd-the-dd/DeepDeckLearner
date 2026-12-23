"""Net builder: the legend rule (CR 704.5j).

A player who controls two legendary permanents of one name keeps one; the others go to their owners'
graveyards. It is no destruction and no sacrifice, but it is a death (or a departure), so what
watches one sees it. Built only for a name a player may have twice (`_second_legend`).

A check counts the copies in every place and kind (`legend:<side>:<name>` is then owed), and one of
them leaves in the same state-based check:

- mine: the one `KEEP_ORDER` keeps least, a fixed choice that the follower makes too
  (`legend_rank`); of two planeswalkers, the new one stays;
- the opponent's: when both are alike (one kind, one place, nothing on either), so that their choice
  changes nothing.

Any other case is flagged (`approxLegend`), so no proof rests on it."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from .cast_profile import _walk
from .petri_build_batches import BatchBuilder
from .petri_build_core import _starting_loyalty
from .petri_combat import _dies, _to_graveyard
from .petri_ir import _is_type
from .petri_kinds import UNKNOWN_KINDS, in_play_places
from .petri_net import BIG_GUARD, Expr, Guard, Least, Lin, Transition, const, tokens
from .petri_unread import approximation_arc
from .petri_zones import BONUS_ZONES, IN_PLAY_ZONES

KEEP_ORDER = ("tapped", "new", "bf", "blocking", "atk")
"""The state of a legendary permanent of mine, from the one the legend rule takes first to the one it
keeps: an untapped copy before a tapped one, one that can attack before one that has just arrived."""
LEGEND_WAIVED = "legendRuleDoesNotApply"
UNREAD_WAIVERS = frozenset({"ignoreLegendRule", "ignoreLegendRuleForSubtype", "ignoreLegendRuleUntilEndOfTurn"})
OWN_COUNTS = ("extraLand:", "landDrops:", "prevent:")
"""What a permanent's presence adds once per copy and no other pass takes back as it leaves."""


def legendary(definition: Mapping[str, Any]) -> bool:
    return str(definition.get("typeLine") or "").startswith("Legendary ")


def legend_rank(state: str, power: float, toughness: float, token: bool) -> tuple[int, float, float, bool]:
    """How much I keep a legendary permanent over another of its name: the highest stays."""
    seen = "atk" if state in {"struck", "done"} else state
    return KEEP_ORDER.index(seen) if seen in KEEP_ORDER else -1, power, toughness, not token


class LegendsBuilder(BatchBuilder):
    """The legend rule."""

    def _legend_name(self, side: str, kind: str) -> str | None:
        """The name of a legendary creature kind: its card's, a copy's that of what it copies.
        None for a kind that is not legendary."""
        root, info = kind, self.net.kinds[(side, kind)]
        for _ in range(16):
            if root.startswith("stolen:"):
                side = next(q for q in self.net.players if q != side)
                parent = root.removeprefix("stolen:")
            else:
                parent = str(info.get("base") or info.get("uncounted") or (*(info.get("parents") or ()), root)[-1])
            if parent == root or (side, parent) not in self.net.kinds:
                break
            root, info = parent, self.net.kinds[(side, parent)]
        if root in UNKNOWN_KINDS or info.get("legendary") is False:
            return None
        cards = self.definitions.get(side, {})
        name = str(info.get("copyOf") or (info.get("base") if info.get("animated") else root))
        card = str(info.get("card") or "")
        if name not in cards and name.startswith(f"{card}+"):
            name = card
        return name if legendary(cards.get(name) or {}) else None

    def _legend_groups(self) -> dict[tuple[str, str], list[str]]:
        """(side, name) to the creature kinds of that name `side` may control; none for a
        permanent that is no creature."""
        groups: dict[tuple[str, str], list[str]] = defaultdict(list)
        for q, kind in sorted(self.net.kinds):
            name = self._legend_name(q, kind)
            if name is not None:
                groups[(q, name)].append(kind)
        for q in self.net.players:
            for name, definition in self.definitions.get(q, {}).items():
                if legendary(definition) and not _is_type(definition, "Creature") and f"bf:{q}:{name}" in self.net.places:
                    groups[(q, name)] += []
        return groups

    def _legend_places(self, q: str, name: str, kinds: list[str]) -> list[str]:
        """Every place a permanent of that name is in while `q` controls it."""
        places = [p for kind in kinds for p in in_play_places(self.net, q, kind)]
        return [p for p in dict.fromkeys([*places, f"bf:{q}:{name}", f"tapped:{q}:{name}"]) if p in self.net.places]

    def _legend_card(self, q: str, name: str) -> str:
        """The card a name is of: a face's or a back face's whole card."""
        definition = self.definitions.get(q, {}).get(name) or {}
        return str(definition.get("transformedFrom") or self.faces.get(q, {}).get(name) or name)

    def _second_legend(self, q: str, name: str, kinds: list[str]) -> bool:
        """Whether `q` may control two permanents of that name: two cards of their list, a token,
        a copy, a card of the other player's they may take."""
        foe = next(p for p in self.net.players if p != q)
        if any(self.net.kinds[(q, kind)].get("copyOf") or self.net.kinds[(q, kind)].get("token") for kind in kinds) or \
                "Token" in str((self.definitions.get(q, {}).get(name) or {}).get("typeLine") or "").split():
            return True
        if any(t.side == q and t.provenance.get("copies") in {name, *kinds} for t in self.net.transitions.values()):
            return True
        cards = self.counts[q][self._legend_card(q, name)]
        if name in self.borrowed.get(q, ()) or any(kind.startswith("stolen:") for kind in kinds):
            cards += self.counts[foe][self._legend_card(foe, name)]
        return cards >= 2

    def _legend_waivers(self) -> tuple[bool, list[tuple[str, frozenset[str]]]]:
        """"The legend rule doesn't apply" statics: whether one is not read, and (its source's
        places' `side:card`, the players it covers) of each that covers every permanent of a player."""
        unread, waivers = False, list[tuple[str, frozenset[str]]]()
        for side in self.net.players:
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                read = 0
                for rule in definition.get("rules") or []:
                    if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility" or rule.get("condition"):
                        continue
                    for modifier in rule.get("modifiers") or []:
                        if not isinstance(modifier, Mapping) or modifier.get("kind") != LEGEND_WAIVED:
                            continue
                        objects = modifier.get("objects") or {}
                        owner = (objects.get("controller") or {}).get("kind")
                        if objects.get("kind") == "permanents" and set(objects) <= {"kind", "controller"} and \
                                owner in {None, "controllerOf"}:
                            read += 1
                            waivers.append((f"{side}:{name}", frozenset({side} if owner else self.net.players)))
                named = [str(node.get("kind")) for node in _walk(definition.get("rules"))]
                unread = unread or named.count(LEGEND_WAIVED) > read or any(kind in UNREAD_WAIVERS for kind in named)
        return unread, waivers

    def legend_rule(self) -> None:
        """The moves of the rule (see the module). Run once every kind is made, before the passes
        that read what leaves the battlefield."""
        self._legend_checks: list[tuple[Guard, str, str, int]] = []
        self._waived_by: list[tuple[Guard, str, str]] = []
        unread, waivers = self._legend_waivers()
        for (q, name), kinds in sorted(self._legend_groups().items()):
            if not self._second_legend(q, name, kinds):
                continue
            card = self._legend_card(q, name)
            owed = self.net.place(f"legend:{q}:{name}", "rule", q)
            self.net.place(f"unlegend:{q}:{name}", "rule", q)  # copies that are not legendary (the reader)
            flag, room = approximation_arc(self.net, "Legend")

            def count(least: int, q: str = q, name: str = name) -> Guard:
                guard = Guard(f"bf:{q}:{name}", ">=", const(least))
                self._legend_checks.append((guard, q, name, least))
                return guard

            free = [Guard(flag, "<=", const(0))]
            for source, sides in waivers:
                if q in sides:
                    side, held = source.split(":", 1)
                    free.append(Guard(f"bf:{source}", "<=", const(0)))
                    self._waived_by.append((free[-1], side, held))
            if q != "me":
                self.net.add(Transition(
                    f"legend:{q}:{name}:crowd", "clear", q, card, f"more than two {name}", urgent=True,
                    guards=[count(3), *free], outputs=[(flag, room)]))
            self.net.add(Transition(
                f"legend:{q}:{name}:check", "clear", q, card, f"two {name}: the legend rule", urgent=True,
                guards=[count(2), Guard(owed, "<=", const(0)), *free], outputs=[(owed, const(1))]))
            if not unread and self._legend_is_read(q, name, card):
                self._legend_leaves(q, name, card, kinds, owed)
            self.net.add(Transition(
                f"legend:{q}:{name}:unread", "clear", q, card, f"which {name} stays is not read", urgent=True, priority=-1,
                inputs=[(owed, const(1))], outputs=[(flag, room)]))

    def _legend_is_read(self, q: str, name: str, card: str) -> bool:
        """Whether the net can tell what one of two permanents of that name takes with it: not what
        it is attached to, a Saga's chapters, a static with a condition, nor a copy that is not
        legendary (`copyEnteringPermanent`)."""
        definition = self.definitions.get(q, {}).get(name) or {}
        if (q, card) in self.net.equipment or _is_type(definition, "Planeswalker") and (
                q != "me" or _starting_loyalty(definition) is None):
            return False
        if "Aura" in str(definition.get("typeLine") or "") or self.net.cards.get(f"{q}:{card}", {}).get("gated") or \
                any(p.startswith(f"lore:{q}:{card}:") for p in self.net.places):
            return False
        copying = {t.card for t in self.net.transitions.values() if t.side == q and t.provenance.get("copies")}
        return not any(node.get("kind") == "removeSupertype" for c in copying
                       for node in _walk((self.definitions.get(q, {}).get(str(c)) or {}).get("rules")))

    def _legend_leaves(self, q: str, name: str, card: str, kinds: list[str], owed: str) -> None:
        """The urgent moves that take one copy away, the one I keep least first."""
        definition = self.definitions.get(q, {}).get(name) or {}
        found: list[tuple[tuple[Any, ...], str, str, str]] = []
        for kind in kinds or [name]:
            info = self.net.kinds.get((q, kind)) or {}
            for zone in IN_PLAY_ZONES if kinds else ("bf", "tapped"):
                if f"{zone}:{q}:{kind}" in self.net.places:
                    rank = legend_rank(zone, info.get("power", 0.0), info.get("toughness", 0.0), bool(info.get("token")))
                    found.append(((*rank, kind, zone), zone, kind, f"{zone}:{q}:{kind}"))
        if kinds and f"bf:{q}:{name}" in self.net.places and (q, name) not in self.net.kinds:
            # the permanent of a card that becomes a creature, while it is none
            found += [((*legend_rank(zone, 0.0, 0.0, False), name, zone), zone, name, f"{zone}:{q}:{name}")
                      for zone in ("bf", "tapped") if f"{zone}:{q}:{name}" in self.net.places]
        for _, zone, kind, place in sorted(found):
            info = self.net.kinds.get((q, kind)) or {}
            if info:
                counts, dead = _dies(q), _to_graveyard(q, info)
            else:
                counts = [(f"perms:{q}", const(1)), *((f"{count}:{q}", const(1)) for card_type, count in (
                    ("Land", "lands"), ("Artifact", "artifacts")) if _is_type(definition, card_type))]
                owner = next(p for p in self.net.players if p != q) if name in self.borrowed.get(q, ()) else q
                dead = [] if "Token" in str(definition.get("typeLine") or "").split() else \
                    [(f"gy:{owner}", const(1)), (f"gy:{owner}:{card}", const(1))]
            t = Transition(
                f"legend:{q}:{kind}@{zone}", "die", q, card, f"{name} goes to the graveyard (legend rule)", urgent=True,
                inputs=[(owed, const(1)), (place, const(1)), *counts],
                guards=[Guard(f"unlegend:{q}:{name}", "<=", const(0))],
                outputs=[(self.net.place(p, "card" if p.count(":") > 1 else "zone", p.split(":")[1]), w) for p, w in dead],
                provenance={"card": card, "legendRule": name, "legendKind": kind})
            if not info.get("copyOf"):
                t.inputs += [(p, Least(w, tokens(p))) for p, w in self.net.cards.get(f"{q}:{card}", {}).get("presence", [])
                             if p.startswith(OWN_COUNTS)]
            if q != "me":
                t.guards.append(Guard(place, ">=", const(2)))  # two alike: which one stays is the same
            elif _is_type(definition, "Planeswalker"):
                self._new_walker_stays(t, q, name, float(_starting_loyalty(definition) or 0))
            self.net.add(t)

    def _new_walker_stays(self, t: Transition, q: str, name: str, printed: float) -> None:
        """Of two planeswalkers the one that has just entered stays, a new object (CR 400.7): its
        printed loyalty, and an ability to activate this turn."""
        loyalty = self.net.place(f"loyalty:{q}:{name}", "counter", q)
        known = self.net.place(f"loyaltyKnown:{q}:{name}", "rule", q)
        again: list[tuple[str, float]] = [(loyalty, printed), (known, 1.0)]
        if f"once:{q}:{name}" in self.net.places:
            again.append((f"once:{q}:{name}", 1.0))
        t.inputs += [(p, tokens(p)) for p, _ in again]
        t.outputs += [(p, const(n)) for p, n in again]

    def legends_known(self) -> None:
        """The copies each check counts, and what the copies of a kind share (counters, an Aura, a
        bonus, damage: the net does not say which of them has it), read once every kind is made.
        Mine leaving is flagged while something is shared; the opponent's two are not alike."""
        groups = self._legend_groups()
        for guard, q, name, least in self._legend_checks:
            places = self._legend_places(q, name, groups.get((q, name), []))
            guard.place = places[0]
            guard.rhs = Lin(least, tuple((-1.0, p, False) for p in places[1:]), floor=-BIG_GUARD)
        for guard, side, card in self._waived_by:
            kinds = [k for (s, k), info in self.net.kinds.items() if s == side and str(info.get("card") or k) == card]
            zones = [p for k in dict.fromkeys([card, *kinds]) for p in in_play_places(self.net, side, k)
                     if p in self.net.places and p != guard.place]
            guard.rhs = Lin(0.0, tuple((-1.0, p, False) for p in zones), floor=-BIG_GUARD)
        for t in self.net.transitions.values():
            kind = t.provenance.get("legendKind")
            if not isinstance(kind, str):
                continue
            q, card = str(t.side), str(t.card)
            on_card = [p for p in self.net.places if p.startswith(f"pctr:{q}:{card}:")]
            on_kind = [p for p in self.net.places if p.startswith("enchants:") and p.split(":", 3)[3] == f"{q}:{kind}"]
            on_kind += [f"ctr:{q}:{kind}"]
            if q == "me":
                on_kind += [f"{zone}:{q}:{kind}" for zone in BONUS_ZONES]
                shared: list[tuple[str, Expr]] = []
                for place in (*on_card, *on_kind):
                    if place in self.net.places:
                        flag, room = approximation_arc(self.net, "Legend")
                        shared.append((flag, Least(room, tokens(place))))
                t.outputs += shared
                continue
            on_kind += [f"{mark}:{q}:{kind}" for mark in ("mctr", "dmg", "dmgEach", "shield", "wilt")]
            t.guards += [Guard(p, "<=", const(0)) for p in (*on_card, *on_kind) if p in self.net.places]
            t.guards += [Guard(p, ">=", const(0)) for zone in BONUS_ZONES if (p := f"{zone}:{q}:{kind}") in self.net.places]
