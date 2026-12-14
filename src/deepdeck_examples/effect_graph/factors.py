"""Value factors: the game variables a card's value moves with, read from its Rule IR.

A card's value is rarely a constant. It grows with how often an event happens (a permanent card of mine
goes to my graveyard; my opponent draws an extra card), with a count (instants and sorceries delved,
artifacts I control, spells cast this turn), with the odds of a condition (the top card is an instant or
a sorcery), with a resource spent instead of mana (a blue card exiled from hand) and with the targets the
other side offers (a nonbasic land to destroy). Everything is read from the IR shape, never from a card
name or its oracle text:

- `card_factors(card)`: the card's factors. Each one names a **stat**, a generic key built from the IR
  filter and its scope (`{"stat": "event", "event": "move", "subject": "cards", "where": isPermanentCard,
  "owner": "me", "to": "graveyard"}`), its family (`eventRate`, `count`, `condition`, `costReduction`,
  `alternativeCost`, `targets`), its side, its window (while it is on the battlefield, while it has a
  -1/-1 counter), its value per unit read from the effects (a -1/-1 counter removed from itself is +1
  power, 1 damage is 1 life, a +1/+1 counter on an army is +1 power), a cap, and a `goal` when a stat
  value reaches a win axis (storm copies of a damage spell: `{stat, value, axis}`). Shapes that are not
  read are `unsupported`; a card the Engine could not compile (no rules) is `uncompiled`.
- `stat_feeders(stat, deck)`: the deck cards that feed a stat, by matching the stat's filter against
  each card's IR costs and effects (a land that sacrifices itself puts a permanent card of mine into my
  graveyard because of its type and that move), each with its expected contribution per use.
- `deck_factors(deck, opponent=None)`: the deck's stats (identical filters merge into one stat), with
  the cards that read them (payoffs), the cards that feed them (feeders), cheap measured numbers and the
  goals; `measure=True` adds the clock sensitivity of growth factors (`measure_growth`: P(opponent dead)
  with the factor fed vs starved, from `lethal.Clock`) and the greedy storm count with vs without feeders.
- `growers(search)`: for `lethal.Clock`, the threats whose body grows with an event my own deck produces,
  and `event_schedule`: per library order, the events per turn the deck's feeders produce.

Approximations (all flagged in the output): feeders are used the first turn their mana value fits the
lands in play (their mana does not compete with the threats'); lands are played in the order they are
seen; a land that sacrifices itself feeds the turn it is played; an ability that needs a target counts
`TARGET_ODDS` of an event without an opponent; surveil and mill bin a matching card whenever one is seen;
the land a sacrificed land searches for and deck thinning are ignored; colours are ignored by the storm chain.
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from math import ceil, comb
from typing import TYPE_CHECKING, Any

from .cast_profile import matches, parse_cost

if TYPE_CHECKING:
    from .lines import LineSearch

LIFE = 20
TARGET_ODDS = 0.5
"""An ability that needs a target (destroy a nonbasic land) is usable half the time without an opponent."""
HAND = 7
STORM_TURN = 4
"""The turn the greedy storm chain is measured on: the lands in play and the cards seen by then."""

SELF_EVENTS = {"enterBattlefield", "permanentDied", "permanentLeftBattlefield", "combatDamageToPlayer",
               "becameTarget", "wouldEnterBattlefield"}
SILENT = {"emitAbilitySignal", "bind", "chooseCards", "choosePermanents", "chooseOrder", "forEachObject",
          "revealCards", "shuffleZone", "lookAtTopCards", "recordLibrarySearch", "chooseCardName", "revealHand",
          "addSubtypeToPermanent", "gainLife", "moveCards"}


# -- reading helpers ---------------------------------------------------------------------------------------


def _walk(node: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(node, Mapping):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, Mapping) and value.get("kind") == "integer":
        return int(value.get("value", 0))
    return None


def _self(obj: Any) -> bool:
    return isinstance(obj, Mapping) and obj.get("kind") == "self"


def _side(player: Any) -> str:
    """me / opponent / any / target / each, from a player expression."""
    if not isinstance(player, Mapping):
        return "any"
    kind = player.get("kind")
    if kind in {"controllerOf", "ownerOf"} and _self(player.get("object")):
        return "me"
    if kind in {"you"}:
        return "me"
    if kind in {"opponentsOf", "opponent", "eachOpponent"}:
        return "opponent"
    if kind == "eachPlayer":
        return "any"
    if kind == "chosenTarget":
        return "target"
    if kind == "boundValue":
        return "each"
    return "any"


def _is_permanent_card(card: Mapping[str, Any]) -> bool:
    line = str(card.get("typeLine") or "")
    return "Instant" not in line and "Sorcery" not in line


def _land(card: Mapping[str, Any]) -> bool:
    return "Land" in str(card.get("typeLine") or "").split("—")[0]


def mana_value(card: Mapping[str, Any]) -> int:
    return int(parse_cost(card.get("manaCost"))["total"])


def card_matches(card: Mapping[str, Any], where: Mapping[str, Any] | None) -> bool:
    """`cast_profile.matches` plus the filters this module synthesizes (`toughnessAtMost`)."""
    if not where:
        return True
    kind = where.get("kind")
    if kind == "toughnessAtMost":
        try:
            return float(card.get("toughness") or 0) <= float(where["value"])
        except (TypeError, ValueError):
            return False
    if kind == "and":
        return all(card_matches(card, w) for w in where.get("operands") or [])
    if kind == "or":
        return any(card_matches(card, w) for w in where.get("operands") or [])
    if kind == "not":
        return not card_matches(card, where.get("operand"))
    return matches(card, where)


def _both(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    if not a:
        return b
    if not b:
        return a
    return {"kind": "and", "operands": [a, b]}


def filter_label(where: Any) -> str:
    """A short readable label of an IR filter."""
    if not where:
        return "any"
    kind = where.get("kind")
    simple = {"cardTypeContains", "subtypeContains", "typeLineContains", "colorContains"}
    if kind in simple:
        return str(where.get("value"))
    if kind == "isPermanentCard":
        return "permanent card"
    if kind == "isLegendary":
        return "legendary"
    if kind == "toughnessAtMost":
        return f"toughness <= {where.get('value')}"
    if kind == "not":
        return "non-" + filter_label(where.get("operand"))
    if kind == "and":
        return " ".join(filter_label(w) for w in where.get("operands") or [])
    if kind == "or":
        return " or ".join(filter_label(w) for w in where.get("operands") or [])
    if kind == "compare":
        left, right = where.get("left") or {}, where.get("right") or {}
        return f"{left.get('kind')} {where.get('operator')} {right.get('value', right.get('kind'))}"
    return str(kind)


def stat_key(stat: Mapping[str, Any]) -> str:
    return json.dumps(stat, sort_keys=True)


def stat_label(stat: Mapping[str, Any]) -> str:
    where = filter_label(stat.get("where"))
    if stat.get("stat") == "event":
        event = stat.get("event")
        if event == "move":
            origin = f" from {stat['from']}" if stat.get("from") else ""
            dest = f" to {stat['to']}" if stat.get("to") else ""
            return f"{stat.get('subject', 'cards')} [{where}] of {stat.get('owner')} move{origin}{dest}" \
                + (" this turn" if stat.get("window") == "thisTurn" else "")
        if event == "draw":
            extra = " (not the first in their draw step)" if stat.get("except") else ""
            return f"{stat.get('player')} draws a card{extra}"
        if event == "cast":
            return f"{stat.get('player')} casts a {where} spell"
        return f"{event} ({stat.get('player')})"
    of = stat.get("of")
    if of == "permanents":
        return f"permanents [{where}] controlled by {stat.get('controller')}"
    if of == "cards":
        top = f" top {stat['top']}" if stat.get("top") else ""
        return f"cards [{where}] in the {stat.get('zone')}{top} of {stat.get('owner')}"
    if of == "spellsCast":
        return f"spells cast this turn ({stat.get('player')})"
    return f"{of} ({where})"


# -- factors -----------------------------------------------------------------------------------------------


@dataclass
class Factor:
    card: str
    family: str
    """eventRate, count, condition, costReduction, alternativeCost, targets, unsupported, uncompiled."""
    stat: dict[str, Any] | None = None
    side: str = "me"
    window: str = ""
    unit: dict[str, float] = field(default_factory=dict)
    """Value per unit of the stat, read from the effects (power, toughness, damage, cards, mana, ...)."""
    cap: float | None = None
    """Most units the payoff can use (the -1/-1 counters it enters with)."""
    aggregation: str = ""
    threshold: dict[str, Any] | None = None
    goal: dict[str, Any] | None = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"card": self.card, "family": self.family}
        if self.stat is not None:
            out["stat"] = self.stat
            out["statKey"] = stat_key(self.stat)
            out["label"] = stat_label(self.stat)
        for name in ("side", "window", "aggregation", "note"):
            if getattr(self, name):
                out[name] = getattr(self, name)
        if self.unit:
            out["unit"] = {k: v for k, v in self.unit.items() if v}
        if self.cap is not None:
            out["cap"] = self.cap
        if self.threshold is not None:
            out["threshold"] = self.threshold
        if self.goal is not None:
            out["goal"] = self.goal
        return out


def payoff(effects: Sequence[Any] | None) -> tuple[dict[str, float], list[str]]:
    """(what one resolution is worth, the effect kinds not valued), read from the effects."""
    unit: dict[str, float] = {}
    unread: list[str] = []

    def add(key: str, value: float) -> None:
        unit[key] = unit.get(key, 0.0) + value

    for effect in effects or []:
        if not isinstance(effect, Mapping):
            continue
        kind = str(effect.get("kind"))
        if kind == "removeCounters" and _self(effect.get("permanent")):
            n = _int(effect.get("count")) or 1
            sign = 1.0 if effect.get("counter") == "-1/-1" else -1.0 if effect.get("counter") == "+1/+1" else 0.0
            if sign:
                add("power", sign * n)
                add("toughness", sign * n)
            else:
                add(f"removes{effect.get('counter')}", n)
        elif kind == "putCounters" and effect.get("counter") in {"+1/+1", "-1/-1"}:
            n = _int(effect.get("count")) or 1
            sign = 1.0 if effect["counter"] == "+1/+1" else -1.0
            add("power", sign * n)
            add("toughness", sign * n)
        elif kind == "createTokens":
            token = effect.get("token") or {}
            q = _int(effect.get("quantity")) or 1
            power = _int(token.get("power"))
            if "Creature" in (token.get("types") or []):
                if power is None:
                    unread.append("createTokens(variable power)")
                elif power:
                    add("power", float(power) * q)
        elif kind == "dealDamage" or (kind == "loseLife" and _side(effect.get("player")) != "me"):
            amount = _int(effect.get("amount"))
            if amount is None:
                unread.append(f"{kind}(variable)")
            else:
                add("damage", amount)
        elif kind == "drawCards" and _side(effect.get("player")) == "me":
            add("cards", _int(effect.get("count")) or 1)
        elif kind == "mill" and _side(effect.get("player")) != "me":
            add("mill", _int(effect.get("count")) or 1)
        elif kind == "transformPermanent" and _self(effect.get("object")):
            add("transform", 1)
        elif kind == "winGame":
            add("win", 1)
        elif kind == "conditional":
            then, then_unread = payoff(effect.get("then"))
            other, other_unread = payoff(effect.get("else"))
            best = then if sum(then.values()) >= sum(other.values()) else other
            for k, v in best.items():
                add(k, v)
            unread += then_unread + other_unread
        elif kind == "optionalEffects":
            inner, inner_unread = payoff(effect.get("effects"))
            for k, v in inner.items():
                add(k, v)
            unread += inner_unread
        elif kind not in SILENT:
            unread.append(kind)
    return unit, unread


def _subject(obj: Mapping[str, Any]) -> tuple[str, str, Mapping[str, Any] | None]:
    """(cards/permanents, owner side, filter) of an event subject."""
    inner: Mapping[str, Any] = obj["object"] if isinstance(obj.get("object"), Mapping) else obj
    kind = str(inner.get("kind") or "cards")
    owner = inner.get("owner") or inner.get("controller") or inner.get("player")
    return kind, _side(owner), inner.get("where")


def event_stat(event: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """(the stat an event listens to, status): status is ok, self (a one-shot on the card itself), periodic
    (each turn: no variable) or unsupported:<kind>."""
    kind = str(event.get("kind"))
    if _self(event.get("object")) or _self(event.get("source")) or kind in {"wouldEnterBattlefield"}:
        return None, "self"
    if kind == "stepBegan":
        return None, "periodic"
    if kind == "eventPattern" and event.get("lemma") == "move":
        subject, owner, where = _subject(event.get("subject") or {})
        stat = {"stat": "event", "event": "move", "subject": subject, "owner": owner, "where": where,
                "from": event.get("from"), "to": event.get("to")}
        return stat, "ok"
    if kind == "permanentDied":
        return {"stat": "event", "event": "move", "subject": "permanents", "owner": _side(event.get("player")),
                "where": event.get("where"), "from": "battlefield", "to": "graveyard"}, "ok"
    if kind == "cardsLeftGraveyard":
        return {"stat": "event", "event": "move", "subject": "cards", "owner": _side(event.get("player")),
                "where": event.get("where"), "from": "graveyard", "to": None}, "ok"
    if kind == "permanentEntered":
        return {"stat": "event", "event": "move", "subject": "permanents",
                "owner": _side(event.get("player") or event.get("controller")), "where": event.get("where"),
                "from": None, "to": "battlefield"}, "ok"
    if kind == "cardDrawn":
        player = "opponent" if event.get("opponentOfSourceController") else _side(event.get("player"))
        return {"stat": "event", "event": "draw", "player": player,
                "except": "firstInDrawStep" if event.get("exceptFirstInDrawStep") else None}, "ok"
    if kind == "spellCast":
        return {"stat": "event", "event": "cast", "player": _side(event.get("player") or event.get("caster")),
                "where": event.get("where")}, "ok"
    if kind == "landPlayed":
        return {"stat": "event", "event": "landPlay", "player": _side(event.get("player"))}, "ok"
    return None, f"unsupported:{kind}"


def entering_counters(rules: Sequence[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for node in _walk(rules):
        if node.get("kind") == "putEnteringCounters":
            n = _int(node.get("count"))
            if n is not None:
                out[str(node.get("counter"))] = out.get(str(node.get("counter")), 0) + n
    return out


def _bindings(rules: Sequence[Any]) -> dict[str, int]:
    """Bound looks at the library top: binding id -> how many cards."""
    out = {}
    for node in _walk(rules):
        if node.get("kind") == "lookAtTopCards" and node.get("bind"):
            out[str(node["bind"])] = _int(node.get("count")) or 1
        if node.get("kind") == "bind" and (node.get("value") or {}).get("kind") == "libraryTopCards":
            out[str(node.get("id"))] = _int(node["value"].get("count")) or 1
    return out


def count_stat(node: Mapping[str, Any], rules: Sequence[Any], keywords: set[str]) -> tuple[dict[str, Any] | None, str]:
    """(the stat a count expression reads, status)."""
    kind = node.get("kind")
    if kind == "countPermanents":
        return {"stat": "count", "of": "permanents", "controller": _side(node.get("player")),
                "where": node.get("where")}, "ok"
    if kind == "countCards":
        zone = node.get("zone") or {}
        return {"stat": "count", "of": "cards", "zone": zone.get("kind"), "owner": _side(zone.get("player")),
                "where": node.get("where")}, "ok"
    if kind == "countDistinctCardTypes":
        zone = node.get("zone") or {}
        return {"stat": "count", "of": "distinctCardTypes", "zone": zone.get("kind"),
                "owner": _side(zone.get("player"))}, "ok"
    if kind == "countDistinctPermanentNames":
        return {"stat": "count", "of": "distinctNames", "controller": _side(node.get("player")),
                "where": node.get("where")}, "ok"
    if kind == "countDecisionCardsMatching":
        if "delve" in keywords:
            # The delve decision: cards exiled from my graveyard to pay the spell.
            return {"stat": "count", "of": "cards", "zone": "graveyard", "owner": "me", "where": node.get("where")}, "ok"
        return None, "unsupported:countDecisionCardsMatching"
    if kind == "countEventsThisTurn":
        event, status = event_stat({"kind": node.get("event"), "where": node.get("where")})
        if event is not None:
            event["window"] = "thisTurn"
        return event, status
    if kind == "countCounters":
        if _self(node.get("object")):
            return {"stat": "count", "of": "counters", "object": "self", "counter": node.get("counter")}, "ok"
        return None, "unsupported:countCounters"
    if kind == "countObjects":
        objects = node.get("objects") or {}
        if objects.get("kind") == "cardsInZone":
            zone = objects.get("zone") or {}
            return {"stat": "count", "of": "cards", "zone": zone.get("kind"), "owner": _side(zone.get("player")),
                    "where": objects.get("where")}, "ok"
        if objects.get("kind") == "filterObjects" and (objects.get("objects") or {}).get("kind") == "boundObjects":
            top = _bindings(rules).get(str(objects["objects"].get("binding")))
            if top:
                return {"stat": "count", "of": "cards", "zone": "library", "top": top, "owner": "me",
                        "where": objects.get("where")}, "ok"
        if objects.get("kind") == "boundObjects":
            return None, "internal"
        return None, f"unsupported:countObjects({objects.get('kind')})"
    return None, f"unsupported:{kind}"


CHOICES = {"chooseCards", "choosePermanents", "chooseObjects", "chooseTargets"}
COUNT_KINDS = {"countPermanents", "countCards", "countDistinctCardTypes", "countDistinctPermanentNames",
               "countDecisionCardsMatching", "countEventsThisTurn", "countCounters", "countObjects"}


def _keywords(rules: Sequence[Any]) -> set[str]:
    return {str((r.get("ability") or {}).get("kind")) for r in rules
            if isinstance(r, Mapping) and r.get("kind") == "keywordAbility"}


def _complementary(effects: Sequence[Any]) -> set[int]:
    """Indexes of sibling conditionals whose conditions are X and not X (sequenced branches: amass)."""
    conds = [(i, e.get("condition")) for i, e in enumerate(effects)
             if isinstance(e, Mapping) and e.get("kind") == "conditional"]
    out: set[int] = set()
    for i, a in conds:
        for j, b in conds:
            if i != j and isinstance(a, Mapping) and a.get("kind") == "not" and a.get("operand") == b:
                out |= {i, j}
    return out


def _threshold(expr: Mapping[str, Any], rules: Sequence[Any], keywords: set[str]
               ) -> list[tuple[dict[str, Any] | None, dict[str, Any] | None, str]]:
    """(stat, threshold, status) of each atom of a condition."""
    kind = expr.get("kind")
    if kind in {"and", "or"}:
        return [x for operand in expr.get("operands") or [] for x in _threshold(operand, rules, keywords)]
    if kind == "not":
        out = []
        for stat, limit, status in _threshold(expr.get("operand") or {}, rules, keywords):
            out.append((stat, {**limit, "negated": True} if limit else None, status))
        return out
    if kind == "compare":
        left, right = expr.get("left") or {}, expr.get("right") or {}
        counted, value, op = (left, right, expr.get("operator")) if left.get("kind") in COUNT_KINDS \
            else (right, left, {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(str(expr.get("operator")),
                                                                             expr.get("operator")))
        if counted.get("kind") not in COUNT_KINDS:
            return [(None, None, "unsupported:compare")]
        stat, status = count_stat(counted, rules, keywords)
        n = _int(value)
        if n is None and stat is not None:
            colors = _bound_devotion(value, rules)
            if colors is not None:
                # Against my devotion (Thassa's Oracle): its value is set by the card (`devotion_floor`).
                return [(stat, {"operator": op, "value": None, "devotion": colors}, status)]
        return [(stat, {"operator": op, "value": n} if n is not None else None, status)]
    if kind == "controlsPermanent":
        return [({"stat": "count", "of": "permanents", "controller": "me", "where": expr.get("where")},
                 {"operator": ">=", "value": 1}, "ok")]
    return [(None, None, f"unsupported:{kind}")]


def _bound_devotion(value: Any, rules: Sequence[Any]) -> list[str] | None:
    """The colors of a devotion the value reads, directly or through a `bind` (whereX)."""
    if not isinstance(value, Mapping):
        return None
    if value.get("kind") == "boundValue":
        for node in _walk(rules):
            if node.get("kind") == "bind" and node.get("id") == value.get("id"):
                return _bound_devotion(node.get("value"), rules)
        return None
    if value.get("kind") == "devotion" and _side(value.get("player")) == "me":
        return [str(c) for c in value.get("colors") or []]
    return None


def devotion_floor(card: Mapping[str, Any], colors: Sequence[str]) -> int:
    """The devotion a permanent gives by itself once on the battlefield: its own pips of those colors."""
    if not _is_permanent_card(card):
        return 0
    pips = (parse_cost(str(card.get("manaCost") or "")) or {}).get("pips") or {}
    letters = {"White": "W", "Blue": "U", "Black": "B", "Red": "R", "Green": "G"}
    wanted = {letters.get(c, c) for c in colors}
    return sum(int(n) for pip, n in pips.items() if any(w in str(pip) for w in wanted))


def library_setter(card: Mapping[str, Any]) -> int | None:
    """Cards left in my library by the card (Doomsday: choose five from library and graveyard, exile the
    rest, put the five back): a fixed choice from my library plus a move of the library minus that choice."""
    rules = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]

    def library(zone_set: Any) -> bool:
        sets = zone_set.get("sets") if isinstance(zone_set, Mapping) and zone_set.get("kind") == "union" \
            else [zone_set]
        return any(isinstance(z, Mapping) and z.get("kind") == "cardsInZone"
                   and (z.get("zone") or {}).get("kind") == "library" and _side((z.get("zone") or {}).get("player")) == "me"
                   for z in sets or [])

    chosen: dict[str, int] = {}
    for node in _walk(rules):
        if node.get("kind") == "chooseCards" and library(node.get("from")):
            low, high = _int(node.get("minimum")), _int(node.get("maximum"))
            if low is not None and low == high:
                chosen[str(node.get("id"))] = low
    for node in _walk(rules):
        cards = node.get("cards") if node.get("kind") == "moveCards" else None
        if isinstance(cards, Mapping) and cards.get("kind") == "setDifference" and library(cards.get("left")) \
                and (node.get("to") or {}).get("kind") in {"exile", "graveyard"}:
            right = cards.get("right") or {}
            if str(right.get("decisionId")) in chosen:
                return chosen[str(right["decisionId"])]
    return None


def net_draws(card: Mapping[str, Any]) -> int:
    """Cards the card draws me, minus the cards it puts back from my hand (Brainstorm: 3 - 2)."""
    rules = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]
    drawn = back = 0
    for node in _walk(rules):
        if node.get("kind") == "drawCards" and _side(node.get("player")) == "me":
            drawn += _int(node.get("count")) or 1
        elif node.get("kind") == "chooseCards" and _hand_set(node.get("from")):
            count = node.get("count") or node.get("maximum")
            if isinstance(count, Mapping) and count.get("kind") == "minimum":
                count = next((o for o in count.get("operands") or [] if _int(o) is not None), None)
            back += _int(count) or 0
    return max(0, drawn - back)


def _hand_set(objects: Any) -> bool:
    return isinstance(objects, Mapping) and objects.get("kind") == "cardsInZone" \
        and (objects.get("zone") or {}).get("kind") == "hand" and _side((objects.get("zone") or {}).get("player")) == "me"


def card_factors(card: Mapping[str, Any], *, life: int = LIFE) -> list[Factor]:
    """The card's factors, from its IR."""
    name = str(card.get("name"))
    rules = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]
    if not rules:
        return [Factor(name, "uncompiled", note="the Engine returned no rules for this card")]
    out: list[Factor] = []
    keywords = _keywords(rules)
    permanent = _is_permanent_card(card)
    entering = entering_counters(rules)
    seen: set[str] = set()

    def push(factor: Factor) -> None:
        key = json.dumps([factor.family, factor.stat, factor.threshold], sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(factor)

    # 1. event rates: triggered abilities on an event other than the card's own one-shots.
    for rule in rules:
        if rule.get("kind") != "triggeredAbility":
            continue
        event = rule.get("event") or {}
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        unit, unread = payoff(rule.get("effects"))
        for ev in events or []:
            stat, status = event_stat(ev)
            if status.startswith("unsupported"):
                push(Factor(name, "unsupported", note=f"trigger event {status.split(':', 1)[1]} not read"))
                continue
            if stat is None:
                continue
            window = "while on the battlefield" if permanent else ""
            cap = None
            condition = rule.get("eventCondition") or {}
            where = condition.get("where") or {}
            if condition.get("kind") == "objectMatchesFilter" and _self(condition.get("object")) \
                    and where.get("kind") == "hasCounter":
                counter = str(where.get("counter"))
                window += f", while it has a {counter} counter"
                if counter in entering:
                    cap = float(entering[counter])
            elif condition:
                window += f", if {condition.get('kind')}"
            side = str(stat.get("owner") or stat.get("player") or "any")
            note = f"effects not valued: {', '.join(sorted(set(unread)))}" if unread else ""
            push(Factor(name, "eventRate", stat, side, window.strip(", "), unit, cap,
                        str(ev.get("aggregation") or event.get("aggregation") or "each"), note=note))

    # 2. storm: a count of spells cast before it this turn, each copy worth the spell's own push.
    if "storm" in keywords:
        copy: dict[str, float] = {}
        for rule in rules:
            if rule.get("kind") == "spellAbility":
                for k, v in payoff(rule.get("effects"))[0].items():
                    copy[k] = copy.get(k, 0.0) + v
        storm = {"stat": "count", "of": "spellsCast", "player": "me", "window": "thisTurn", "before": "self"}
        goal = None
        if copy.get("damage"):
            copies = ceil(life / copy["damage"])
            goal = {"stat": stat_key(storm), "value": copies - 1, "axis": "life",
                    "text": f"{copies - 1} spells cast before it: {copies} copies of {copy['damage']:g} = {life} life"}
        push(Factor(name, "count", storm, "me", "this turn", copy, goal=goal,
                    note="storm: one copy per spell cast before it this turn"))

    # 3. delve: each card exiled from my graveyard pays one generic mana.
    if "delve" in keywords:
        generic = parse_cost(card.get("manaCost"))["generic"]
        push(Factor(name, "costReduction", {"stat": "count", "of": "cards", "zone": "graveyard", "owner": "me",
                                            "where": None}, "me", "on cast", {"mana": 1.0}, float(generic),
                    note="delve: exile cards from my graveyard instead of generic mana"))

    # 4. alternative costs paid with a card from hand.
    for rule in rules:
        ability = rule.get("ability") or {}
        if rule.get("kind") != "keywordAbility" or ability.get("kind") != "alternativeCost":
            continue
        for cost in ability.get("costs") or []:
            zone = cost.get("zone") or {}
            if cost.get("kind") in {"exileCard", "discardCard"} and zone.get("kind") == "hand":
                life_paid = sum(_int(c.get("amount")) or 0 for c in ability.get("costs") or [] if c.get("kind") == "payLife")
                push(Factor(name, "alternativeCost",
                            {"stat": "count", "of": "cards", "zone": "hand", "owner": _side(zone.get("player")),
                             "where": cost.get("where"), "other": True},
                            "me", "on cast", {"mana": float(mana_value(card))}, 1.0,
                            note=f"pitch: {cost['kind']} instead of the mana cost"
                                 + (f", and {life_paid} life" if life_paid else "")))

    # 5. counts and conditions anywhere in the rules.
    def scan(node: Any, parents: tuple[str, ...]) -> None:
        if isinstance(node, list):
            skip = _complementary(node)
            for i, item in enumerate(node):
                if i not in skip:
                    scan(item, parents)
                elif isinstance(item, Mapping):
                    scan({k: v for k, v in item.items() if k != "condition"}, parents)
            return
        if not isinstance(node, Mapping):
            return
        kind = str(node.get("kind"))
        if kind in COUNT_KINDS:
            if CHOICES & set(parents):
                return  # a bound on a choice (put back as many as you hold): bookkeeping, not a factor
            stat, status = count_stat(node, rules, keywords)
            if status == "internal":
                return
            if stat is None:
                push(Factor(name, "unsupported", note=f"count {status.split(':', 1)[-1]} not read"))
                return
            family = "count"
            unit_: dict[str, float] = {}
            multiplier = 1.0
            for parent in reversed(parents):
                if parent.startswith("multiply="):
                    multiplier = float(parent.split("=", 1)[1])
                    continue
                if parent in {"reduceOwnGenericCastingCost", "manaCostReduction", "reduceCastingCost"}:
                    family, unit_ = "costReduction", {"mana": 1.0}
                elif parent.startswith("putEnteringCounters"):
                    sign = 1.0 if parent.endswith("+1/+1") else -1.0
                    unit_ = {"power": sign, "toughness": sign}
                elif parent == "setBasePowerToughness":
                    unit_ = {"power": 1.0, "toughness": 1.0}
                elif parent in {"dealDamage", "loseLife"}:
                    unit_ = {"damage": multiplier}
                elif parent == "mill":
                    unit_ = {"mill": multiplier}
                else:
                    continue
                break
            goal = None
            if unit_.get("damage"):
                goal = {"stat": stat_key(stat), "value": ceil(life / unit_["damage"]), "axis": "life"}
            push(Factor(name, family, stat, str(stat.get("controller") or stat.get("owner") or "me"),
                        unit=unit_, goal=goal))
            return
        if "condition" in node and isinstance(node.get("condition"), Mapping):
            win = payoff(node.get("then"))[0] if kind == "conditional" else {}
            for stat, limit, status in _threshold(node["condition"], rules, keywords):
                if stat is None:
                    if status != "internal":
                        push(Factor(name, "unsupported", note=f"condition {status.split(':', 1)[-1]} not read"))
                    continue
                goal = None
                if limit is not None and limit.get("devotion") is not None:
                    limit = {**limit, "value": devotion_floor(card, limit["devotion"])}
                if win.get("win") and limit is not None:
                    goal = {"stat": stat_key(stat), "value": limit["value"], "operator": limit["operator"],
                            "axis": "win"}
                push(Factor(name, "condition", stat, str(stat.get("controller") or stat.get("owner") or "me"),
                            unit=win, threshold=limit, goal=goal))
        if kind == "staticAbility" and isinstance(node.get("activeWhile"), Mapping) \
                and node["activeWhile"].get("kind") != "inZone":
            for stat, limit, status in _threshold(node["activeWhile"], rules, keywords):
                if stat is not None:
                    push(Factor(name, "condition", stat, "me", threshold=limit))
                elif status != "internal":
                    push(Factor(name, "unsupported", note=f"static condition {status.split(':', 1)[-1]} not read"))
        label = kind
        if kind == "putEnteringCounters":
            label = f"putEnteringCounters{node.get('counter')}"
        if kind == "multiply":
            factor = _int(node.get("left")) or _int(node.get("right"))
            label = f"multiply={factor or 1}"
        for key, value in node.items():
            if key in {"condition", "activeWhile"}:
                continue
            scan(value, (*parents, "manaCostReduction" if key == "manaCostReduction" else label))

    scan(rules, ())

    # 6. targets restricted by a filter (and damage to any target: the creatures it kills).
    for rule in rules:
        decisions = ((rule.get("declaration") or {}).get("decisions")) or []
        for decision in decisions:
            if decision.get("kind") != "chooseTargets" or not decision.get("minimum"):
                continue
            candidates = decision.get("candidates") or {}
            ckind = candidates.get("kind")
            if ckind in {"permanents", "cards"} and candidates.get("where"):
                zone = candidates.get("zone") or {}
                side = _side(candidates.get("controller") or zone.get("player"))
                side = "opponent" if side == "any" else side
                stat = {"stat": "count", "of": ckind, "where": candidates["where"]}
                stat.update({"controller": side} if ckind == "permanents" else {"zone": zone.get("kind"), "owner": side})
                push(Factor(name, "targets", stat, side, note="value depends on such a target being there"))
            elif ckind == "anyTarget":
                for effect in rule.get("effects") or []:
                    recipient = effect.get("recipient") or {}
                    n = _int(effect.get("amount"))
                    if effect.get("kind") == "dealDamage" and recipient.get("id") == decision.get("id") and n:
                        where = {"kind": "and", "operands": [{"kind": "cardTypeContains", "value": "Creature"},
                                                             {"kind": "toughnessAtMost", "value": n}]}
                        push(Factor(name, "targets", {"stat": "count", "of": "permanents", "controller": "opponent",
                                                      "where": where}, "opponent", unit={"kills": 1.0},
                                    note=f"{n} damage to any target kills a creature with toughness <= {n}"))
    return out


# -- feeders -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Feed:
    """How one deck card moves cards (per use)."""

    card: str
    how: str
    source: str
    """self (the card itself), hand, library (the top N), battlefield (another permanent of mine)."""
    count: int = 1
    filter: Any = None
    timing: str = "cast"
    """landDrop: the turn it is played as a land; cast: the first turn its mana value fits the lands."""
    needs_target: bool = False
    mana: int = 0
    ability: str = "spell"
    """The IR rule kind it comes from (activatedAbility, manaAbility, triggeredAbility, keywordAbility, spell)."""


def _decisions(rule: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
            if isinstance(d, Mapping)}


def _enters_self(event: Mapping[str, Any]) -> bool:
    events = event.get("events") if event.get("kind") == "oneOf" else [event]
    return any(e.get("kind") == "enterBattlefield" and _self(e.get("object")) for e in events or [])


def graveyard_moves(card: Mapping[str, Any]) -> list[Feed]:
    """Each way the card puts cards of mine into my graveyard, from its IR costs and effects."""
    name = str(card.get("name"))
    land = _land(card)
    mv = mana_value(card)
    rules = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]
    out: list[Feed] = []
    if not _is_permanent_card(card) and rules:
        out.append(Feed(name, "resolves", "self", 1, None, "cast", False, mv, "spell"))
    for rule in rules:
        kind = rule.get("kind")
        decisions = _decisions(rule)
        needs = any(d.get("kind") == "chooseTargets" and d.get("minimum") for d in decisions.values())
        costs: list[Any] = list(rule.get("costs") or [])
        if kind in {"activatedAbility", "manaAbility"}:
            timing = "landDrop" if land and rule.get("activationZone") != "hand" else "cast"
        elif kind == "keywordAbility":
            ability = rule.get("ability") or {}
            if ability.get("kind") == "alternativeCost":
                costs = []  # exiled, not binned
            else:
                costs = [ability["cost"]] if isinstance(ability.get("cost"), Mapping) else list(ability.get("costs") or [])
            timing = "cast"
        elif kind == "triggeredAbility":
            if not _enters_self(rule.get("event") or {}):
                continue
            timing = "landDrop" if land else "cast"
        elif kind == "spellAbility":
            timing = "cast"
        else:
            continue
        for cost in costs:
            if not isinstance(cost, Mapping):
                continue
            if cost.get("kind") == "sacrificePermanent":
                if _self(cost.get("permanent")):
                    out.append(Feed(name, "sacrificeSelf", "self", 1, None, timing, needs, mv, str(kind)))
                else:
                    out.append(Feed(name, "sacrifice", "battlefield", 1, cost.get("where"), timing, needs, mv, str(kind)))
            elif cost.get("kind") == "discardCard":
                if _self(cost.get("card")):
                    out.append(Feed(name, "discardSelf", "self", 1, None, "cast", needs, 0, str(kind)))
                else:
                    chosen = decisions.get(str((cost.get("card") or {}).get("id")), {})
                    where = (chosen.get("candidates") or {}).get("where")
                    out.append(Feed(name, "discard", "hand", 1, where, timing, needs, mv, str(kind)))
        bindings = _bindings(rule.get("effects") or [])
        chosen_from = {str(n.get("id")): str((n.get("from") or {}).get("binding"))
                       for n in _walk(rule.get("effects") or []) if n.get("kind") == "chooseCards"}
        orders = {str(n.get("id")): str((n.get("objects") or {}).get("decisionId"))
                  for n in _walk(rule.get("effects") or []) if n.get("kind") == "chooseOrder"}
        for node in _walk(rule.get("effects") or []):
            nk = node.get("kind")
            if nk == "mill" and _side(node.get("player")) == "me":
                out.append(Feed(name, "mill", "library", _int(node.get("count")) or 1, None, timing, needs, mv, str(kind)))
            elif nk == "discardCards" and _side(node.get("player")) == "me":
                out.append(Feed(name, "discard", "hand", 1, None, timing, needs, mv, str(kind)))
            elif nk == "moveCards" and (node.get("to") or {}).get("kind") == "graveyard" \
                    and _side((node.get("to") or {}).get("player")) == "me":
                cards = node.get("cards") or {}
                if cards.get("kind") == "decisionResult":
                    decision = str(cards.get("decisionId"))
                    decision = orders.get(decision, decision)
                    binding = chosen_from.get(decision)
                    if binding in bindings:
                        out.append(Feed(name, "surveil", "library", bindings[binding], None, timing, needs, mv, str(kind)))
                elif cards.get("kind") == "setDifference":
                    left, right = cards.get("left") or {}, cards.get("right") or {}
                    binding = str(left.get("binding"))
                    if binding in bindings:
                        out.append(Feed(name, "libraryToGraveyard", "library", bindings[binding],
                                        {"kind": "not", "operand": right.get("where")} if right.get("where") else None,
                                        timing, needs, mv, str(kind)))
                elif cards.get("kind") == "filterObjects" and (cards.get("objects") or {}).get("binding") in bindings:
                    out.append(Feed(name, "libraryToGraveyard", "library",
                                    bindings[str(cards["objects"]["binding"])], cards.get("where"), timing, needs, mv, str(kind)))
    return out


