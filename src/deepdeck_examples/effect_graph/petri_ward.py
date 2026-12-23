"""Damage prevention of the opponent's: "the next time a source of your choice would deal damage to
you this turn, prevent that damage" (CR 609.7a, 615.7), and the price any player may pay to stop it
(an `offerAction`).

An activation (or a spell) of theirs asks me first (`ask:`): I pay the price, and nothing happens, or
I decline (`offers`: a node of mine right after their answer, before anything else resolves). Then
they choose the source (`WARD_PICK`, a choice they owe), one of my creatures in play, and
`ward:opponent:<card>` waits for its next damage. A ward is kept per card, whatever kind the creature
turns into; with several copies in play it stops the first to deal damage, which is never worse for
them than the one they would have chosen.

A source may also be a spell of mine on the stack, or a permanent whose ability deals damage. The net
resolves most of them in one step, so that choice is not modelled: once I have dealt damage outside
combat (`burnt:opponent`), a ward they can still make is an answer left unread (`petri_unread`)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from .petri_ir import _walk_effects
from .petri_kinds import UNKNOWN_KINDS, in_play_places
from .petri_net import BIG_GUARD, ORDER, Expr, Guard, Least, Lin, PetriNet, Transition, const
from .petri_unread import HARMLESS, move_rules, unread_arc

SIDE = "opponent"
WARD_PICK = f"wardPick:{SIDE}"
BURNT = f"burnt:{SIDE}"
_COMBAT = ("hit:me:", "strike:me:", "trample:me:")
_DAMAGE = (f"lifeLost:{SIDE}", f"poison:{SIDE}")
_YOU = {"kind": "controllerOf", "object": {"kind": "self"}}

Costs = Callable[[str, Any], tuple[list[tuple[str, Expr]], tuple[str, Expr] | None]]


@dataclass(frozen=True)
class Ward:
    """What a rule prevents: the mana that stops it (None: nothing does), combat damage only."""

    price: str | None
    combat_only: bool


def read_ward(rule: Mapping[str, Any]) -> Ward | None:
    """The ward a rule makes when that is all it does; None for any other effect."""
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping) and e.get("kind") not in HARMLESS]
    if len(effects) != 1:
        return None
    effect, price = effects[0], None
    if effect.get("kind") == "offerAction":
        action = effect.get("action") or {}
        cost = action.get("cost") or {}
        declined = effect.get("onDeclined") or []
        if (effect.get("players") or {}).get("kind") != "eachPlayer" or action.get("kind") != "payCost" or \
                cost.get("kind") != "payMana" or not isinstance(cost.get("manaCost"), str) or \
                effect.get("onPerformed") or len(declined) != 1:
            return None
        effect, price = declined[0], str(cost["manaCost"])
    choice = effect.get("sourceChoice")
    if effect.get("kind") != "preventDamage" or (effect.get("amount") or {}).get("kind") != "all" or \
            effect.get("nextTimeOnly") is not True or effect.get("recipient") != _YOU or \
            not isinstance(choice, Mapping) or choice.get("where") or effect.get("redirectTo") or \
            (effect.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn":
        return None
    return Ward(price, bool(effect.get("combatOnly")))


def ward_place(card: str) -> str:
    return f"ward:{SIDE}:{card}"


def add_damage_wards(net: PetriNet, definitions: Mapping[str, Mapping[str, Mapping[str, Any]]],
                     mana_cost: Costs) -> None:
    """The moves of the opponent's wards, and what my damage does while one waits. Run once every
    move is built, before the answers left unread are flagged."""
    warded = False
    for t in [t for t in net.transitions.values() if t.kind in {"activate", "cast"} and t.side == SIDE]:
        rules = move_rules(definitions.get(SIDE, {}).get(str(t.card)) or {}, t)
        ward = read_ward(rules[0]) if len(rules) == 1 else None
        if ward is None:
            continue
        warded = True
        net.place(WARD_PICK, "event", SIDE, conserved=False)
        asked = _asks(net, t, ward.price, mana_cost) if ward.price is not None else WARD_PICK
        provenance = {**t.provenance, "ward": True}
        if not ward.combat_only:
            net.add(replace(
                t, id=f"{t.id}~unread", label=f"{t.label} (a source outside combat)",
                inputs=list(t.inputs), reads=list(t.reads), resets=list(t.resets), transfers=list(t.transfers),
                guards=[*t.guards, Guard(net.place(BURNT, "rule", SIDE, conserved=False), ">=", const(1))],
                outputs=[*t.outputs, unread_arc(net, "preventDamage")],
                provenance={**provenance, "approximate": "the net does not read which damage it prevents"}))
        t.outputs = [*t.outputs, (asked, const(1))]
        t.provenance = provenance
    if warded:
        _picks(net)
        _prevented(net)
        _burns(net, definitions)
        _ends(net)


def _asks(net: PetriNet, t: Transition, price: str, mana_cost: Costs) -> str:
    """The place where the ward's price is asked of me, with my two answers."""
    ask = f"ask:me:{t.card}:{t.provenance.get('ability', 'spell')}"
    if ask in net.places:
        return ask
    net.place(ask, "event", "me", conserved=False)
    arcs, generic = mana_cost("me", price)
    for paid in (True, False):
        net.add(Transition(
            f"offer:{ask}:{'pay' if paid else 'decline'}", "activate", "me", t.card,
            f"{'pay' if paid else 'do not pay'} {price} for {t.card}",
            inputs=[(ask, const(1)), *(arcs if paid else [])], outputs=[] if paid else [(WARD_PICK, const(1))],
            generic=generic if paid else None, provenance={"card": t.card, "offer": ask, "pays": paid}))
    return ask


