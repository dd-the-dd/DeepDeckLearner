"""Net builder, layer 13: riot, the choice a creature's controller makes as it enters.

Owns the readers of riot in the IR (printed or granted) and the pass that gives every move a
creature enters through one variant per choice.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import product
from typing import Any

from .petri_build_mana import _counts_colors_spent
from .petri_build_stack import StackBuilder
from .petri_ir import _kind_matches
from .petri_kinds import UNKNOWN_KINDS, counted_kind
from .petri_net import Expr, Guard, Transition, const
from .petri_zones import IDLE_ZONES, IN_PLAY_ZONES, _other

MAX_RIOTS = 2
"""The most riot abilities of one creature the net tells apart (each is a choice of its own, CR
702.136b); a creature with more has the choices of this many."""


def _prints_riot(definition: Mapping[str, Any]) -> bool:
    """Riot printed on the card: the entry replacement the Engine compiles it to
    (`applyRiotChoice`), or a bare keyword ability."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("activeFaceIndex", 0) not in (0, None):
            continue
        if rule.get("kind") == "replacementEffect" and any(
                isinstance(r, Mapping) and r.get("kind") == "applyRiotChoice" for r in rule.get("replacement") or []):
            return True
        if rule.get("kind") == "keywordAbility" and (rule.get("ability") or {}).get("kind") == "riot":
            return True
    return False


def _riot_choices(riots: int) -> list[tuple[int, bool]]:
    """What `riots` riot abilities may give: (+1/+1 counters, haste), one ability at a time."""
    return [(plus, plus < riots) for plus in range(riots + 1)]


@dataclass
class _Entry:
    """One creature entering in one way: the guards of the riot abilities it has, the place it
    enters on (`to`), what else it brings, and the choices made."""

    suffix: str
    guards: list[Guard] = field(default_factory=list)
    to: str = ""
    extra: list[tuple[str, Expr]] = field(default_factory=list)
    chosen: dict[str, Any] | None = None