@dataclass
class Deck:
    """A decklist view: card IR by name and copies."""

    cards: dict[str, Mapping[str, Any]]
    copies: dict[str, int]

    @classmethod
    def of(cls, deck: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]],
           copies: Mapping[str, int] | None = None) -> Deck:
        cards: dict[str, Mapping[str, Any]] = {}
        counts: dict[str, int] = {}
        items = deck.values() if isinstance(deck, Mapping) else deck
        for card in items:
            if card.get("isSideboard"):
                continue
            name = str(card["name"])
            cards.setdefault(name, card)
            counts[name] = counts.get(name, 0) + (int(card.get("copies", 1)) if isinstance(deck, Mapping) else 1)
        return cls(cards, dict(copies) if copies is not None else counts)

    @property
    def size(self) -> int:
        return sum(self.copies.values()) or 1

    def share(self, where: Any) -> float:
        return sum(n for name, n in self.copies.items() if card_matches(self.cards[name], where)) / self.size


def _hand_odds(share: float, cards: int = HAND - 1) -> float:
    return 1.0 - (1.0 - min(1.0, max(0.0, share))) ** cards


def feed_value(feed: Feed, where: Any, deck: Deck, *, origin: str | None = None) -> tuple[float, float]:
    """(P(the use moves at least one matching card), expected matching cards moved) per use."""
    card = deck.cards.get(feed.card, {"name": feed.card})
    if origin == "battlefield" and feed.source not in {"self", "battlefield"}:
        return 0.0, 0.0
    if feed.source == "self":
        if origin == "battlefield" and feed.how != "sacrificeSelf":
            return 0.0, 0.0
        hit = 1.0 if card_matches(card, where) else 0.0
        return hit, hit
    if feed.source == "library":
        s = deck.share(_both(where, feed.filter))
        return 1.0 - (1.0 - s) ** feed.count, feed.count * s
    # hand / battlefield: the card discarded or sacrificed is the player's choice among the allowed ones.
    pool = [n for n in deck.cards if card_matches(deck.cards[n], feed.filter)
            and (feed.source != "battlefield" or _is_permanent_card(deck.cards[n])) and n != feed.card]
    total = sum(deck.copies[n] for n in pool)
    good = sum(deck.copies[n] for n in pool if card_matches(deck.cards[n], where))
    p = _hand_odds(good / total) if total else 0.0
    return p, p


