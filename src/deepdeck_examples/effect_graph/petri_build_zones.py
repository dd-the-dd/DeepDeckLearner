"""Net builder, layer 7: zone changes outside casts.

Owns the cards that come back (from exile, from the graveyard, at a later step), the cards a
move picks and puts onto the battlefield, discards an effect asks for, draws, dredge, and the
known order of a library's top cards.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from typing import Any

from .petri_build_targets import TargetsBuilder
from .petri_ir import (
    _is_type,
    _kicker_branch,
    _node_at,
    _number,
    _target_controllers,
    _target_decision,
)
from .petri_kinds import UNKNOWN_KINDS
from .petri_net import (
    BIG_GUARD,
    ORDER,
    Expr,
    Guard,
    Least,
    Lin,
    Transition,
    const,
    mark_approximate,
    tokens,
)
from .petri_zones import (
    BATTLEFIELD_ZONES,
    IDLE_ZONES,
    KNOWN_DEPTH_CAP,
    PRIORITY_MOVES,
    _mirrored_arcs,
    _other,
    phase_place,
)


def _granted_returns(definition: Mapping[str, Any]) -> list[tuple[str, str, bool]]:
    """The "when this creature dies, return it to the battlefield" triggers a card's spell grants
    a chosen target creature until end of turn (a `grantAbility` of a `permanentDied` trigger of
    its own whose one effect puts it onto the battlefield): (the effect's path, the target's
    decision id, whether it returns tapped)."""
    from .cast_profile import _walk

    found: list[tuple[str, str, bool]] = []
    for index, rule in enumerate(definition.get("rules") or []):
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        for position, effect in enumerate(rule.get("effects") or []):
            for node in _walk(effect):
                ability = node.get("ability") if node.get("kind") == "grantAbility" else None
                target = node.get("object") or {}
                if not isinstance(ability, Mapping) or ability.get("kind") != "triggeredAbility" or \
                        target.get("kind") != "chosenTarget" or not node.get("duration"):
                    continue
                event = ability.get("event") or {}
                effects = [e for e in ability.get("effects") or [] if isinstance(e, Mapping)]
                to = (effects[0].get("to") or {}) if len(effects) == 1 else {}
                if event.get("kind") == "permanentDied" and (event.get("object") or {}).get("kind") == "self" and \
                        isinstance(to, Mapping) and to.get("kind") == "battlefield":
                    found.append((f"rules[{index}].effects[{position}]", str(target.get("id")), bool(to.get("tapped"))))
    return found


LOOKS = frozenset({"lookAtTopCards", "libraryTopCards", "revealFromTopUntilCount"})
"""The effects (and the values bound) that show the top cards of a library."""
AVERAGED = frozenset({"revealUntil", "revealTake", "revealRest"})
"""The quantities of cards revealed that the net knows on average only (`quantities.evaluate_quantity`)."""


def _waits_for_order(t: Transition) -> bool:
    """Whether a move waits while the cards I looked at have no order yet (`orders_first`): a pass, a
    move of mine, a draw of mine or a dredge in its place. Not a trigger, which may resolve first."""
    return t.kind == "pass" or t.side == "me" and not t.urgent and (t.kind in PRIORITY_MOVES or t.kind in {"draw", "dredge"})


def _library_effects(effects: Any, optional: bool = False) -> Iterator[tuple[Mapping[str, Any], bool]]:
    """Every effect of a list, nested ones too, and whether it sits under an `optionalEffects`."""
    for effect in effects or []:
        if not isinstance(effect, Mapping):
            continue
        yield effect, optional
        yield from _library_effects(effect.get("effects"), optional or effect.get("kind") == "optionalEffects")


def _named_search(definition: Mapping[str, Any]) -> tuple[int, frozenset[str], bool] | None:
    """A spell that chooses a card name, then searches its target opponent's zones for up to N
    cards with that name (`chooseCards` from cards in their zones of the chosen name) and
    exiles them: (N, the zones searched as the net names them: `hand`, `lib`, `gy`, whether
    they draw a card for each card exiled from their hand: a `drawCards` counting the exiled
    cards bound `#from:hand`), else None."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        decisions = {str(d.get("id")): d for d in (rule.get("declaration") or {}).get("decisions") or []
                     if isinstance(d, Mapping)}
        effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
        named = {str(e.get("id")) for e in effects if e.get("kind") == "chooseCardName"}
        for choose in effects:
            sets = (choose.get("from") or {}).get("sets") or []
            if choose.get("kind") != "chooseCards" or not sets or _number(choose.get("minimum", 0)) != 0:
                continue
            zones = [part.get("zone") or {} for part in sets if isinstance(part, Mapping)]
            players = {str((zone.get("player") or {}).get("id")) for zone in zones}
            decision = decisions.get(next(iter(players))) if len(players) == 1 else None
            if decision is None or ((decision.get("candidates") or {}).get("where") or {}).get("kind") != "isOpponentOf":
                continue
            if not all(isinstance(part, Mapping) and (part.get("where") or {}).get("kind") == "chosenCardName"
                       and str((part.get("where") or {}).get("decisionId")) in named for part in sets):
                continue
            exiled = any(e.get("kind") == "moveCards" and (e.get("to") or {}).get("kind") == "exile" and
                         (e.get("cards") or {}).get("decisionId") == choose.get("id") for e in effects)
            maximum = choose.get("maximum")
            if exiled:
                bound = {str(e.get("bind")) for e in effects if e.get("kind") == "moveCards"
                         and (e.get("cards") or {}).get("decisionId") == choose.get("id") and e.get("bind")}
                draws = any(e.get("kind") == "drawCards" and str((e.get("player") or {}).get("id")) in players
                            and ((e.get("count") or {}).get("objects") or {}).get("binding")
                            in {f"{b}#from:hand" for b in bound} for e in effects)
                short = {"hand": "hand", "library": "lib", "graveyard": "gy"}
                searched = frozenset(short[str(zone.get("kind"))] for zone in zones if zone.get("kind") in short)
                return (int(_number(maximum.get("value") if isinstance(maximum, Mapping) else maximum) or 1),
                        searched, draws)
    return None