class RiotBuilder(StackBuilder):
    """Riot (CR 702.136)."""

    def riots(self) -> None:
        """Riot (CR 702.136a): a creature enters with a +1/+1 counter or haste, its controller's
        choice. Each move a creature with riot enters through (a cast, a return, a creature put
        onto the battlefield) has one variant per choice: `~haste` puts it among the ready ones
        (haste only lifts summoning sickness), `~plus<n>` makes it a counted kind (`counted_kind`),
        its body with the counter. Riot granted by a permanent ("nontoken creatures you control
        have riot", `riot_grants`) counts while the permanent is there as the creature enters: a
        case per number of copies there, the plain move the case with none. Run once the entering
        moves are made, and again for the ones the later passes make."""
        if not self.riot_grants and not any(_prints_riot(d) for owned in self.definitions.values() for d in owned.values()):
            return
        shut: list[Transition] = []  # the untargeted bases already guarded (shared by their variants)
        for t in list(self.net.transitions.values()):
            if t.kind in {"pass", "resolve"} or "riot" in t.provenance:
                continue
            entering = self._riot_entering(t)
            cases = [self._entry_cases(t, *found) for found in entering]
            if not any(len(c) > 1 or c[0].chosen for c in cases):
                continue
            plain: list[Guard] | None = None
            for picked in product(*cases):
                if not any(e.chosen for e in picked):
                    plain = [g for e in picked for g in e.guards]
                    continue
                at = {index: e for (index, *_), e in zip(entering, picked, strict=True)}
                # a forced trigger (undying, persist) with more than one way to enter asks its controller
                asks = t.kind == "trigger" and any(
                    e.chosen and sum(bool(o.chosen) and o.guards == e.guards for o in c) > 1
                    for e, c in zip(picked, cases, strict=True))
                variant = replace(
                    t, id=t.id + "".join(e.suffix for e in picked),
                    label=f"{t.label} ({', '.join(e.suffix.strip('~') for e in picked if e.suffix)})",
                    inputs=list(t.inputs), reads=list(t.reads), resets=list(t.resets), transfers=list(t.transfers),
                    guards=[*t.guards, *(g for e in picked for g in e.guards)], urgent=t.urgent and not asks,
                    outputs=[*((at[i].to if i in at else p, w) for i, (p, w) in enumerate(t.outputs)),
                             *(arc for e in picked for arc in e.extra)],
                    provenance={**t.provenance, "riot": [e.chosen for e in picked if e.chosen]})
                self.net.add(variant)
                self._derive_target_base(variant, t)
                base = self.target_bases.get(variant.id)
                if base is not None and self.target_bases[t.id].id in self.enter_targets:
                    self.enter_targets.add(base.id)
            if plain is None:
                del self.net.transitions[t.id]  # it always has riot: no way to enter without a choice
                continue
            t.guards += plain
            t.provenance = {**t.provenance, "riot": []}
            base = self.target_bases.get(t.id)
            if base is not None and base is not t and not any(b is base for b in shut):
                shut.append(base)
                base.guards += plain

    def _riot_entering(self, t: Transition) -> list[tuple[int, str, str, str]]:
        """(output index, zone, side, kind) of each creature `t` puts onto the battlefield: just
        arrived (`new`), or ready or tapped when `t` takes none of that card from the battlefield.
        Not a creature that only changes controller, kind or state."""
        taken = set()
        for place, _ in t.inputs:
            zone, _, rest = place.partition(":")
            q, _, kind = rest.partition(":")
            if zone in IN_PLAY_ZONES and kind:
                taken.add((zone, q, self._card_of(q, kind)))
        counted = {place for place, _ in t.outputs}
        out = []
        for index, (place, weight) in enumerate(t.outputs):
            zone, _, rest = place.partition(":")
            q, _, kind = rest.partition(":")
            info = self.net.kinds.get((q, kind))
            if zone not in IDLE_ZONES or info is None or kind in UNKNOWN_KINDS or info.get("animated") or \
                    info.get("blank") or weight.constant() == 0 or f"creatures:{q}" not in counted:
                continue
            card = self._card_of(q, kind)
            before = {(z, s) for z, s, c in taken if c == card}
            if any(s != q or z == "new" or zone != "new" for z, s in before):
                continue
            out.append((index, zone, q, kind))
        return out

    def _card_of(self, side: str, kind: str) -> str:
        return str((self.net.kinds.get((side, kind)) or {}).get("card") or kind)

    def _entry_cases(self, t: Transition, index: int, zone: str, side: str, kind: str) -> list[_Entry]:
        """How the creature may enter: one entry per number of riot abilities it has (printed,
        and one per copy there of each permanent that grants it) and per choice of its controller."""
        info = self.net.kinds[(side, kind)]
        card = self._card_of(side, kind)
        definition = self.definitions.get(side, {}).get(card) or self.definitions.get(_other(side), {}).get(card)
        here = f"{zone}:{side}:{kind}"
        if definition is None:
            return [_Entry("", to=here)]
        printed = int(_prints_riot(definition))

        def accepts(tested: Mapping[str, Any], test: Any) -> bool:
            token = isinstance(test, Mapping) and test.get("kind") == "isToken"
            return bool(info.get("token")) if token else self._matches(tested, test)

        grants = [(owner, source) for q, owner, source, where in self.riot_grants
                  if q == side and _kind_matches(definition, info["keywords"], where, accepts)]
        copies = [range(self._riot_copies(owner, source) + 1) for owner, source in grants]
        entries: list[_Entry] = []
        for there in product(*copies):
            guards = [g for (owner, source), n, most in zip(grants, there, copies, strict=True)
                      for g in self._copies_guards(owner, source, n, most.stop - 1)]
            riots = min(MAX_RIOTS, printed + sum(there))
            if not riots:
                entries.append(_Entry("", guards, here))
                continue
            for plus, haste in self._offered(t, side, definition, _riot_choices(riots)):
                counts = "".join(f"&{n}" for n in there) if len([n for n in there if n]) > 1 or sum(there) > 1 else ""
                entries.append(self._entered(t, zone, side, kind, plus, haste, guards, counts))
        return entries

    def _riot_copies(self, owner: str, source: str) -> int:
        counts = self.counts.get(owner)
        return max(1, min(MAX_RIOTS, int(counts[source]))) if counts is not None else MAX_RIOTS

    def _copies_guards(self, side: str, card: str, n: int, most: int) -> list[Guard]:
        """Exactly `n` copies of `card` are there (`most` of them: that many or more). The upper
        bound is one the relaxation ignores: a copy may leave, and it never takes a token away."""
        anchor = f"bf:{side}:{card}"
        out = []
        if n:
            out.append(Guard(anchor, ">=", self._presence_rhs(side, card, n)))
        if n < most:
            out.append(Guard(anchor, "<=", self._presence_rhs(side, card, n), "prohibition"))
        self._presence_guards += [(g, side, card, n) for g in out]
        return out

    def _offered(self, t: Transition, side: str, definition: Mapping[str, Any],
                 choices: Sequence[tuple[int, bool]]) -> list[tuple[int, bool]]:
        """The choices the net makes a move of. A creature whose own counters are read as it is
        cast (the colours spent), and one its evoke cost sacrifices, take haste. A return nobody
        chooses (an urgent move) has no choice to give either: mine take haste, the other
        player's the counters (haste does nothing for a creature that can only block)."""
        if _counts_colors_spent(definition) or t.provenance.get("evoke"):
            return [choices[0]]
        if t.urgent and t.kind != "trigger":
            return [choices[0] if side == "me" else choices[-1]]
        return list(choices)

    def _entered(self, t: Transition, zone: str, side: str, kind: str, plus: int, haste: bool,
                 guards: list[Guard], counts: str) -> _Entry:
        info = self.net.kinds[(side, kind)]
        extra: list[tuple[str, Expr]] = []
        into = kind
        if plus and any(p == f"boost:{side}:{kind}" for p, _ in t.outputs):
            # it enters with counters of its own already (X): one more on the same kind
            extra = [(f"boost:{side}:{kind}", const(plus)), (f"tough:{side}:{kind}", const(plus)),
                     (self.net.place(f"ctr:{side}:{kind}", "rule", side), const(plus))]
        elif plus:
            total = int(info.get("counted") or 0) + plus  # a -1/-1 counter cancels one (CR 704.5q)
            plain = str(info.get("uncounted") or kind)
            into = counted_kind(self.net, side, plain, total) if total else plain
        suffix = f"~{'haste' if haste else ''}{f'plus{plus}' if plus else ''}{counts}"
        ready = "bf" if zone == "new" and haste else zone
        return _Entry(suffix, guards, f"{ready}:{side}:{into}", extra,
                      {"side": side, "card": self._card_of(side, kind), "plus": plus, "haste": haste})