def _moves_feeders(stat: Mapping[str, Any], deck: Deck) -> list[dict[str, Any]]:
    out = []
    for name, card in deck.cards.items():
        for feed in graveyard_moves(card):
            once, cards = feed_value(feed, stat.get("where"), deck, origin=stat.get("from"))
            if cards <= 0 and once <= 0:
                continue
            row = {"card": name, "copies": deck.copies[name], "how": feed.how, "timing": feed.timing,
                   "ability": feed.ability, "eventsPerUse": round(once, 3), "cardsPerUse": round(cards, 3)}
            if feed.needs_target:
                row["needsTarget"] = True
            if feed.source == "battlefield":
                row["note"] = "sacrifices another permanent: counted only when it is a card (tokens are not)"
            out.append(row)
    return out


def _from_graveyard_feeders(stat: Mapping[str, Any], deck: Deck) -> list[dict[str, Any]]:
    """Cards that take cards out of my graveyard: delve, cast-from-graveyard keywords, graveyard costs."""
    out = []
    for name, card in deck.cards.items():
        rules = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]
        keywords = _keywords(rules)
        hows = []
        if "delve" in keywords:
            hows.append("delve")
        if keywords & {"flashback", "escape", "jumpStart", "retrace"} and card_matches(card, stat.get("where")):
            hows.append("castFromGraveyard")
        for node in _walk(rules):
            zone: Mapping[str, Any] = node["zone"] if isinstance(node.get("zone"), Mapping) else {}
            if node.get("kind") in {"exileCard", "chooseCards", "chooseTargets"} and zone.get("kind") == "graveyard" \
                    and _side(zone.get("player")) == "me":
                hows.append("graveyardCost" if node.get("kind") == "exileCard" else "takesFromGraveyard")
            candidates: Mapping[str, Any] = node["candidates"] if isinstance(node.get("candidates"), Mapping) else {}
            czone: Mapping[str, Any] = candidates["zone"] if isinstance(candidates.get("zone"), Mapping) else {}
            if czone.get("kind") == "graveyard" and _side(czone.get("player")) == "me":
                hows.append("takesFromGraveyard")
        for how in sorted(set(hows)):
            out.append({"card": name, "copies": deck.copies[name], "how": how})
    return out