def _cards(net: PetriNet) -> dict[str, list[str]]:
    """My creature cards, each with its kinds."""
    cards: dict[str, list[str]] = defaultdict(list)
    for (side, kind), info in sorted(net.kinds.items()):
        if side == "me" and kind not in UNKNOWN_KINDS:
            cards[str(info.get("card") or kind)].append(kind)
    return cards


def _picks(net: PetriNet) -> None:
    """The source they choose: one of my creatures in play, or one that deals no damage."""
    for card, kinds in _cards(net).items():
        places = sorted({p for kind in kinds for p in in_play_places(net, "me", kind)})
        if not places:
            continue
        there = Guard(places[0], ">=", Lin(1.0, tuple((-1.0, p, False) for p in places[1:]), floor=-BIG_GUARD))
        net.add(Transition(
            f"pick:{WARD_PICK}:{card}", "trigger", SIDE, card, f"{SIDE} prevents the next damage of {card}",
            inputs=[(WARD_PICK, const(1))], guards=[there],
            outputs=[(net.place(ward_place(card), "rule", SIDE, conserved=False), const(1))],
            provenance={"card": card, "owes": WARD_PICK}))
    net.add(Transition(
        f"pick:{WARD_PICK}:none", "trigger", SIDE, None, f"{SIDE} prevents nothing", inputs=[(WARD_PICK, const(1))],
        provenance={"owes": WARD_PICK}))


def _prevented(net: PetriNet) -> None:
    """While a ward waits, the damage a creature of that card deals them in combat is prevented,
    with the life it would give me and the triggers of mine it would set off; the ward is spent
    when there was damage to prevent. The hit still counts as one (`unblockedHits`): a pump that
    lands with the first hit is spent on it. The relaxation ignores wards (`ORDER`)."""
    for t in [t for t in net.transitions.values() if t.id.startswith(_COMBAT)]:
        kind = t.id.split(":")[2]
        ward = ward_place(str(net.kinds.get(("me", kind), {}).get("card") or kind))
        damage = [w for p, w in t.outputs if p in _DAMAGE]
        if not damage or ward not in net.places:
            continue
        net.add(replace(
            t, id=f"{t.id}~prevented", label=f"{t.label} (prevented)", reads=list(t.reads), resets=list(t.resets),
            transfers=list(t.transfers), inputs=[*t.inputs, (ward, Least(const(1), damage[0]))],
            guards=[*t.guards, Guard(ward, ">=", const(1), ORDER)],
            outputs=[(p, w) for p, w in t.outputs
                     if p not in _DAMAGE and p != "lifeGained:me" and not p.startswith("trig:me:")],
            provenance={**t.provenance, "prevented": True}))
        t.guards = [*t.guards, Guard(ward, "<=", const(0), ORDER)]


def _burns(net: PetriNet, definitions: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> None:
    """My moves that deal them damage outside combat leave a token in `BURNT`. A card the
    definitions do not hold counts as one that deals damage; a proliferate is no card's move, and
    deals none (CR 701.27a)."""
    if BURNT not in net.places:
        return
    deals: dict[str, bool] = {}
    for t in net.transitions.values():
        if t.side != "me" or t.id.startswith(_COMBAT) or not any(p in _DAMAGE for p, _ in t.outputs) or \
                t.provenance.get("path") == "proliferate":
            continue
        card = str(t.card)
        if card not in deals:
            definition = definitions.get("me", {}).get(card)
            deals[card] = definition is None or any(
                "damage" in str(e["kind"]).casefold() for e in _walk_effects(definition.get("rules") or []))
        if deals[card]:
            t.outputs = [*t.outputs, (BURNT, const(1))]


def _ends(net: PetriNet) -> None:
    """The wards end with the turn, and no step ends while one is asked about or chosen."""
    lasting = [p for p in net.places if p.startswith(f"ward:{SIDE}:") or p == BURNT]
    owed = [WARD_PICK, *(p for p in net.places if p.startswith("ask:me:"))]
    for t in net.transitions.values():
        if t.kind == "pass":
            t.guards = [*t.guards, *(Guard(p, "<=", const(0), ORDER) for p in owed)]
            if t.id.endswith(":cleanup"):
                t.resets = [*t.resets, *lasting]


def ward_marks(net: PetriNet, modifier: Mapping[str, Any], placed: Mapping[str, tuple[str, str]],
               me_id: str) -> str | None:
    """The place a prevention shield of the Engine's (a `damagePreventionShield` of its
    `ruleModifiers`) marks: the ward on my creature it protects them from, or, for any other
    shield that may stop my damage, the flag of an effect left unread. None for a spent one, or
    one that cannot stop damage of mine to them or to their permanents."""
    recipient = modifier.get("recipient") or {}
    source = placed.get(str(modifier.get("sourcePermanentId")))
    mine = placed.get(str(recipient.get("permanentId")), ("", ""))[0] == "me" or recipient.get("playerId") == me_id
    if modifier.get("spent") or mine or (source is not None and source[0] != "me"):
        return None
    if source is not None and recipient.get("playerId") and modifier.get("nextTimeOnly") and \
            modifier.get("remaining") is None:
        ward = ward_place(str(net.kinds.get(source, {}).get("card") or source[1]))
        if ward in net.places:
            return ward
    flag = unread_arc(net, "preventDamage", add=False)[0]
    return flag if flag in net.places else None