class ZonesBuilder(TargetsBuilder):
    """Zone changes outside casts: returns, picks, discards, draws, the library's order."""

    def exile_returns(self) -> None:
        """A card exiled until its source leaves (CR 610.3): the source's leave trigger (a
        `moveCards` of `cardsExiledWithSource` to the battlefield) returns one card it holds, as a
        permanent entering under its owner's control. An Aura is put onto a creature, not cast and
        not targeting (CR 303.4f): onto any kind its cast may enchant, hexproof or not; with no
        creature it stays in exile. With nothing held the trigger does nothing."""
        held: dict[tuple[str, str], list[str]] = defaultdict(list)
        for place in sorted(p for p in self.net.places if p.startswith("held:")):
            _, side, card, _ = place.split(":", 3)
            held[(side, card)].append(place)
        for t in list(self.net.transitions.values()):
            if t.kind != "trigger" or t.side is None or (str(t.side), str(t.card)) not in held:
                continue
            side, card = str(t.side), str(t.card)
            rule = _node_at((self.definitions.get(side, {}).get(card) or {}).get("rules"),
                            str(t.provenance.get("path", "")).split(".", 1)[0])
            effects = rule.get("effects") if isinstance(rule, Mapping) else None
            if not any(isinstance(e, Mapping) and e.get("kind") == "moveCards" and
                       (e.get("cards") or {}).get("kind") == "cardsExiledWithSource" for e in effects or []):
                continue
            places = held[(side, card)]
            for place in places:
                q, name = place.split(":", 4)[3:]
                definition = self.definitions.get(q, {}).get(name)
                if definition is None:
                    continue
                back = [(place, const(1)), (f"exile:{q}", const(1))]
                entering = self.enter_arcs(q, name, definition)
                if _is_type(definition, "Aura") or "Aura" in str(definition.get("typeLine") or ""):
                    attachments = self.attach_arcs.get((q, name)) or []
                    if not attachments:
                        attachments = [(kind, [], [(f"bf:{s}:{kind}", const(1))],
                                        [(f"enchants:{q}:{name}:{s}:{kind}", const(1))]
                                        if f"enchants:{q}:{name}:{s}:{kind}" in self.net.places else [])
                                       for (s, kind), info in sorted(self.net.kinds.items())
                                       if f"bf:{s}:{kind}" in self.net.places and not info.get("token")]
                    if q == "opponent" and side != q:
                        # it enters under its owner's control: they choose what it enchants (CR
                        # 303.4f), an owed choice of theirs (`owes`) once my trigger returns it
                        owed = self.net.place(f"owed:{q}:attach:{name}", "rule", q)
                        self.net.add(replace(t, id=f"{t.id}^{name}", guards=list(t.guards),
                                             inputs=[*t.inputs, *back], outputs=[*t.outputs, (owed, const(1))],
                                             provenance={**t.provenance, "returns": name}))
                        for kind, inputs, reads, outputs in attachments:
                            on = next((p.split(":")[1] for p, _ in [*inputs, *reads] if p.startswith("bf:")), q)
                            self.net.add(Transition(
                                f"attach:{q}:{name}@{on}:{kind}", "trigger", q, name, f"{name} enchants {on}'s {kind}",
                                inputs=[(owed, const(1)), *inputs], reads=list(reads), outputs=[*entering, *outputs],
                                provenance={"card": name, "owes": owed, "enchants": kind}))
                        continue
                    for kind, inputs, reads, outputs in attachments:
                        self.net.add(replace(t, id=f"{t.id}^{name}@{kind}", guards=list(t.guards),
                                             inputs=[*t.inputs, *back, *inputs],
                                             reads=[*t.reads, *reads], outputs=[*t.outputs, *entering, *outputs],
                                             provenance={**t.provenance, "returns": name, "enchants": kind}))
                    continue
                self.net.add(replace(t, id=f"{t.id}^{name}", guards=list(t.guards), inputs=[*t.inputs, *back],
                                     outputs=[*t.outputs, *entering], provenance={**t.provenance, "returns": name}))
            # holding a card, the trigger returns one: its plain resolution only with none held
            first, rest = places[0], tuple((-1.0, p, False) for p in places[1:])
            t.guards.append(Guard(first, "<=", Lin(0.0, rest, floor=-1e9)))

    def granted_returns(self) -> None:
        """A spell that gives a target creature "when this creature dies, return it to the
        battlefield" until end of turn (`_granted_returns`): each cast has a variant per creature
        kind the target may be (non-token: a token does not return, CR 111.7), read where it is,
        which adds a token to the kind's flag `granted:{side}:diesReturn[Tapped]:{kind}` (one per
        creature of the kind that has the trigger; gone at cleanup with the other `granted:`
        places). Its deaths read the flag (`granted_return_deaths`)."""
        for side in ("me", "opponent"):
            for name, definition in sorted(self.definitions[side].items()):
                grants = _granted_returns(definition)
                for path, target_id, tapped in grants:
                    decision = _target_decision(definition, path, "object") or {}
                    where = (decision.get("candidates") or {}).get("where")
                    mandatory = _number(decision.get("minimum", 1)) >= 1
                    holders = _target_controllers(definition, path)
                    sides = {q for q, allowed in ((side, "own" in holders), (_other(side), "foe" in holders)) if allowed}
                    branch = _kicker_branch(definition, path)
                    flag = f"diesReturn{'Tapped' if tapped else ''}"
                    for t in [t for t in self.net.transitions.values()
                              if t.kind == "cast" and t.side == side and t.card == name]:
                        if branch is not None and (branch == "then") != bool(t.provenance.get("kicked")):
                            continue
                        mode = t.provenance.get("mode")
                        node = _node_at(definition.get("rules"), path) or {}
                        condition = node.get("condition") or {} if isinstance(node, Mapping) else {}
                        if mode is not None and condition.get("kind") == "selectionContains" and \
                                str(condition.get("value")) != str(mode):
                            continue
                        aimed = t.provenance.get("targetKind") if t.provenance.get("targetId") == target_id else None
                        if aimed is not None:
                            q, kind = aimed
                            if not (self.net.kinds.get((q, kind)) or {}).get("token"):
                                t.outputs.append((self.net.place(f"granted:{q}:{flag}:{kind}", "rule", q), const(1)))
                                self.dies_returns[(q, kind)].append((f"granted:{q}:{flag}:{kind}", tapped))
                            continue
                        variants = []
                        for (q, kind), info in sorted(self.net.kinds.items()):
                            definition_q = self.definitions.get(q, {}).get(str(info.get("card")))
                            if q not in sides or kind in UNKNOWN_KINDS or info.get("token") or \
                                    where and not self.kind_accepts(definition_q, info, where):
                                continue
                            place = self.net.place(f"granted:{q}:{flag}:{kind}", "rule", q)
                            if (place, tapped) not in self.dies_returns[(q, kind)]:
                                self.dies_returns[(q, kind)].append((place, tapped))
                            for zone in BATTLEFIELD_ZONES:
                                if f"{zone}:{q}:{kind}" not in self.net.places:
                                    continue
                                variants.append(replace(
                                    t, id=f"{t.id}@{flag}:{kind}{'' if zone == 'bf' else '@' + zone}"
                                                 f"{'' if q == side else ':theirs'}",
                                    label=f"{t.label} -> {kind} (returns when it dies)",
                                    inputs=list(t.inputs), reads=[*t.reads, (f"{zone}:{q}:{kind}", const(1))],
                                    guards=list(t.guards), outputs=[*t.outputs, (place, const(1))],
                                    provenance={**t.provenance, "target": kind, "grantsReturn": kind}))
                        if variants and mandatory:
                            del self.net.transitions[t.id]
                        for variant in variants:
                            self.net.add(variant)

    def granted_return_deaths(self) -> None:
        """A creature whose kind holds a dies-return flag (`granted_returns`) that dies: one variant
        of each move that kills it (one creature, to the graveyard) where it has the trigger: the
        flag spent, its death and its death triggers as they were (`zone_change_signals`), and the
        card back onto the battlefield, tapped or just arrived as the trigger says, a new object
        with its enter triggers (`picked_enters`) (CR 400.7, 603.6a). The move as it was is left
        only while a creature of the kind without the trigger is there; one that leaves for
        another zone takes the flag along once every creature of the kind has it. The trigger
        resolves with the move, as the net's triggers do."""
        from .graph import other

        if not self.dies_returns:
            return
        added: list[Transition] = []
        for t in list(self.net.transitions.values()):
            leaving = [(side, kind, zone) for side, kind, zone in self._leaving(t) if self.dies_returns.get((side, kind))]
            if not leaving:
                continue
            for side, kind, zone in leaving:
                zones = [z for z in (*BATTLEFIELD_ZONES, "struck", "done") if f"{z}:{side}:{kind}" in self.net.places]
                for place, tapped in self.dies_returns[(side, kind)]:
                    # all of the kind have the trigger (as many flags as creatures): this one has it
                    every = Lin(1.0, ((1.0, place, False), *((-1.0, f"{z}:{side}:{kind}", False) for z in zones)),
                                floor=0.0)
                    if zone != "gy" or len(self._leaving(t)) != 1:
                        t.inputs.append((place, Least(const(1), every)))
                        continue
                    info = self.net.kinds[(side, kind)]
                    card = str(info.get("card") or kind)
                    owner = other(side) if kind.startswith("stolen:") else side
                    definition = self.definitions.get(owner, {}).get(card)
                    if definition is None or (owner, card) not in self.net.kinds:
                        continue
                    # it goes to its owner's graveyard and leaves it: the count and the card's place
                    outputs = list(t.outputs)
                    for gone in (f"gy:{owner}", f"gy:{owner}:{card}"):
                        arc = next((a for a in outputs if a[0] == gone and a[1].constant() == 1), None)
                        if arc is not None:
                            outputs.remove(arc)
                    entered = self.enter_arcs(owner, card, definition)
                    if tapped:
                        entered = [(f"tapped:{owner}:{card}" if p in {f"new:{owner}:{card}", f"bf:{owner}:{card}"}
                                    else p, w) for p, w in entered]
                    added.append(replace(
                        t, id=f"{t.id}~returns{'' if len(self.dies_returns[(side, kind)]) == 1 else ':' + place}",
                        label=f"{t.label} ({kind} returns to the battlefield)",
                        inputs=[*t.inputs, (place, const(1))], reads=list(t.reads),
                        guards=[*t.guards, Guard(place, ">=", const(1))], outputs=[*outputs, *entered],
                        transfers=list(t.transfers), resets=list(t.resets),
                        provenance={**t.provenance, "picks": card, "returns": kind}))
                    # as it was: only while one of the kind has no trigger
                    t.guards.append(Guard(place, "<=", Lin(-1.0, tuple((1.0, f"{z}:{side}:{kind}", False) for z in zones),
                                                           floor=-BIG_GUARD)))
        for variant in added:
            self.net.add(variant)
        self.picked_enters(added)

    def named_searches(self) -> None:
        """"Choose a card name; search target opponent's graveyard, hand and library for up to N
        cards with that name and exile them; they shuffle and draw a card for each one exiled from
        their hand" (`_named_search`). Finding none is always a choice (CR 701.19b): the cast
        itself, exiling and drawing nothing. Then, per card name of that player's list, one move
        per zone searched that holds a copy the net knows (`hand:foe:name`, `lib:foe:name` that
        the reader fills from a hand or library shown to me, `gy:foe:name`): it exiles up to N
        copies, from that zone first, then from the zones after it in the order hand, library,
        graveyard. Each copy exiled from the hand is a draw request of theirs when the spell says
        so; each one exiled from the library is a card removed from it (`libOut`). The exiled
        copies are counted by name (`exile:foe:name`) and their library is shuffled (its known top
        and seen cards are forgotten, `known_library_order`). A copy drawn from a library I have
        not seen is no known copy: I do not know which card it was (`drawnUnseen:foe:name`, filled
        by `unseen_draws`), so naming it exiles only the others. Approximation, flagged on the moves
        (`approximate`): copies in the part of their hand or library the net does not know are
        not searched (no card is assumed there)."""
        from .graph import other

        for t in [t for t in self.net.transitions.values() if t.kind == "cast"]:
            side = str(t.side)
            found = _named_search(self.definitions.get(side, {}).get(str(t.card)) or {})
            if found is None:
                continue
            most, searched, draws = found
            foe = other(side)
            # the walker's reading of the search: a fixed exile and draw, dropped
            t.outputs = [(p, w) for p, w in t.outputs
                         if p not in {f"exile:{foe}", f"libOut:{foe}", f"drawReq:{side}", f"drawReq:{foe}"}]
            t.inputs = [(p, w) for p, w in t.inputs
                        if p not in {f"gy:{foe}", f"hand:{foe}", f"lib:{foe}", f"libSeen:{foe}"}]
            t.provenance = {**t.provenance, "named": None, "shuffles": foe}
            for name in sorted(self.counts.get(foe, {})):
                exiled = self.net.place(f"exile:{foe}:{name}", "card", foe)
                zones = [(zone, f"{zone}:{foe}:{name}") for zone in ("hand", "lib", "gy")
                         if zone in searched and f"{zone}:{foe}:{name}" in self.net.places]
                # the copies of the hand I know of: not those drawn unseen
                drawn = self.net.place(f"drawnUnseen:{foe}:{name}", "rule", foe, conserved=False) \
                    if foe != "me" and "hand" in searched else None
                for first in range(len(zones)):
                    arcs: list[tuple[str, Expr]] = []
                    out: list[tuple[str, Expr]] = []
                    before: list[str] = []  # the zones emptied first, greedily: N less theirs is left
                    for zone, place in zones[first:]:
                        rest: Expr = Lin(float(most), tuple((-1.0, p, False) for p in before), floor=0.0)
                        there = tokens(place)
                        if drawn is not None and f"hand:{foe}:{name}" in before:
                            # (`drawn` may count one that has left the hand since: never more than N)
                            rest = Least(const(float(most)), Lin(
                                float(most), (*((-1.0, p, False) for p in before), (1.0, drawn, False)), floor=0.0))
                        elif drawn is not None and zone == "hand":
                            there = Lin(0.0, ((1.0, place, False), (-1.0, drawn, False)), floor=0.0)
                        taken: Expr = Least(rest, there)
                        arcs += [(place, taken), (f"{zone}:{foe}", taken)]
                        out += [(f"exile:{foe}", taken), (exiled, taken)]
                        if zone == "hand" and draws:
                            out.append((f"drawReq:{foe}", taken))
                        if zone == "lib":
                            # a card out of the library, its own weight object: no mill from the top
                            # (`known_library_order` tells one by its weight), the library is shuffled
                            out.append((f"libOut:{foe}", Least(rest, there)))
                        before.append(place)
                    zone, place = zones[first]
                    suffix = "" if zone == "gy" else f"@{zone}"
                    least = Lin(1.0, ((1.0, drawn, False),)) if drawn is not None and zone == "hand" else const(1)
                    self.net.add(mark_approximate(self.net, replace(
                        t, id=f"{t.id}#named:{name}{suffix}",
                        label=f"{t.label}, naming {name}{'' if zone == 'gy' else ' (' + zone + ')'}",
                        inputs=[*t.inputs, *arcs], guards=[*t.guards, Guard(place, ">=", least)],
                        outputs=[*t.outputs, *out], provenance={**t.provenance, "named": name}),
                        "NamedSearch", "copies in the unknown hand and library are not searched"))

    def owed_pick_moves(self) -> None:
        """A card the other player picks among their own as a move of mine resolves ("each player
        returns a creature card from their graveyard to the battlefield", `owed_picks`): one move
        of theirs per card of their list it may take, an owed choice (`owes`: the search branches
        on each at their AND node), its card entering with its enter triggers (`picked_enters`);
        none when they have no such card (urgent). No step ends before they pick (CR 608.2)."""
        for owed, (edge, source, target, card) in sorted(self.owed_picks.items()):
            owner = owed.split(":")[1]
            base = Transition(f"pick:{owner}:{card}:{owed.rsplit(':', 1)[1]}", "trigger", owner, card,
                              f"{owner} picks for {card}", inputs=[(owed, const(1))],
                              provenance={"card": card, "owes": owed})
            picked = [t for t in self._expand_picked(base, [(edge, source, target)]) if t is not base]
            for t in picked:
                self.net.add(t)
            named = sorted({p for t in picked for p, _ in t.inputs if p.startswith(f"gy:{owner}:")})
            none = [Guard(named[0], "<=", Lin(0.0, tuple((-1.0, p, False) for p in named[1:]), floor=-BIG_GUARD))] \
                if named else []
            self.net.add(Transition(
                f"{base.id}:none", "clear", owner, card, f"{owner} has no card to pick for {card}", urgent=True,
                inputs=[(owed, tokens(owed))], guards=[Guard(owed, ">=", const(1)), *none]))
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.guards.append(Guard(owed, "<=", const(0), ORDER))

    def picked_enters(self, only: Iterable[Transition] | None = None) -> None:
        """A card a pick puts onto the battlefield (returned from a graveyard, put from a hand or
        a library) has its enter triggers there, as when it is cast (`self.etb`): its arcs, and a
        variant per target they choose. Run once every card's triggers are read (`only`: on
        these moves alone)."""
        for t in list(self.net.transitions.values() if only is None else only):
            self._picked_enter(t)

    def _picked_enter(self, t: Transition) -> None:
        """The enter triggers of the cards the move `t` picks onto the battlefield (`picked_enters`):
        `t` is replaced by its variants."""
        name = t.provenance.get("picks")
        if not name or t.provenance.get("entered"):
            return
        # the cards it puts there: one, or each of the X it picks (`name+name`)
        entering: list[tuple[str, list[Any], bool]] = []
        conditioned: list[str] = []
        quiet: list[str] = []
        for card in self._picked_cards(str(t.side), str(name)):
            owner = next((p.split(":")[1] for p, _ in t.outputs
                          if p.split(":")[0] in IDLE_ZONES and p.split(":", 2)[2:] == [card]), None)
            entries = self.etb.get(f"{owner}:{card}") if owner else None
            stolen = next((p.split(":")[1] for p, _ in t.outputs
                           if p.split(":")[0] in IDLE_ZONES and p.split(":", 2)[2:] == [f"stolen:{card}"]), None)
            controller = owner or stolen
            stops, always = self._quiet_places(controller, card if owner else f"stolen:{card}", controller) \
                if controller else ([], False)
            if always:
                continue  # its own static stops its enter triggers (`_quiet_places`)
            quiet += [q for q in stops if q not in quiet]
            if stolen and not entries:
                # another player's card entering under my control: its enter triggers are mine,
                # so what they do to "you" and "an opponent" is seen from my side (CR 603.3a)
                entries = [_mirrored_arcs(entry) for entry in self.etb.get(f"{_other(stolen)}:{card}") or []]
            if entries:
                entering.append((card, entries, stolen is not None))
            for k, ((ins, outs, more), (place, least)) in enumerate(
                    (self.etb_if.get(f"{owner}:{card}") or []) if owner else []):
                # an enter trigger with a condition ("if ..., "): it waits on the stack and
                # does its effect if the condition holds as it resolves, else nothing (CR 603.4)
                conditioned.append(self._pending_enter(str(t.side), card, f"if{k}", ins, outs, more,
                                                       condition=(place, least)))
        if not entering and not conditioned:
            return
        del self.net.transitions[t.id]
        t.provenance = {**t.provenance, "entered": name}
        if quiet:
            # while a suppression is there, the cards enter triggering nothing (`_quiet_places`)
            off, on = self._quiet_guards(quiet)
            self.net.add(replace(t, id=f"{t.id}~quiet", inputs=list(t.inputs), reads=list(t.reads),
                                 outputs=list(t.outputs), guards=[*t.guards, on], resets=list(t.resets),
                                 transfers=list(t.transfers), provenance=dict(t.provenance)))
            t.guards = [*t.guards, off]
        t.outputs += [(place, const(1)) for place in conditioned]
        picks: list[tuple[Mapping[str, Any], str, str]] = []
        for card, entries, theirs in entering:
            for k, (ins, outs, more) in enumerate(entries):
                if more and not theirs:
                    # a trigger with a target: it waits on the stack as its own move (`trig:`),
                    # its targets read on its card's rules once the move has resolved, so it
                    # may take a card entering with it (CR 603.3d), and the move itself has no
                    # target of the trigger's; nor are several cards' targets multiplied in it
                    t.outputs.append((self._pending_enter(str(t.side), card, k, ins, outs, more), const(1)))
                    continue
                t.inputs += list(ins)
                t.outputs += list(outs)
                picks += [(pick, card) for pick in more]  # type: ignore[misc]
        variants = [t]
        for card in dict.fromkeys(card for _, card in picks):  # type: ignore[misc]
            # a target its trigger chooses is read on that card's own rules, not the spell's
            reader = card if card in self.definitions.get(str(t.side), {}) else t.card
            mine = [pick for pick, c in picks if c == card]  # type: ignore[misc]
            variants = [replace(variant, card=t.card) for v in variants
                        for variant in self.expand_picks(replace(v, card=reader), mine)]
        for variant in variants:
            self.net.add(variant)

    def _picked_cards(self, side: str, label: str) -> list[str]:
        """The cards a pick names, one per copy: `a`, or the X a move picks (`a+2xb`, `x_variants`)."""
        from .graph import other

        cards: list[str] = []
        for part in label.split("+"):
            many = re.match(r"(\d+)x(.+)$", part)
            known = self.definitions.get(side, {}) | self.definitions.get(other(side), {})
            if many and part not in known and many.group(2) in known:
                cards += [many.group(2)] * int(many.group(1))
            else:
                cards.append(part)
        return cards

    def _pending_enter(self, side: str, card: str, k: int | str, inputs: list[tuple[str, Expr]],
                       outputs: list[tuple[str, Expr]], picks: list[tuple[Mapping[str, Any], str, str]],
                       condition: tuple[str, float] | None = None) -> str:
        """An enter trigger of `card` put on the stack by a move (`picked_enters`): its place
        `trig:side:card:enter<k>` and, once, its resolution with a variant per target. With a
        `condition` (a place and its least count), it resolves so only where the condition holds,
        and otherwise does nothing (`:unmet`)."""
        place = f"trig:{side}:{card}:enter{k}"
        if place not in self.net.places:
            self.net.place(place, "event", side, "enters")
            base = Transition(
                f"trigger:{side}:{card}:enter{k}", "trigger", side, card, f"{card} trigger (enters)",
                inputs=[(place, const(1)), *inputs], outputs=list(outputs),
                guards=[Guard(condition[0], ">=", const(condition[1]))] if condition else [],
                provenance={"card": card, "path": "enters"})
            for variant in self.expand_picks(base, picks):
                self.net.add(variant)
            if condition:
                self.net.add(Transition(
                    f"trigger:{side}:{card}:enter{k}:unmet", "trigger", side, card, f"{card} trigger (enters, no effect)",
                    inputs=[(place, const(1))], guards=[Guard(condition[0], "<=", const(condition[1] - 1))],
                    provenance={"card": card, "path": "enters", "declined": True}))
        return place

    def graveyard_enter_returns(self) -> None:
        """Resolve each `graveyard_entry` trigger: the card leaves its owner's graveyard (still
        there: a delve or another return may have taken it) and enters attached to the creature
        that entered, in whichever kind that creature now is (the same card, a kind derived from
        it by another Aura), ready or just arrived. An Aura that grants haste readies a creature
        that just arrived. Declined ("you may"), or with the card gone, it does nothing."""
        for side, name, index, place, _where, optional in self.graveyard_entries:
            definition = self.definitions.get(side, {}).get(name) or {}
            haste = "haste" in (self.attached.get(f"{side}:{name}") or {}).get("keywords", set())
            provenance = {"card": name, "ability": index, "path": f"rules[{index}].effects", "zone": "graveyard"}
            gone = Guard(f"gy:{side}:{name}", "<=", const(0))
            for split in sorted(p for p in self.net.places if p.startswith(f"{place}@")):
                entered = split[len(place) + 1:]
                q = next((s for (s, k) in self.net.kinds if k == entered and f"{place}@{k}" == split
                          and f"bf:{s}:{k}" in self.net.places), None)
                card = (self.net.kinds.get((q, entered)) or {}).get("card") if q else None
                label = f"{name} trigger ({entered} enters)"
                self.net.add(Transition(
                    f"trigger:{side}:{name}:{index}@{entered}:{'declined' if optional else 'gone'}", "trigger",
                    side, name, f"{label}: {'declined' if optional else 'not in the graveyard'}",
                    inputs=[(split, const(1))], guards=[] if optional else [gone],
                    provenance={**provenance, "declined": True}))
                if q is None or card is None:
                    continue
                back = [(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))]
                entering = self.enter_arcs(side, name, definition)
                for kind, inputs, reads, outputs in self.attach_arcs.get((side, name)) or []:
                    if (self.net.kinds.get((q, kind)) or {}).get("card") != card or \
                            f"bf:{q}:{kind}" not in {p for p, _ in [*inputs, *reads]}:
                        continue
                    for zone in ("bf", "new"):
                        ins, rds, outs = self._attached_in_zone(q, kind, zone, haste, inputs, reads, outputs)
                        self.net.add(Transition(
                            f"trigger:{side}:{name}:{index}@{entered}^{kind}{'' if zone == 'bf' else '@' + zone}",
                            "trigger", side, name, f"{label}: returns attached to {kind}",
                            inputs=[(split, const(1)), *back, *ins], reads=rds, outputs=[*entering, *outs],
                            provenance={**provenance, "returns": name, "enchants": kind}))

    @staticmethod
    def _attached_in_zone(q: str, kind: str, zone: str, haste: bool, inputs: list[tuple[str, Expr]],
                          reads: list[tuple[str, Expr]], outputs: list[tuple[str, Expr]]) -> tuple[
            list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]]]:
        """The arcs of an Aura's attachment (`attach_arcs`, made on a ready creature) on a
        creature of `kind` in `zone`: one that just arrived stays so (a derived kind arrives in
        `new` too), unless the Aura grants haste, which readies it."""
        if zone == "bf":
            return list(inputs), list(reads), list(outputs)
        ready, new = f"bf:{q}:{kind}", f"new:{q}:{kind}"
        ins = [(new if p == ready else p, w) for p, w in inputs]
        rds = [(p, w) for p, w in reads if p != ready]
        outs = list(outputs)
        if any(p == ready for p, _ in reads):
            if haste:
                ins.append((new, const(1)))
                outs.append((ready, const(1)))
            else:
                rds.append((new, const(1)))
        elif not haste:
            outs = [(f"new:{p[3:]}" if p.startswith(f"bf:{q}:") else p, w) for p, w in outs]
        return ins, rds, outs

    def exile_instead(self) -> None:
        """A card that reaches a graveyard while that graveyard is replaced by exile (`gyExile`)
        goes on to exile at once, before anything else fires."""
        for q in sorted(self.gy_exile):
            for card in sorted(self.definitions[q]):
                if f"gy:{q}:{card}" not in self.net.places:
                    continue
                self.net.add(Transition(
                    f"exileInstead:{q}:{card}", "replacement", q, card, f"{card} is exiled instead",
                    inputs=[(f"gy:{q}:{card}", const(1)), (f"gy:{q}", const(1))],
                    guards=[Guard(f"gyExile:{q}", ">=", const(1))], outputs=[(f"exile:{q}", const(1))],
                    urgent=True, provenance={"card": card, "path": "replaceGraveyardDestination"}))

    def own_discards_named(self) -> None:
        """"Discard a card" of the effect's controller's own choice (not a cost, which
        `discard_variants` names): one move per card of theirs, which goes from their hand to their
        graveyard by name. The unnamed move stays, for a hand the net cannot name. A move whose
        discard `_named_discards` already named (`discardNamed`) is left as it is."""
        for t in list(self.net.transitions.values()):
            side = t.side
            if side is None or t.provenance.get("discards") or t.provenance.get("discardNamed"):
                continue
            arc = next((w for p, w in t.outputs if p == f"discarded:{side}"), None)
            if not (isinstance(arc, Least) and arc.a.constant() == 1.0
                    and isinstance(arc.b, Lin) and [term[1] for term in arc.b.terms] == [f"hand:{side}"]):
                continue
            for card in sorted(self.definitions.get(side, {})):
                if f"hand:{side}:{card}" not in self.net.places:
                    continue
                self.net.add(replace(
                    t, id=f"{t.id}-{card}", label=f"{t.label}, discarding {card}",
                    inputs=[*t.inputs, (f"hand:{side}:{card}", const(1))], reads=list(t.reads),
                    resets=list(t.resets), transfers=list(t.transfers), guards=list(t.guards),
                    outputs=[*t.outputs, (self.net.place(f"gy:{side}:{card}", "card", side), const(1))],
                    provenance={**t.provenance, "discards": card}))

    def target_controller_draws(self) -> None:
        """"The controller of the chosen target draws N" (a `drawCards` whose player is the
        controller of a `chosenTarget`): only the chosen permanent's controller draws. The walker
        reads the player as either side; a move aimed at one permanent (its `targetKind`) keeps
        that side's draw."""
        from .graph import other

        for t in self.net.transitions.values():
            aimed = t.provenance.get("targetKind")
            if t.side is None or not aimed or not t.provenance.get("targetId"):
                continue
            rules = (self.definitions.get(t.side, {}).get(str(t.card)) or {}).get("rules") or []
            rule = _node_at(rules, str(t.provenance.get("path") or ""))
            # a cast's path is its mana cost: the card's spell abilities
            effects = [e for r in ([rule] if isinstance(rule, Mapping) and "effects" in rule else
                                   [r for r in rules if isinstance(r, Mapping) and r.get("kind") == "spellAbility"]
                                   if t.kind == "cast" else [])
                       for e in r.get("effects") or []]
            draws = [e for e in effects if isinstance(e, Mapping) and e.get("kind") == "drawCards"
                     and (e.get("player") or {}).get("kind") == "controllerOf"
                     and ((e.get("player") or {}).get("object") or {}).get("kind") == "chosenTarget"
                     and ((e.get("player") or {}).get("object") or {}).get("id") == t.provenance.get("targetId")]
            if draws:
                gone = f"drawReq:{other(str(aimed[0]))}"
                t.outputs = [arc for arc in t.outputs if arc[0] != gone]

    def dredges(self) -> None:
        """Dredge N (CR 702.52): a draw of its owner's may be replaced by milling N cards and
        returning the card with dredge from the graveyard to hand; only with N cards in the
        library. A mill as any other (`milled_names`, `known_library_order` name the cards)."""
        for side in self.net.players:
            if f"drawReq:{side}" not in self.net.places:
                continue
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                count = next((_number((rule.get("ability") or {}).get("count", {}).get("value"))
                              for rule in definition.get("rules") or [] if isinstance(rule, Mapping)
                              and rule.get("kind") == "keywordAbility"
                              and (rule.get("ability") or {}).get("kind") == "dredge"), 0.0)
                if count < 1:
                    continue
                milled = const(count)
                self.net.add(Transition(
                    f"dredge:{side}:{name}", "dredge", side, name, f"{side} dredges {name} ({int(count)})",
                    inputs=[(f"drawReq:{side}", const(1)), (f"lib:{side}", milled),
                            (self.net.place(f"gy:{side}:{name}", "card", side), const(1)), (f"gy:{side}", const(1))],
                    outputs=[(f"libOut:{side}", milled), (f"gy:{side}", milled),
                             (f"hand:{side}", const(1)), (f"hand:{side}:{name}", const(1))],
                    provenance={"card": name, "path": "dredge"}))

    def unseen_draws(self) -> None:
        """A draw of the opponent's from a library I have not seen (CR 121.1): I cannot know the
        card, so the draw may be any card of its list, each a draw of its own, or a card the list
        does not hold (`draw:side@unseen`, first: a card in hand with no name). The search makes a
        chance node of draws of different cards, and a proof must answer every one of them (the
        worst card for me). No copies are counted, so the opponent may draw a card more often than
        it has copies (one exiled by name, `exile:side:name`, included): more choices for it,
        never fewer. The list is not one to trust: it may be a guess from the cards seen
        (`net_planner` gives one copy of each), and a proof that needs the card drawn to be one of
        those is none. What it drew is hidden from me: a move of mine that names a card does not
        count it (`drawnUnseen:side:name`, `named_searches`). Its cards seen on top are
        drawn first (`known_library_order`). Each draw fires the triggers on that player's draws
        (`player_signals` ran before these moves were made)."""
        for side in self.net.players:
            if side == "me" or f"drawReq:{side}" not in self.net.places:
                continue
            library, seen = f"lib:{side}", f"libSeen:{side}"
            names = sorted(self.definitions.get(side, {}))
            unseen = Guard(seen, "<=", Lin(-1.0, ((1.0, library, False),), floor=-1e9))
            known = [Guard(f"known:{side}", "<=", const(0), "order")] if f"known:{side}" in self.net.places else []
            names = [name for name in names if not _is_type(self.definitions[side][name], "Token")]
            if names:
                self.net.add(Transition(
                    f"draw:{side}@unseen", "draw", side, None, f"{side} draws a card I have not seen",
                    inputs=[(f"drawReq:{side}", const(1)), (library, const(1))], guards=[unseen, *known],
                    outputs=[(f"hand:{side}", const(1)), (f"libOut:{side}", const(1)),
                             *self.signal(f"cardDrawn:{side}")],
                    provenance={"unseen": True}))
            for t in self.net.transitions.values():
                # a card I know to be in the library, but not on its top: I do not see it drawn either
                hidden = f"drawnUnseen:{side}:{t.card}"
                if t.kind == "draw" and t.side == side and not t.provenance.get("knownTop") and \
                        hidden in self.net.places:
                    t.outputs.append((hidden, const(1)))
            for name in names:
                hidden = f"drawnUnseen:{side}:{name}"
                self.net.add(Transition(
                    f"draw:{side}:{name}@unseen", "draw", side, name, f"{side} draws {name} (unseen)",
                    inputs=[(f"drawReq:{side}", const(1)), (library, const(1))],
                    guards=[unseen, *known],
                    outputs=[(f"hand:{side}", const(1)), (f"libOut:{side}", const(1)),
                             (self.net.place(f"hand:{side}:{name}", "card", side), const(1)),
                             *([(hidden, const(1))] if hidden in self.net.places else []),
                             *self.signal(f"cardDrawn:{side}")],
                    provenance={"card": name, "unseen": True}))

    def draws_at_once(self) -> None:
        """A draw a step, spell or ability asks for (`drawReq`) happens as it is asked (CR 121.1,
        608.2): no step ends while one waits, so a draw is not placed at every later step."""
        waits = [Guard(f"drawReq:{q}", "<=", const(0), ORDER) for q in self.net.players
                 if f"drawReq:{q}" in self.net.places]
        # the target of a fused spell's later half is chosen as it is cast (`_fused_half`)
        waits += [Guard(place, "<=", const(0), ORDER) for place in sorted(self._fuse_choices)]
        for t in self.net.transitions.values():
            if t.kind == "pass":
                t.guards.extend(waits)

    def draws_atomic(self) -> None:
        """The cards one request asks a player to draw are drawn as one event (CR 121.2, 608.2c:
        "draw two cards" is not a draw, another move, then a draw): once the first card of a
        request is drawn, no other move is made until the request is done. Each move that spends
        a draw request of a player (a draw, a dredge in its place) marks `drawing:{player}`; while
        it is marked, every other move that is not urgent waits for the request to be done (no
        card asked of that player), and clears the mark as it is made. Before the first card, the
        request waits only for the passes (`draws_at_once`). Run last: every move is made."""
        locks: list[tuple[str, str]] = []
        for q in self.net.players:
            request = f"drawReq:{q}"
            if request not in self.net.places:
                continue
            drawers = [t for t in self.net.transitions.values()
                       if not t.urgent and any(p == request for p, _ in t.inputs)]
            if not drawers:
                continue
            lock = self.net.place(f"drawing:{q}", "rule", q)
            for t in drawers:
                t.outputs.append((lock, const(1)))
            locks.append((request, lock))
        if not locks:
            return
        # the request done (none asked) while the mark is on: request <= big * (1 - mark), at least 0
        big = 1e6
        waits = [Guard(request, "<=", Lin(big, ((-big, lock, False),)), ORDER) for request, lock in locks]
        for t in self.net.transitions.values():
            if t.urgent or t.kind == "order" or any(p.startswith("drawReq:") for p, _ in t.inputs):
                continue
            t.guards.extend(waits)
            t.resets += [lock for _, lock in locks]

    def discard_requests(self) -> None:
        """A discard a spell or ability asks of a target player (`discardReq`, or `discardUnless`
        with a way out) happens as it resolves, after its draws (CR 608.2c: in the order written),
        one card at a time; no step ends while one waits. The discarding player picks the cards
        (CR 701.9a). Mine by name: one move per card of my list, from `hand:me:<card>` to my
        graveyard by name. An unnamed move covers a card the net cannot name (forced when no card
        is named), and a forced one ends the request on an empty hand. The opponent's hand is
        hidden: their discard is forced and unnamed (their named cards stay), as many as the hand
        holds up to the count. With a way out ("unless you discard a land"), I may instead discard
        one card the filter accepts while the whole count still waits."""
        requests = sorted(p for p in self.net.places if p.startswith("discardReq:")) + sorted(self.discard_unless)
        waits = [Guard(place, "<=", const(0), ORDER) for place in requests]
        for place in requests:
            q = self.discard_unless[place][0] if place in self.discard_unless else place.split(":", 1)[1]
            hand = f"hand:{q}"
            after = [Guard(f"drawReq:{q}", "<=", const(0), ORDER)] if f"drawReq:{q}" in self.net.places else []
            tag = "" if place.startswith("discardReq:") else f"@{place.split(':', 1)[1].rsplit(':', 1)[0]}"
            base = f"discard:{q}{tag}"
            moved = [(f"gy:{q}", const(1)), (f"discarded:{q}", const(1))]
            prov = {"request": place}
            self.net.add(Transition(
                f"{base}:none", "discard", q, None, f"{q} has no card left to discard",
                inputs=[(place, const(1))], guards=[Guard(hand, "<=", const(0)), *after], urgent=True,
                provenance=dict(prov)))
            if q != "me":
                self.net.add(Transition(
                    base, "discard", q, None, f"{q} discards a card", inputs=[(place, const(1)), (hand, const(1))],
                    outputs=list(moved), guards=list(after), urgent=True, provenance=dict(prov)))
                continue
            names = [c for c in sorted(self.definitions.get(q, {})) if f"hand:{q}:{c}" in self.net.places]
            hidden = Guard(hand, ">=", Lin(1.0, tuple((1.0, f"hand:{q}:{c}", False) for c in names)))
            unnamed = dict(inputs=[(place, const(1)), (hand, const(1))], outputs=list(moved), provenance=dict(prov))
            self.net.add(Transition(  # no named card in hand: no choice
                f"{base}:hidden", "discard", q, None, f"{q} discards a card the net does not name",
                guards=[hidden, *(Guard(f"hand:{q}:{c}", "<=", const(0)) for c in names), *after], urgent=True,
                **unnamed))  # type: ignore[arg-type]
            if names:
                self.net.add(Transition(
                    f"{base}:hidden?", "discard", q, None, f"{q} discards a card the net does not name",
                    guards=[hidden, *after], **unnamed))  # type: ignore[arg-type]
            if place.startswith("discardReq:"):
                self._named_request_discards(place, q, names)
            way_out = self.discard_unless.get(place)
            for c in names:
                named_in = [(hand, const(1)), (f"hand:{q}:{c}", const(1))]
                named_out = [*moved, (self.net.place(f"gy:{q}:{c}", "card", q), const(1))]
                self.net.add(Transition(
                    f"{base}:{c}", "discard", q, c, f"{q} discards {c}", inputs=[(place, const(1)), *named_in],
                    outputs=list(named_out), guards=list(after), provenance={**prov, "discards": c}))
                if way_out is not None and self._matches(self.definitions[q][c], way_out[2]):
                    # the way out: this one card for the whole count, before any other is discarded
                    self.net.add(Transition(
                        f"{base}:{c}~instead", "discard", q, c, f"{q} discards {c} instead",
                        inputs=[(place, way_out[1]), *named_in], outputs=list(named_out), guards=list(after),
                        provenance={**prov, "discards": c, "instead": True}))
        for t in self.net.transitions.values():
            if t.kind == "pass" or t.kind in PRIORITY_MOVES and t.side is not None or \
                    t.kind == "trigger" and not t.urgent:
                # the discards are made as the effect resolves: no player gets priority (CR
                # 608.2) until the last one, so no land, cast, activation or tap comes between,
                # and a trigger on one of them goes on the stack after the last (CR 603.3)
                t.guards.extend(waits)

    def _named_request_discards(self, place: str, q: str, names: list[str]) -> None:
        """A move that asks one card of my hand (`discardReq`) and draws me no card has nothing to
        wait for: the move names the card at once, one
        variant per card of my list held in hand (`~discard:<card>`, from `hand:me:<card>` to my
        graveyard by name), and `~discard:none` for an empty hand. The move itself, which leaves
        the request to `discard_requests`, stays for a hand holding a card the net does not name
        (the hidden-card fallback)."""
        if not names:
            return
        hand = f"hand:{q}"
        named = Lin(1.0, tuple((1.0, f"hand:{q}:{c}", False) for c in names))
        for t in list(self.net.transitions.values()):
            asks = [w for p, w in t.outputs if p == place]
            if len(asks) != 1 or asks[0].constant() != 1.0 or "~discard:" in t.id or any(
                    p in {f"drawReq:{q}", hand} for p, _ in t.outputs):
                continue
            kept = [(p, w) for p, w in t.outputs if p != place]
            marked = {**t.provenance, "discardNamed": q}
            self.net.add(replace(
                t, id=f"{t.id}~discard:none", inputs=list(t.inputs), reads=list(t.reads), outputs=list(kept),
                resets=list(t.resets), transfers=list(t.transfers), provenance=dict(marked),
                guards=[*t.guards, Guard(hand, "<=", const(0))]))
            for c in names:
                self.net.add(replace(
                    t, id=f"{t.id}~discard:{c}", label=f"{t.label}, {q} discarding {c}",
                    inputs=[*t.inputs, (hand, const(1)), (f"hand:{q}:{c}", const(1))], reads=list(t.reads),
                    outputs=[*kept, (f"gy:{q}", const(1)), (f"discarded:{q}", const(1)),
                             (self.net.place(f"gy:{q}:{c}", "card", q), const(1))],
                    resets=list(t.resets), transfers=list(t.transfers), provenance={**marked, "discards": c},
                    guards=list(t.guards)))
            # the move itself: a hidden card in hand
            t.guards = [*t.guards, Guard(hand, ">=", named)]
            t.provenance = {**t.provenance, "discardNamed": q}

    def library_seen_leaves(self) -> None:
        """The cards a player has seen on top of their library (`libSeen`) are
        the first to leave it: a move that takes cards from the library (a draw, a mill) takes
        as many from the seen ones, down to none. Run once every transition exists."""
        for t in self.net.transitions.values():
            for side in self.net.players:
                library, seen = f"lib:{side}", f"libSeen:{side}"
                taken = [w for p, w in t.inputs if p == library]
                if not taken or any(p == library for p, _ in t.outputs) or any(p == seen for p, _ in t.inputs):
                    continue
                t.inputs.append((seen, Least(taken[0], tokens(seen))))

    def milled_names(self) -> None:
        """A mill (cards from a library to its owner's graveyard) also moves the named card when
        the library left holds that name only: the milled cards are then known (the draws keep
        every outcome; a mill is no choice, so a library of several names moves none by name).
        Run once every transition exists."""
        big = 1e6
        named = {side: [p.split(":", 2)[2] for p in self.net.places if p.startswith(f"lib:{side}:")]
                 for side in self.net.players}
        for t in self.net.transitions.values():
            if t.kind == "draw":
                continue
            for side in self.net.players:
                library, yard = f"lib:{side}", f"gy:{side}"
                taken = [w for p, w in t.inputs if p == library]
                # a mill: what leaves the library (the same weight) reaches the graveyard, or the
                # part of it the move does not exile
                reached = next((w for p, w in t.outputs if taken and p == yard
                                and (w is taken[0] or library in w.places())), None)
                if reached is None:
                    continue
                names = named[side]
                if any(p.startswith(f"{library}:") for p, _ in t.inputs):
                    continue  # a move that names its card already
                for name in names:
                    # big while the library holds `name` only (no copy of another name that may
                    # be left) and no card on top is known (those are named by
                    # `known_library_order`), else 0
                    only = Lin(big, ((big, f"{library}:{name}", False), (-big, library, False),
                                     (-big, f"known:{side}", False),
                                     *((-big * big, f"{library}:{other}", False) for other in names if other != name)))
                    moved = Least(taken[0], only)
                    t.inputs.append((f"{library}:{name}", moved))
                    t.outputs.append((self.net.place(f"{yard}:{name}", "card", side),
                                      moved if reached is taken[0] else Least(reached, only)))

    def _rules_of(self, t: Transition) -> list[Mapping[str, Any]]:
        """The rules whose effects a move does: its own, or a cast's spell abilities."""
        rules = (self.definitions.get(str(t.side), {}).get(str(t.card)) or {}).get("rules") or []
        rule = _node_at(rules, str(t.provenance.get("path") or ""))
        # a cast's path is its mana cost: the card's spell abilities
        return [rule] if isinstance(rule, Mapping) and "effects" in rule else \
            [r for r in rules if isinstance(r, Mapping) and r.get("kind") == "spellAbility"] if t.kind == "cast" else []

    def _library_reordered(self, t: Transition) -> str | None:
        """"shuffle" when the move's rule shuffles its controller's library for sure, "order" when
        it puts cards of it back in an order its controller chooses or may shuffle it ("look at
        the top N, put them back in any order, you may shuffle"), else None."""
        found = self._rules_of(t)
        mine = {"controllerOf", "ownerOf", "you"}
        out: str | None = None
        for r in found:
            # cards looked at that go back, on top or to the bottom, chosen or not
            looks = any(effect.get("kind") in LOOKS or (effect.get("value") or {}).get("kind") in LOOKS
                        for effect, _ in _library_effects(r.get("effects")) if isinstance(effect.get("value") or {}, Mapping))
            for effect, optional in _library_effects(r.get("effects")):
                zone = effect.get("zone") or effect.get("to") or {}
                if not isinstance(zone, Mapping) or zone.get("kind") != "library" or \
                        (zone.get("player") or {}).get("kind") not in mine:
                    continue
                if effect.get("kind") == "shuffleZone" and not optional:
                    return "shuffle"
                if effect.get("kind") == "shuffleZone" or \
                        (effect.get("kind") == "moveCards" and (effect.get("order") or looks)):
                    out = "order"
        return out

    def known_library_picks(self) -> None:
        """What a card taken out of my library by name may rest on. A search (CR 701.19) finds any
        card that is there: a copy surely left, when some cards left the library unnamed (a mill
        of unknown cards: the copies by name are then more than the cards left). A card taken
        among the top N looked at (`lookedAt`) is one of those N: the known top ones, or any card
        when the library holds no more than N. And a move that reveals cards until some are found,
        or takes those of a kind among the top ones, gives a number of cards the net averages:
        marked `averaged`, no proof plays it (`ChildGenerator.my_children`). Mine only: a pick of
        the opponent's is left as free as it can be. Run once every transition exists."""
        library = "lib:me"
        names = sorted(p.split(":", 2)[2] for p in self.net.places if p.startswith(f"{library}:"))
        for t in self.net.transitions.values():
            if t.side != "me":
                continue
            if self._reveals_averaged(t):
                t.provenance = {**t.provenance, "averaged": True}
            name = t.provenance.get("picks")
            if t.kind == "draw" or name not in names or not any(p == f"{library}:{name}" for p, _ in t.inputs):
                continue
            others = tuple((1.0, f"{library}:{other}", False) for other in names if other != name)
            # copies of it >= 1 + the copies by name - the cards left: the others <= the cards left - 1
            t.guards.append(Guard(library, ">=", Lin(1.0, others), ORDER))
            looked = t.provenance.get("lookedAt")
            if looked is not None:
                tops = tuple((BIG_GUARD, f"top:me:{depth}:{name}", False)
                             for depth in range(1, min(int(looked), self.known_depth) + 1))
                t.guards.append(Guard(library, "<=", Lin(float(looked), tops), ORDER))

    def _reveals_averaged(self, t: Transition) -> bool:
        """Whether a move's rule shows the top cards of a library in a number, or takes a number of
        them, that the net only averages (`AVERAGED`)."""
        rules = (self.definitions.get(str(t.side), {}).get(str(t.card)) or {}).get("rules") or []
        at = re.match(r"rules\[(\d+)\]", str(t.provenance.get("path") or ""))
        indexes = [int(at.group(1))] if at and t.kind != "cast" else \
            [i for i, r in enumerate(rules) if isinstance(r, Mapping) and r.get("kind") == "spellAbility"] \
            if t.kind == "cast" else []
        return any((edge.get("quantity") or {}).get("kind") in AVERAGED
                   for i in indexes for edge in self.edges.get(f"ability:{t.side}:{t.card}:{i}", ())
                   if isinstance(edge.get("quantity") or {}, Mapping))

    def _split(self, t: Transition, suffix: str, guards: Sequence[Guard], **changes: Any) -> Transition:
        """Another way `t` goes, under `guards`: a move of its own (`suffix`), resolved from the
        stack where `t` is."""
        fields: dict[str, Any] = {name: list(getattr(t, name)) for name in
                                  ("inputs", "reads", "outputs", "transfers", "resets")}
        way = self.net.add(replace(t, id=f"{t.id}@{suffix}", guards=[*t.guards, *guards],
                                   provenance=dict(t.provenance), **{**fields, **changes}))
        for steps in self.net.resolvers.values():
            at = next((i for i, step in enumerate(steps) if step is t), None)
            if at is not None:
                steps.insert(at + 1, way)
        return way

    def _order_looked_at(self, t: Transition, count: int, names: list[str], stack: list[list[str]],
                         forget: list[str], gone: str) -> None:
        """My move `t` looks at the top `count` cards of my library and puts them back in the order
        I choose. When I know which cards they are, they wait for that order (`ordered:me`, their
        number, `ordered:me:name`), which my next moves give (`_order_moves`): all that is left,
        when it holds no more than `count`, else the known top ones, those under them staying
        known. Otherwise which cards I see is not known beforehand, and neither is the next draw
        (so for more cards than the net keeps in order). One way per case, never two at once."""
        library, known, ordered = "lib:me", "known:me", "ordered:me"
        copies = tuple((1.0, f"{library}:{name}", False) for name in names)
        most = min(count, len(stack))
        deeper = Guard(library, ">=", const(most + 1), ORDER)
        whole = Guard(library, "<=", const(most), ORDER)
        if t.kind == "cast" and not _is_type(self.definitions.get("me", {}).get(str(t.card)) or {}, "Instant"):
            # a draw still asked for as a sorcery is cast is of a spell resolved before it
            t.guards.append(Guard("drawReq:me", "<=", const(0), ORDER))
        if not _waits_for_order(t):  # a trigger of mine that looks: the cards of a look before it first
            t.guards.append(Guard(ordered, "<=", const(0), ORDER))
        if most == count:
            self._split(
                t, "top", [Guard(known, ">=", const(count), ORDER), deeper],
                outputs=[*t.outputs, (ordered, const(count)), *(
                    (f"{ordered}:{name}", Lin(0.0, tuple((1.0, level[i], False) for level in stack[:count])))
                    for i, name in enumerate(names))],
                transfers=[*t.transfers, *((place, gone) for level in stack[:count] for place in level)],
                resets=[*t.resets, gone])
        self._split(t, "unknown", [deeper, *([Guard(known, "<=", const(count - 1), ORDER)] if most == count else [])],
                    resets=[*t.resets, *forget])
        # some cards left it unnamed, or it holds some I cannot name: which ones it holds is not known
        self._split(t, "unnamed", [whole, Guard(library, "<=", Lin(-1.0, copies, floor=-1.0), ORDER)],
                    resets=[*t.resets, *forget])
        self._split(t, "nameless", [whole, Guard(library, ">=", Lin(1.0, copies), ORDER)], resets=[*t.resets, *forget])
        t.guards += [whole, Guard(library, ">=", Lin(0.0, copies), ORDER), Guard(library, "<=", Lin(0.0, copies), ORDER)]
        t.outputs += [(ordered, tokens(library)), (known, tokens(library)),
                      *((f"{ordered}:{name}", tokens(f"{library}:{name}")) for name in names)]
        t.resets += forget

    def _order_moves(self, names: list[str], stack: list[list[str]]) -> None:
        """The order I give the cards I looked at (`_order_looked_at`), as the look resolves: one
        move per card, the deepest first (`order:me:name@depth`, `ordered:me` cards being left), so
        cards of one name are one. The last card left goes on top by itself. My other moves and the
        passes wait for it: no draw, nor any answer to what follows, comes before the whole order."""
        for depth, level in enumerate(stack, 1):
            here = [Guard("ordered:me", op, const(depth), ORDER) for op in (">=", "<=")]
            for name, place in zip(names, level, strict=True):
                self.net.add(Transition(
                    f"order:me:{name}@{depth}", "order", "me", name, f"{name} put back {depth} deep", urgent=depth == 1,
                    inputs=[("ordered:me", const(1)), (f"ordered:me:{name}", const(1))], guards=list(here),
                    outputs=[(place, const(1))], provenance={"orders": name, "depth": depth}))

    def orders_first(self) -> None:
        """No player's priority while the cards looked at wait for their order (CR 608.2): my moves,
        my draws and the passes wait (`_waits_for_order`). Run once every move is made."""
        if "ordered:me" in self.net.places:
            for t in self.net.transitions.values():
                if _waits_for_order(t):
                    t.guards.append(Guard("ordered:me", "<=", const(0), ORDER))

    def known_library_order(self) -> None:
        """The cards a player knows on top of their library, in order (`top:side:depth:name`,
        `known_depth` deep, `known:side` of them; the reader fills them from the Engine's ordered
        library): a draw takes the known top card as itself (CR 121.1), the next one rising to the
        top; with none known, a draw is the chance it was, however many cards of the library I
        have seen (the names left are no order). The cards I look at and put back in the order I choose
        become known too, that order being a move of mine as the look resolves (`_order_looked_at`,
        `_order_moves`): the draws after it are certain. The net then keeps as many cards known as
        the longest look, up to `KNOWN_DEPTH_CAP`. A move that takes a set number of cards from
        the top (a mill) moves the known ones up by that many; one that takes a card from anywhere
        in the library (a search, then a shuffle, CR 701.20) or an unset number forgets the order,
        and a search forgets the seen cards too (`libSeen`); so does a card milled from, or put on,
        cards that still wait for their order. Run once every transition exists."""
        for side in self.net.players:
            library = f"lib:{side}"
            names = sorted(p.split(":", 2)[2] for p in self.net.places if p.startswith(f"{library}:"))
            if not names:
                continue
            known = self.net.place(f"known:{side}", "rule", side)
            moves = list(self.net.transitions.values())
            looks: dict[str, int] = {}
            """My moves that let me order the top cards, and how many (`_library_seen`)."""
            for t in moves:
                top_cards = next((w.a.constant() for p, w in t.outputs
                              if p == f"libSeen:{side}" and isinstance(w, Least)), None)
                # a limited move is counted by its id: it goes one way only, the order forgotten
                if top_cards and side == t.side == "me" and t.max_fires is None and self._library_reordered(t) != "shuffle" \
                        and not any(p == library for p, _ in t.inputs):
                    looks[t.id] = int(top_cards)
            depth_of = max(self.known_depth, min(KNOWN_DEPTH_CAP, max(looks.values(), default=0)))
            stack = [[self.net.place(f"top:{side}:{depth}:{name}", "rule", side) for name in names]
                     for depth in range(1, depth_of + 1)]
            gone = self.net.place(f"topGone:{side}", "rule", side)

            def shift(k: int, stack: list[list[str]] = stack, gone: str = gone, width: int = len(names),
                      depth_of: int = depth_of) -> tuple[list[tuple[str, str]], list[str]]:
                """The known cards moved up by `k`: the top `k` leave, the rest rise."""
                transfers = [(place, gone) for level in stack[:k] for place in level]
                transfers += [(stack[depth + k][i], stack[depth][i]) for depth in range(depth_of - k)
                              for i in range(width)]
                return transfers, [gone]

            forget = [place for level in stack for place in level] + [known]
            ordered = f"ordered:{side}"
            unordered: list[Guard] = []
            if looks:
                self.net.place(ordered, "rule", side)
                forget += [ordered, *(self.net.place(f"{ordered}:{name}", "rule", side) for name in names)]
                unordered = [Guard(ordered, "<=", const(0), ORDER)]

            def apart(t: Transition, ordered: str = ordered, unordered: list[Guard] = unordered,
                      forget: list[str] = forget) -> Transition | None:
                """`t` made while cards I looked at wait for their order, all of them forgotten, `t`
                itself being the move made while none does; None when that is never so."""
                if not unordered or _waits_for_order(t):
                    return None
                if t.max_fires is not None:  # counted by its id: one way only, the order forgotten
                    t.resets += forget
                    return None
                way = self._split(t, "ordered", [Guard(ordered, ">=", const(1), ORDER)], resets=[*t.resets, *forget])
                t.guards += unordered
                return way

            for t in moves:
                if t.id in looks:
                    self._order_looked_at(t, looks[t.id], names, stack, forget, gone)
                    continue
                top = t.provenance.get("toTop")
                if top in names and any(p == library for p, _ in t.outputs):
                    # a card put on top of the library: the known cards one deeper, it the known top,
                    # and one more seen card on top (`libSeen`): one known card pushed past
                    # `KNOWN_DEPTH` is still seen, a library seen whole stays seen whole
                    seen = (self.net.place(f"libSeen:{side}", "rule", side, conserved=False), const(1))
                    limited = t.max_fires is not None
                    way = apart(t)
                    if way is not None:
                        way.outputs += [(stack[0][names.index(str(top))], const(1)), (known, const(1)), seen]
                    if unordered and limited and not _waits_for_order(t):
                        t.outputs += [(stack[0][names.index(str(top))], const(1)), (known, const(1)), seen]
                        continue
                    t.transfers += [(place, gone) for place in stack[-1]]
                    t.transfers += [(stack[depth][i], stack[depth + 1][i]) for depth in range(depth_of - 2, -1, -1)
                                    for i in range(len(names))]
                    t.resets.append(gone)
                    t.outputs += [(stack[0][names.index(str(top))], const(1)),
                                  (known, Least(const(1), Lin(float(depth_of), ((-1.0, known, False),), floor=0.0))),
                                  seen]
                    continue
                reordered = self._library_reordered(t) if t.side == side else None
                if reordered:
                    # its controller puts the top cards back in an order of their choice, or
                    # shuffles: which card is on top is no longer known (`libSeen` stays for a
                    # reorder, the same cards still on top)
                    t.resets += [*forget, *([f"libSeen:{side}"] if reordered == "shuffle" else [])]
                elif t.provenance.get("shuffles") == side:
                    # another player's spell shuffles this library (`named_searches`)
                    t.resets += [*forget, f"libSeen:{side}"]
                    continue
                taken = [w for p, w in t.inputs if p == library]
                if not taken or any(p == library for p, _ in t.outputs):
                    continue
                if t.kind == "draw":
                    name = next((p.split(":", 2)[2] for p, _ in t.inputs if p.startswith(f"{library}:")), None)
                    if name is not None:
                        transfers, resets = shift(1)
                        self._split(t, "top", [],
                                    inputs=[*t.inputs, (stack[0][names.index(name)], const(1)), (known, const(1))],
                                    transfers=[*t.transfers, *transfers], resets=[*t.resets, *resets],
                                    label=f"{t.label} (the known top card)")
                        self.net.transitions[f"{t.id}@top"].provenance["knownTop"] = True
                    # the chance: nothing known on top
                    t.guards.append(Guard(known, "<=", const(0), ORDER))
                    continue
                milled = any(p == f"gy:{side}" and w is taken[0] for p, w in t.outputs) or \
                    any(p == f"libOut:{side}" and w is taken[0] for p, w in t.outputs)
                count = taken[0].a if isinstance(taken[0], Least) else taken[0]
                fixed = int(count.const) if isinstance(count, Lin) and not count.terms else 0
                picked = t.provenance.get("picks") in names
                if milled and fixed >= 1 and not reordered and not picked:
                    apart(t)
                    k = min(fixed, depth_of)
                    if any(p == f"gy:{side}" for p, _ in t.outputs):
                        # the known cards among those milled reach the graveyard as themselves; when
                        # some of them are exiled instead (a choice), which ones is not known
                        whole = any(p == f"gy:{side}" and w is taken[0] for p, w in t.outputs)
                        for level in stack[:k]:
                            for i, place in enumerate(level):
                                card = names[i]
                                t.inputs.append((f"{library}:{card}", tokens(place)))
                                if whole:
                                    t.outputs.append((self.net.place(f"gy:{side}:{card}", "card", side), tokens(place)))
                    transfers, resets = shift(k)
                    t.inputs.append((known, Least(const(float(k)), tokens(known))))
                    t.transfers += transfers
                    t.resets += resets
                elif milled and not picked:
                    t.resets += forget
                else:  # a card picked from the library: it is shuffled after
                    t.resets += [*forget, f"libSeen:{side}"]
            if looks:
                self._order_moves(names, stack[:max(looks.values())])

    def unnamed_library_draws(self) -> None:
        """A draw of mine from a library that holds more cards than the copies I can name (a list
        that is not complete): the card may be one of those, a card in hand with no name, so a
        draw is not sure to be the one name left."""
        library = "lib:me"
        copies = tuple((1.0, p, False) for p in sorted(self.net.places) if p.startswith(f"{library}:"))
        if not copies or "drawReq:me" not in self.net.places:
            return
        empty = [Guard("known:me", "<=", const(0), ORDER)] if "known:me" in self.net.places else []
        self.net.add(Transition(
            "draw:me@unnamed", "draw", "me", None, "me draws a card I cannot name",
            inputs=[("drawReq:me", const(1)), (library, const(1)), ("libSeen:me", Least(const(1), tokens("libSeen:me")))],
            guards=[Guard(library, ">=", Lin(1.0, copies), ORDER), *empty],
            outputs=[("hand:me", const(1)), ("libOut:me", const(1)), *self.signal("cardDrawn:me")],
            provenance={"unnamed": True}))

    def until_returns(self) -> None:
        """A card exiled until its source leaves the battlefield (CR 610.3a) returns under its
        owner's control as soon as no copy of the source is there, whatever took it away (it died,
        was exiled, returned to hand or sacrificed): an urgent move read on the source's absence,
        not on the move that took it. It is a new object (CR 400.7), untapped and just arrived, and
        its enter triggers fire (`_picked_enter`). Which copy of a source holds which card is not
        told apart: with two copies, the cards wait for the last one to leave. An Aura is not
        returned (it would be attached as it enters): it stays in exile."""
        for place in sorted(self.until_links):
            _, side, card, q, name = place.split(":", 4)
            definition = self.definitions.get(q, {}).get(name)
            if definition is None or _is_type(definition, "Aura") or \
                    "Aura" in str(definition.get("typeLine") or ""):
                self.net.unclassified["untilSourceLeaves:notReturned"] += 1
                continue
            t = self.net.add(Transition(
                f"until:{side}:{card}:{q}:{name}", "return", q, name, f"{name} returns ({card} has left)", urgent=True,
                inputs=[(place, const(1)), (f"exile:{q}", Least(const(1), tokens(f"exile:{q}")))],
                guards=[self._presence_guard(side, card, False)], outputs=self.enter_arcs(q, name, definition),
                provenance={"card": name, "returns": name, "picks": name, "source": card}))
            self._picked_enter(t)

    def delayed_exile_moves(self) -> None:
        """"At the beginning of the next end step, exile the tokens": once its controller's end
        step comes, each token owed (`delayed:side:kind:step`) leaves the battlefield from
        wherever it is (a token exiled ceases to exist); one owed with none of its kind left (it
        died first) is forgotten."""
        for owner, token, step in sorted(self.delayed_exiles):
            owed = f"delayed:{owner}:{token}:{step}"
            now = Guard(phase_place(owner, step), ">=", const(1))
            for zone in (*IDLE_ZONES, "atk"):
                self.net.add(Transition(
                    f"delayed:{owner}:{token}:{step}:exile{'' if zone == 'bf' else '@' + zone}", "exile", owner, token,
                    f"{token} is exiled ({step})", urgent=True, guards=[now],
                    inputs=[(owed, const(1)), (f"{zone}:{owner}:{token}", const(1)),
                            (f"creatures:{owner}", const(1)), (f"perms:{owner}", const(1))],
                    outputs=[(f"exile:{owner}", const(0))],  # to exile (it ceases to exist there)
                    provenance={"card": token, "delayed": step}))
            left = Lin(0.0, tuple((1.0, f"{zone}:{owner}:{token}", False) for zone in (*IDLE_ZONES, "atk")), floor=0.0)
            self.net.add(Transition(
                f"delayed:{owner}:{token}:{step}:gone", "clear", owner, token, f"no {token} left to exile",
                urgent=True, guards=[now, Guard(owed, ">=", const(1)), Guard(f"bf:{owner}:{token}", "<=", Lin(
                    0.0, tuple((-c, p, h) for c, p, h in left.terms if p != f"bf:{owner}:{token}"), floor=-BIG_GUARD))],
                inputs=[(owed, tokens(owed))]))

    def delayed_return_moves(self) -> None:
        """"When this dies, return it to its owner's hand at the beginning of the next end step"
        (`_delayed_return_step`): once that step of either player comes (CR 603.7), the card owed
        (`returns:side:card:step`) goes from its owner's graveyard to their hand, where it may be
        used at once (discarded as a cost); one no longer in the graveyard (exiled) is forgotten.
        Approximation: one that dies during that very step returns in it, not at the next one."""
        from .graph import other

        for side, name, step in sorted(self.delayed_returns):
            owed = f"returns:{side}:{name}:{step}"
            grave = self.net.place(f"gy:{side}:{name}", "card", side)
            now = Guard(phase_place(side, step), ">=",
                        Lin(1.0, ((-1.0, phase_place(other(side), step), False),), floor=-BIG_GUARD))
            self.net.add(Transition(
                f"{owed}:return", "return", side, name, f"{name} returns to its owner's hand ({step})", urgent=True,
                guards=[now], inputs=[(owed, const(1)), (grave, const(1)), (f"gy:{side}", const(1))],
                outputs=[(self.net.place(f"hand:{side}:{name}", "card", side), const(1)), (f"hand:{side}", const(1))],
                provenance={"card": name, "delayed": step}))
            self.net.add(Transition(
                f"{owed}:gone", "clear", side, name, f"no {name} left to return", urgent=True,
                guards=[now, Guard(owed, ">=", const(1)), Guard(grave, "<=", const(0))],
                inputs=[(owed, tokens(owed))]))

    def artifacts_leave(self) -> None:
        """An artifact creature that leaves the battlefield (it dies in combat, it is destroyed,
        sacrificed, exiled or bounced) leaves its controller's artifact count too, as it entered
        it (`enter_arcs`); a land that is a creature (`_animation`) its land count. Run once every
        move that takes a creature away is built."""
        for t in self.net.transitions.values():
            for side, kind, _ in self._leaving(t):
                info = self.net.kinds.get((side, kind))
                definition = self.definitions.get(side, {}).get(str((info or {}).get("card") or kind)) or {}
                for card_type, count in (("Artifact", f"artifacts:{side}"), ("Land", f"lands:{side}")):
                    if info is None or not _is_type(definition, card_type) or any(p == count for p, _ in t.inputs):
                        continue
                    t.inputs.append((count, Least(const(1), tokens(count))))

    def left_this_turn(self) -> None:
        """Every move that takes a permanent of a player's off the battlefield counts it in that
        player's `leftThisTurn` (read by "if a permanent you controlled left the battlefield this
        turn", reset at the turn's start). Run once every move that takes a permanent away is built."""
        for t in self.net.transitions.values():
            for side, kind, zone in self._leaving(t):
                info = self.net.kinds.get((side, kind))
                card = str((info or {}).get("card") or kind)
                if zone == "gy" and (info is not None or _is_type(self.definitions.get(side, {}).get(card, {}), "Creature")):
                    # a creature of the player's died: "if a creature died this turn" (morbid)
                    t.outputs.append((f"creaturesDied:{side}", const(1)))
            for side in {side for side, _, _ in self._leaving(t)}:
                taken = [w for p, w in t.inputs if p == f"perms:{side}"]
                given = sum(w.constant() or 1.0 for p, w in t.outputs if p == f"perms:{side}")
                # one input of the count and none back: as many as it takes (a sweep's included)
                gone = taken[0] if len(taken) == 1 and not given else \
                    const(max(1.0, sum(w.constant() or 1.0 for w in taken) - given))
                t.outputs.append((f"leftThisTurn:{side}", gone))