def spell_components(card: Mapping[str, Any]) -> dict[str, Any]:
    """What casting the card nets toward casting more spells this turn, from its IR."""
    rules = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]
    produced = 0
    from_hand = 0
    for rule in rules:
        if rule.get("kind") not in {"spellAbility", "manaAbility"}:
            continue
        amount = 0
        for node in _walk(rule.get("effects") or []):
            if node.get("kind") == "addMana":
                mana = node.get("mana")
                if isinstance(mana, str):
                    amount += len([s for s in mana.replace("}", "").split("{") if s])
                elif isinstance(mana, Mapping):
                    amount += _int(mana.get("amount")) or 1
        if rule.get("activationZone") == "hand":
            from_hand += amount  # mana from hand without casting it (exile it from hand)
        else:
            produced += amount
    mv = mana_value(card)
    reduction = 0
    free = False
    extra = 0
    draws = 0
    for node in _walk(rules):
        kind = node.get("kind")
        if kind == "reduceCastingCost":
            reduction += _int(node.get("amount")) or 1
        if kind == "alternativeCost" and not any(c.get("kind") == "payMana" for c in node.get("costs") or []
                                                 if isinstance(c, Mapping)):
            free = True
        if kind in {"flashback", "escape", "retrace", "jumpStart"} or (
                kind == "grantPermission" and (node.get("action") or {}).get("kind") == "cast") or kind == "castingPermission":
            extra += 1
        if kind == "drawCards" and _side(node.get("player")) == "me":
            draws += _int(node.get("count")) or 1
    return {"manaValue": mv, "netMana": produced - mv, "handMana": from_hand,
            "reduction": reduction, "freeCast": free, "extraCasts": extra, "draws": draws}


def stat_feeders(stat: Mapping[str, Any], deck: Deck, opponent: Deck | None = None) -> tuple[list[dict[str, Any]], str]:
    """(the deck cards that feed the stat, a note on what is not modelled)."""
    where = stat.get("where")
    if stat.get("stat") == "event" and stat.get("event") == "move":
        if stat.get("to") == "graveyard" and stat.get("owner") in {"me", "any"}:
            return _moves_feeders(stat, deck), "creature deaths in combat are counted only by the matchup clock"
        if stat.get("from") == "graveyard" and stat.get("owner") == "me":
            return _from_graveyard_feeders(stat, deck), "extraction only: not measured"
        if stat.get("to") == "battlefield":
            return [{"card": n, "copies": deck.copies[n], "how": "permanent"} for n, c in deck.cards.items()
                    if _is_permanent_card(c) and not _land(c) and card_matches(c, where)], ""
        return [], f"feeders of a move to {stat.get('to')} ({stat.get('owner')}) not modelled"
    if stat.get("stat") == "event" and stat.get("event") == "draw":
        source = deck if stat.get("player") == "me" else opponent
        if source is None:
            return [], "the opponent's draws: unknown without an opponent deck"
        rows = []
        for name, card in source.cards.items():
            draws = spell_components(card)["draws"]
            if draws:
                rows.append({"card": name, "copies": source.copies[name], "how": "draw", "draws": draws,
                             "manaValue": mana_value(card)})
        return rows, "draws by the card's own effects (outside the draw step)"
    if stat.get("stat") == "event" and stat.get("event") == "cast":
        return [{"card": n, "copies": deck.copies[n], "how": "spell"} for n, c in deck.cards.items()
                if not _land(c) and card_matches(c, where)], ""
    if stat.get("of") == "spellsCast":
        rows = []
        for name, card in deck.cards.items():
            if _land(card) or not card.get("rules"):
                continue
            parts = spell_components(card)
            rows.append({"card": name, "copies": deck.copies[name], "how": "spell", **parts})
        return rows, "each spell is +1; netMana/reduction/freeCast/extraCasts/draws say how it pays for more"
    if stat.get("of") in {"cards", "distinctCardTypes"} and stat.get("zone") == "graveyard":
        rows = _moves_feeders({"where": where}, deck)
        return rows, "cards per use in cardsPerUse"
    if stat.get("of") == "permanents" and stat.get("controller") == "me":
        rows = [{"card": n, "copies": deck.copies[n], "how": "permanent"} for n, c in deck.cards.items()
                if _is_permanent_card(c) and card_matches(c, where)]
        for name, card in deck.cards.items():
            for node in _walk(card.get("rules") or []):
                token = node.get("token") if node.get("kind") == "createTokens" else None
                if isinstance(token, Mapping):
                    as_card = {"name": token.get("name"), "typeLine": " ".join(token.get("types") or [])
                               + " — " + " ".join(token.get("subtypes") or []),
                               "power": token.get("power"), "toughness": token.get("toughness")}
                    if card_matches(as_card, where):
                        rows.append({"card": name, "copies": deck.copies[name], "how": "token"})
        return rows, ""
    if stat.get("of") == "distinctNames":
        return [{"card": n, "copies": deck.copies[n], "how": "distinctName"} for n, c in deck.cards.items()
                if card_matches(c, where) and _is_permanent_card(c)], ""
    if stat.get("of") == "cards" and stat.get("zone") in {"library", "hand"}:
        return [{"card": n, "copies": deck.copies[n], "how": "match"} for n, c in deck.cards.items()
                if card_matches(c, where)], ""
    if stat.get("controller") == "opponent" or stat.get("owner") == "opponent":
        if opponent is None:
            return [], "the opponent's cards: unknown without an opponent deck"
        return [{"card": n, "copies": opponent.copies[n], "how": "match"} for n, c in opponent.cards.items()
                if card_matches(c, where)], "the opponent's cards that match"
    return [], "feeders not modelled for this stat"


def stat_measure(stat: Mapping[str, Any], deck: Deck, feeders: Sequence[Mapping[str, Any]],
                 opponent: Deck | None = None) -> dict[str, Any]:
    """Cheap measured numbers for a stat (closed forms over the decklist)."""
    out: dict[str, Any] = {}
    if stat.get("stat") == "event" and stat.get("event") == "move" and stat.get("to") == "graveyard":
        lands = sum(n for name, n in deck.copies.items() if _land(deck.cards[name])) or 1
        land_rate = sum(f["copies"] * f["eventsPerUse"] * (TARGET_ODDS if f.get("needsTarget") else 1.0)
                        for f in feeders if f["timing"] == "landDrop") / lands
        draw_rate = sum(f["copies"] * f["eventsPerUse"] * (TARGET_ODDS if f.get("needsTarget") else 1.0)
                        for f in feeders if f["timing"] != "landDrop") / deck.size
        out["eventsPerTurn"] = round(min(1.0, land_rate) + draw_rate, 3)
        out["method"] = "steady state: a land drop a turn (share of feeder lands) plus one draw a turn"
    elif stat.get("stat") == "event" and stat.get("event") == "draw" and stat.get("player") == "opponent" \
            and opponent is not None:
        rate = sum(f["copies"] * f["draws"] * (1.0 if f["manaValue"] <= 3 else 0.5) for f in feeders) / opponent.size
        out["eventsPerTurn"] = round(rate, 3)
        out["method"] = "opponent's draw spells: copies / deck size x cards drawn, half weight above 3 mana"
    elif stat.get("of") == "cards" and stat.get("zone") == "library" and stat.get("top"):
        out["pTrue"] = round(1.0 - (1.0 - deck.share(stat.get("where"))) ** int(stat["top"]), 3)
        out["method"] = "share of the deck matching the filter"
    elif stat.get("of") == "cards" and stat.get("zone") == "hand":
        size = deck.size
        good = round(deck.share(stat.get("where")) * size)
        rest = size - 1
        others = min(rest, max(0, good - (1 if stat.get("other") else 0)))
        p = 1.0 - comb(rest - others, HAND - 1) / comb(rest, HAND - 1) if rest >= HAND - 1 and others else 0.0
        out["pOpeningHand"] = round(p, 3)
        out["method"] = "hypergeometric: another matching card among the other 6 cards of the opening hand"
    elif (stat.get("controller") == "opponent" or stat.get("owner") == "opponent") and opponent is not None:
        out["opponentShare"] = round(opponent.share(stat.get("where")), 3)
        out["method"] = "share of the opponent's deck matching the filter"
    elif stat.get("of") == "spellsCast":
        out["freeSpells"] = sum(f["copies"] for f in feeders if f["manaValue"] == 0 or f["freeCast"])
        out["netManaPositive"] = sum(f["copies"] for f in feeders if f["netMana"] > 0)
    return out


# -- the deck ----------------------------------------------------------------------------------------------


def deck_factors(deck: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]], *,
                 opponent: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] | None = None,
                 life: int = LIFE, measure: bool = False, samples: int = 300) -> dict[str, Any]:
    """The deck's stats (merged by filter + scope), each with its payoffs, feeders, numbers and goals; per
    card its factors. `measure`: the clock sensitivity of growth factors and the storm chain (slower)."""
    view = Deck.of(deck)
    them = Deck.of(opponent) if opponent is not None else None
    per_card: dict[str, list[dict[str, Any]]] = {}
    stats: dict[str, dict[str, Any]] = {}
    goals: list[dict[str, Any]] = []
    for name, card in view.cards.items():
        factors = card_factors(card, life=life)
        per_card[name] = [f.as_dict() for f in factors]
        for factor in factors:
            if factor.stat is None:
                continue
            key = stat_key(factor.stat)
            entry = stats.setdefault(key, {"key": key, "stat": factor.stat, "label": stat_label(factor.stat),
                                           "payoffs": []})
            entry["payoffs"].append({"card": name, "family": factor.family, "unit": factor.unit,
                                     **({"cap": factor.cap} if factor.cap is not None else {}),
                                     **({"threshold": factor.threshold} if factor.threshold else {})})
            if factor.goal:
                goals.append({"card": name, **factor.goal})
    for entry in stats.values():
        feeders, note = stat_feeders(entry["stat"], view, them)
        entry["feeders"] = feeders
        if note:
            entry["note"] = note
        entry["measured"] = stat_measure(entry["stat"], view, feeders, them)
        if measure and entry["stat"].get("of") == "spellsCast":
            entry["measured"].update(storm_sensitivity(view, feeders, samples=samples))
    result: dict[str, Any] = {"stats": list(stats.values()), "cards": per_card, "goals": goals}
    # Extraction only: the zones a card works from (and who puts it there), and object-state conditions.
    result["zones"] = {name: [{**a, "feeders": zone_feeders(a, view, name)} for a in zone_affinity(card)]
                       for name, card in view.cards.items() if zone_affinity(card)}
    result["states"] = {name: [{**s, "feeders": state_feeders(s["stat"], view)} for s in state_conditions(card)]
                        for name, card in view.cards.items() if state_conditions(card)}
    if measure:
        result["growth"] = measure_growth(deck, samples=samples)
        for row in result["growth"]:
            stats[row["stat"]]["measured"]["fedVsStarved"] = {"fed": row["fed"], "starved": row["starved"]}
    if opponent is not None:
        # Sideboard included: a negator is often a sideboard card. Its value is the stat's fed-vs-starved
        # sensitivity (`measured.fedVsStarved` when measured), linked here, not simulated again.
        result["negators"] = negators(result["stats"], opponent, view)
        for row in result["negators"]:
            row["value"] = {key: stats[key]["measured"].get("fedVsStarved") for key in row["negates"]
                            if stats[key]["measured"].get("fedVsStarved")}
    return result


# -- zone affinity and state conditions (extraction only) ---------------------------------------------------

KEYWORD_ZONES = {
    # keyword: (the zone it works from, what it does there, the operations that put the card there)
    "madness": ("hand", "cast when discarded", ("discard",)),
    "flashback": ("graveyard", "cast from the graveyard", ("discard", "mill", "resolves")),
    "retrace": ("graveyard", "cast from the graveyard", ("discard", "mill", "resolves")),
    "jumpStart": ("graveyard", "cast from the graveyard", ("discard", "mill", "resolves")),
    "escape": ("graveyard", "cast from the graveyard", ("discard", "mill", "resolves", "dies")),
    "unearth": ("graveyard", "return from the graveyard", ("discard", "mill", "dies")),
    "embalm": ("graveyard", "activate from the graveyard", ("discard", "mill", "dies")),
    "eternalize": ("graveyard", "activate from the graveyard", ("discard", "mill", "dies")),
    "dredge": ("graveyard", "return instead of a draw", ("discard", "mill", "dies")),
    "cycling": ("hand", "activate from hand", ()),
}
"""Keyword semantics (the comprehensive rules), not card names: the zone each keyword works from."""
OPERATIONS = {"discard": {"discard", "discardSelf"}, "mill": {"mill", "surveil", "libraryToGraveyard"},
              "dies": {"sacrificeSelf", "sacrifice"}}
STATES = {"hasCounter", "isTapped", "isUntapped", "isAttacking", "isBlocking", "isModified", "isEquipped",
          "isEnchanted"}
STATE_PRODUCERS = {"hasCounter": {"putCounters", "putEnteringCounters"}, "isTapped": {"tapPermanent", "tapPermanents"},
                   "isUntapped": {"untapPermanent", "untapPermanents"}, "isEquipped": {"attachPermanent", "equip"},
                   "isEnchanted": {"attachPermanent", "enchant"}, "isModified": {"putCounters", "attachPermanent",
                                                                                 "equip", "enchant"}}


def zone_affinity(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The zones other than the battlefield and the stack where the card's abilities work, from its IR:
    `activeWhile inZone`, abilities activated from a zone, zone keywords (flashback, madness, dredge...),
    triggers on the card itself leaving play. Each with the operations that put it there."""
    out: list[dict[str, Any]] = []
    for rule in [r for r in card.get("rules") or [] if isinstance(r, Mapping)]:
        kind = rule.get("kind")
        active: Mapping[str, Any] = rule["activeWhile"] if isinstance(rule.get("activeWhile"), Mapping) else {}
        zone = active.get("zone")
        zone = zone.get("kind") if isinstance(zone, Mapping) else zone
        if active.get("kind") == "inZone" and zone not in {None, "battlefield", "stack", "stackOrCast"}:
            out.append({"zone": zone, "value": "static ability", "operations": [], "via": "activeWhile"})
        if rule.get("activationZone") and rule.get("activationZone") != "battlefield":
            out.append({"zone": rule["activationZone"], "value": "activated from there", "operations": [],
                        "via": str(kind)})
        if kind == "keywordAbility":
            keyword = str((rule.get("ability") or {}).get("kind"))
            if keyword in KEYWORD_ZONES:
                where, value, operations = KEYWORD_ZONES[keyword]
                ops = [o for o in operations if o != "resolves" or not _is_permanent_card(card)]
                out.append({"zone": where, "value": value, "operations": ops, "via": keyword})
        if kind == "triggeredAbility":
            event = rule.get("event") or {}
            for ev in (event.get("events") or []) if event.get("kind") == "oneOf" else [event]:
                if _self(ev.get("object")) and ev.get("kind") in {"permanentDied", "permanentLeftBattlefield"}:
                    out.append({"zone": "graveyard" if ev["kind"] == "permanentDied" else "leavesBattlefield",
                                "value": "trigger when it leaves play", "operations": ["dies"], "via": ev["kind"]})
                elif _self(ev.get("object")) and ev.get("kind") not in {"enterBattlefield", "wouldEnterBattlefield"} \
                        and ev.get("kind") in {"cardDiscarded", "cardMilled", "cardPutIntoGraveyard", "cardExiled"}:
                    out.append({"zone": "graveyard", "value": f"trigger on {ev['kind']}", "operations": [ev["kind"]],
                                "via": ev["kind"]})
    return out


def zone_feeders(affinity: Mapping[str, Any], deck: Deck, card: str) -> list[dict[str, Any]]:
    """The deck cards that perform the affinity's operations on my own cards (discard outlets, self-mill,
    sacrifice outlets); `resolves` is the card itself being cast."""
    rows = []
    for operation in affinity.get("operations") or []:
        hows = OPERATIONS.get(operation, set())
        for name, other in deck.cards.items():
            for feed in graveyard_moves(other):
                # Another card moving only itself (a land sacrificing itself) does not move this card.
                if feed.how in hows and not (feed.source == "self" and name != card):
                    rows.append({"card": name, "copies": deck.copies[name], "operation": operation, "how": feed.how})
        if operation == "resolves":
            rows.append({"card": card, "copies": deck.copies.get(card, 0), "operation": "resolves", "how": "cast"})
    return rows


def state_conditions(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Payoffs conditioned on an object's state (has a +1/+1 counter, tapped, attacking, equipped...), read
    from the condition and filter nodes of the IR; each as a generic stat key."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rule in [r for r in card.get("rules") or [] if isinstance(r, Mapping)]:
        for node in _walk(rule):
            kind = node.get("kind")
            if kind not in STATES:
                continue
            stat = {"stat": "state", "state": kind, **({"counter": node["counter"]} if node.get("counter") else {})}
            key = stat_key(stat)
            if key in seen:
                continue
            seen.add(key)
            row = {"stat": stat, "statKey": key, "rule": rule.get("kind"),
                   "supported": kind in STATE_PRODUCERS or kind in {"isAttacking", "isBlocking"}}
            if not row["supported"]:
                row["note"] = f"producers of {kind} not modelled"
            out.append(row)
    return out


def state_feeders(stat: Mapping[str, Any], deck: Deck) -> list[dict[str, Any]]:
    """The deck cards whose IR produces the state: counters put (of that kind), tap / untap effects,
    attachments (equip, enchant); attacking: every creature of the deck can."""
    state = stat.get("state")
    if state in {"isAttacking", "isBlocking"}:
        return [{"card": n, "copies": deck.copies[n], "how": "creature"} for n, c in deck.cards.items()
                if "Creature" in str(c.get("typeLine") or "")]
    kinds = STATE_PRODUCERS.get(str(state), set())
    rows = []
    for name, card in deck.cards.items():
        rules = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]
        hows = {str(n.get("kind")) for n in _walk(rules) if n.get("kind") in kinds
                and (not stat.get("counter") or n.get("counter") == stat["counter"])}
        hows |= {k for k in _keywords(rules) if k in kinds}
        if hows:
            rows.append({"card": name, "copies": deck.copies[name], "how": sorted(hows)})
    return rows


# -- negators: the opponent's cards that turn a stat off -----------------------------------------------------


def _graveyard_stat(stat: Mapping[str, Any]) -> bool:
    """A stat that needs my cards to reach (or stay in) my graveyard."""
    if stat.get("stat") == "event" and stat.get("event") == "move":
        return stat.get("owner") in {"me", "any"} and "graveyard" in {stat.get("to"), stat.get("from")}
    return stat.get("zone") == "graveyard" and stat.get("owner") in {"me", "any"}


def _hits_me(player: Any) -> bool:
    """A player expression of the negator's card covers its opponent (me)."""
    return _side(player) in {"opponent", "any", "target"}


def card_negations(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the card turns off on the other side, from its IR: graveyard replacements (cards that would
    go to my graveyard are exiled), one-shot exiles of my graveyard, prohibitions on activated abilities."""
    rules = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]
    out: list[dict[str, Any]] = []
    for rule in rules:
        for modifier in rule.get("modifiers") or [] if rule.get("kind") == "staticAbility" else []:
            kind = modifier.get("kind")
            if kind == "replaceGraveyardDestination" and _hits_me(modifier.get("graveyardOwners")) \
                    and (modifier.get("to") or {}).get("kind") != "graveyard":
                out.append({"kind": "replacement", "what": "graveyard", "where": modifier.get("where"),
                            "text": f"cards that would go to my graveyard go to {(modifier.get('to') or {}).get('kind')}"})
            elif kind == "prohibitActivation":
                abilities = modifier.get("abilities") or {}
                out.append({"kind": "prohibition", "what": "activatedAbilities",
                            "sourceWhere": abilities.get("sourceWhere"), "where": abilities.get("where"),
                            "text": f"no activated abilities of {filter_label(abilities.get('sourceWhere'))} sources"})
        for node in _walk(rule.get("effects") or []):
            cards = node.get("cards") if node.get("kind") == "moveCards" else None
            zone = (cards or {}).get("zone") or {}
            if isinstance(cards, Mapping) and cards.get("kind") == "cardsInZone" and zone.get("kind") == "graveyard" \
                    and _hits_me(zone.get("player") or zone.get("players")) \
                    and (node.get("to") or {}).get("kind") != "graveyard":
                out.append({"kind": "oneShot", "what": "graveyard",
                            "text": "exiles my graveyard once"})
    return out


def negators(stats: Sequence[Mapping[str, Any]], opponent: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]],
             deck: Deck | None = None) -> list[dict[str, Any]]:
    """Per opponent card (sideboard included) that negates one of `stats` (`deck_factors` entries): which
    stats it turns off and how, and the feeders it stops (a prohibition on their activated abilities)."""
    items = opponent.values() if isinstance(opponent, Mapping) else opponent
    seen: dict[str, Mapping[str, Any]] = {}
    for card in items:
        seen.setdefault(str(card["name"]), card)
    out = []
    for name, card in seen.items():
        for negation in card_negations(card):
            hit: list[str] = []
            stopped: list[dict[str, Any]] = []
            for entry in stats:
                stat = entry["stat"]
                if negation["what"] == "graveyard" and _graveyard_stat(stat):
                    if negation["kind"] == "replacement" or stat.get("stat") == "count":
                        hit.append(entry["key"])
                elif negation["kind"] == "prohibition":
                    for feeder in entry.get("feeders") or []:
                        source = (deck.cards.get(feeder["card"]) if deck else None) or {}
                        activated = feeder.get("ability") == "activatedAbility" or (
                            feeder.get("ability") == "manaAbility" and not (negation.get("where") or {}))
                        if activated and source and card_matches(source, negation.get("sourceWhere")):
                            stopped.append({"stat": entry["key"], "card": feeder["card"]})
            if hit or stopped:
                out.append({"card": name, "kind": negation["kind"], "text": negation["text"],
                            "negates": hit, "stopsFeeders": stopped,
                            **({"sideboard": True} if card.get("isSideboard") else {})})
    return out


# -- the clock: bodies that grow with events my deck produces ----------------------------------------------


@dataclass
class Grower:
    goal: str
    stat: dict[str, Any]
    key: str
    power: float
    toughness: float
    cap: float | None
    per_batch: bool
    """oneOrMore: one batch of moved cards is one event; else each card counts."""
    feeds: dict[str, list[tuple[float, float, str, int, bool]]]
    """card -> [(P(event) per use, cards per use, timing, mana value, needs a target)]."""
    rate: float = 0.0
    """Expected events a turn (steady state), for the alone curve."""

    @property
    def feeders(self) -> set[str]:
        return set(self.feeds)

    def gain(self, events: float) -> float:
        return min(self.cap, events) if self.cap is not None else events


def growers(search: LineSearch) -> list[Grower]:
    """The threats of `search` whose body grows with an event my own deck produces (generic over the
    event's filter: matched against every deck card's moves)."""
    deck = Deck({n: search.definitions.get(n) or {"name": n, **c} for n, c in search.cards.items()},
                dict(search.deck.copies))
    deck.copies = {n: k for n, k in deck.copies.items() if n in deck.cards}
    out = []
    for name, card in deck.cards.items():
        for factor in card_factors(card):
            stat = factor.stat
            if factor.family != "eventRate" or stat is None or not factor.unit.get("power"):
                continue
            if not (stat.get("event") == "move" and stat.get("to") == "graveyard" and stat.get("owner") == "me"):
                continue
            feeds: dict[str, list[tuple[float, float, str, int, bool]]] = {}
            for feeder, feeder_card in deck.cards.items():
                for feed in graveyard_moves(feeder_card):
                    once, cards = feed_value(feed, stat.get("where"), deck, origin=stat.get("from"))
                    if once > 0 or cards > 0:
                        feeds.setdefault(feeder, []).append((once, cards, feed.timing, feed.mana, feed.needs_target))
            per_batch = factor.aggregation == "oneOrMore"
            feeders = [{"copies": deck.copies[f], "eventsPerUse": u[0] if per_batch else u[1], "timing": u[2],
                        "needsTarget": u[4]} for f, uses in feeds.items() for u in uses]
            rate = stat_measure(stat, deck, feeders).get("eventsPerTurn", 0.0)
            out.append(Grower(name, stat, stat_key(stat), factor.unit["power"], factor.unit.get("toughness", 0.0),
                              factor.cap, per_batch, feeds, rate))
    return out


def event_schedule(order: Sequence[str], grower: Grower, lands: set[str], *, horizon: int, on_the_play: bool,
                   hand_size: int = HAND, target_odds: float = TARGET_ODDS) -> list[float]:
    """Events per turn (index 0 = turn 1) the deck's feeders produce in this library order: a land a turn
    in the order seen (a feeder land feeds the turn it is played), other feeders the first turn their mana
    value fits the lands in play, within that turn's mana."""
    from .line_odds import seen_cards

    out = [0.0] * horizon
    pool: list[str] = []
    drawn = 0
    in_play = 0
    for turn in range(1, horizon + 1):
        n = min(len(order), seen_cards(turn, on_the_play, hand_size))
        pool += list(order[drawn:n])
        drawn = n
        land = next((c for c in pool if c in lands), None)
        if land is not None:
            pool.remove(land)
            in_play += 1
            for once, cards, timing, _mana, needs in grower.feeds.get(land, []):
                if timing == "landDrop":
                    out[turn - 1] += (once if grower.per_batch else cards) * (target_odds if needs else 1.0)
        budget = in_play
        for card in sorted((c for c in pool if c in grower.feeds and c not in lands),
                           key=lambda c: min(u[3] for u in grower.feeds[c])):
            uses = [u for u in grower.feeds[card] if u[2] == "cast"]
            if not uses:
                continue
            mana = min(u[3] for u in uses)
            if mana > budget:
                continue
            budget -= mana
            pool.remove(card)
            for once, cards, _timing, _mana, needs in uses:
                out[turn - 1] += (once if grower.per_batch else cards) * (target_odds if needs else 1.0)
    return out


def measure_growth(deck: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]], *, samples: int = 300,
                   seed: int = 7) -> list[dict[str, Any]]:
    """Per growth factor of the deck: P(opponent dead by T6 / T10) and the mean lethal turn of the deck's
    clock with the factor fed (the events counted per library order) vs starved (no event)."""
    from . import build_effect_graph
    from .analysis import GraphIndex, chains
    from .lethal import MID_TURN, Clock, lethal_curve
    from .lethal import mean_turn as lethal_mean
    from .lines import run_lines

    cards = list(deck.values()) if isinstance(deck, Mapping) else list(deck)
    graph = build_effect_graph(cards)
    search, lines, _ = run_lines(graph, chains=chains(GraphIndex(graph)), samples=samples, definitions=cards)
    clock = Clock(search, lines)
    if not clock.growers:
        return []
    rng = random.Random(seed)
    library = [n for n, k in search.deck.copies.items() for _ in range(k)]
    orders = []
    for _ in range(samples):
        rng.shuffle(library)
        orders.append(list(library))
    rows = [clock.row(o) for o in orders]
    out = []
    for grower in clock.growers:
        fed = [clock.lethal(r, o).turn for r, o in zip(rows, orders, strict=True)]
        clock.starved = {grower.key}
        starved = [clock.lethal(r, o).turn for r, o in zip(rows, orders, strict=True)]
        clock.starved = set()
        a, b = lethal_curve(fed, clock.horizon), lethal_curve(starved, clock.horizon)
        out.append({"card": grower.goal, "stat": grower.key, "label": stat_label(grower.stat),
                    "fed": {f"pDeadT{MID_TURN}": a[MID_TURN - 1], f"pDeadT{clock.horizon}": a[-1],
                            "meanTurn": round(lethal_mean(fed, clock.horizon), 2)},
                    "starved": {f"pDeadT{MID_TURN}": b[MID_TURN - 1], f"pDeadT{clock.horizon}": b[-1],
                                "meanTurn": round(lethal_mean(starved, clock.horizon), 2)},
                    "eventsPerTurn": grower.rate, "samples": samples, "method": "monteCarlo"})
    return out


# -- storm: a greedy chain ---------------------------------------------------------------------------------


def storm_chain(hand: Sequence[str], library: Sequence[str], lands: int, parts: Mapping[str, Mapping[str, Any]]) -> int:
    """Spells cast in one turn by a greedy chain: mana = lands in play; cast the best net-mana spell that is
    affordable, then the cheapest; draws add the next library cards; reducers lower later costs."""
    mana = float(lands)
    reduction = 0
    hand = [c for c in hand if c in parts]
    for card in [c for c in hand if parts[c].get("handMana")]:
        hand.remove(card)  # exiled from hand for mana: no spell cast
        mana += parts[card]["handMana"]
    library = list(library)
    count = 0
    while True:
        def cost(c: str, reduction: int = reduction) -> float:
            p = parts[c]
            return 0.0 if p["freeCast"] else max(0.0, p["manaValue"] - reduction)

        options = [c for c in hand if cost(c) <= mana]
        if not options:
            return count
        pick = max(options, key=lambda c: (parts[c]["netMana"] + (parts[c]["manaValue"] - cost(c)) > 0,
                                           parts[c]["netMana"], parts[c]["reduction"], parts[c]["draws"], -cost(c)))
        hand.remove(pick)
        mana -= cost(pick)
        p = parts[pick]
        mana += max(0, p["netMana"] + p["manaValue"])
        reduction += p["reduction"]
        for _ in range(p["draws"]):
            if library:
                drawn = library.pop(0)
                if drawn in parts:
                    hand.append(drawn)
        count += 1


def storm_sensitivity(deck: Deck, feeders: Sequence[Mapping[str, Any]], *, samples: int = 300, seed: int = 11,
                      turn: int = STORM_TURN) -> dict[str, Any]:
    """Mean greedy storm count on turn `turn` (on the play: lands in play = lands seen, at most `turn`),
    with the deck as it is vs with the net-mana / free / reducer / draw feeders blanked."""
    parts = {f["card"]: f for f in feeders}
    helpers = {f["card"] for f in feeders if f["netMana"] > 0 or f["freeCast"] or f["reduction"] or f["draws"]
               or f["handMana"]}
    lands = {n for n, c in deck.cards.items() if _land(c)}
    rng = random.Random(seed)
    library = [n for n, k in deck.copies.items() for _ in range(k)]
    seen = HAND + turn - 1
    totals = [0.0, 0.0]
    for _ in range(samples):
        rng.shuffle(library)
        top, rest = library[:seen], library[seen:]
        in_play = min(turn, sum(1 for c in top if c in lands))
        totals[0] += storm_chain(top, rest, in_play, parts)
        starved = {k: v for k, v in parts.items() if k not in helpers}
        totals[1] += storm_chain(top, rest, in_play, starved)
    return {"stormWith": round(totals[0] / samples, 2), "stormWithoutHelpers": round(totals[1] / samples, 2),
            "helpers": sorted(helpers), "stormTurn": turn,
            "method": f"greedy one-turn chain on turn {turn}, generic mana (colours ignored), all cards seen kept"
                      f" for that turn, extra casts (flashback) not used, {samples} samples"}
