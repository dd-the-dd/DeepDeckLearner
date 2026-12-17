"""Line analysis: a best-first (A*) search for a deck's winning lines in the first turns.

A line is a goal (a threat that advances the clock) plus the steps that get it
there, read from the effect graph: the threat's cast routes (hard cast,
alternative cost, reanimation with a way to bin it first, "put from hand",
casting permissions) and, for a condition such as Field of the Dead's seven
land names, the chains of the analysis that feed it. Each step is a piece
group (any of its alternatives) with its mana; see `line_odds`.

Search: a node is a partial line (the goal, the groups chosen so far, the
requirements still open). Its priority is an upper bound of its value,
impact x mean P(by turn 1..H) (impact: the absolute share of a win the threat
delivers, `win.impact`), because adding a piece or mana can only lower
the odds; turns before the earliest turn its mana allows (a lower bound) count
as zero. Nodes are expanded best first; a node whose bound is below the
threshold by the horizon is pruned with the reason. Complete lines come out in
order of value; equivalent lines (same pieces and mana) are merged.
"""

from __future__ import annotations

import heapq
import itertools
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .cast_profile import parse_cost
from .cast_report import card_condition, card_effect, card_rider
from .distributions import at_least, mean, quantity_distribution, rounded
from .land_play import LandEngine
from .line_odds import (
    ZERO,
    Alternative,
    Cost,
    DeckView,
    Group,
    LineModel,
    add_costs,
    cost_key,
    cost_text,
    cost_total,
    exact_curve,
)
from .line_sim import condition_curve, support_effect
from .win import Push, WinTargets, combat_push, impact, toxic_of

if TYPE_CHECKING:
    from .factors import Grower

HORIZON = 6
THRESHOLD = 0.02
MAX_NODES = 400
MAX_LINES = 12
MAX_PRUNED = 12
MAX_SUPPORTS = 6
CHEAT_KINDS = ("reanimation", "fromHand", "permission")
PITCH_TURN = 4
"""The turn a pitch line's note gives the odds of holding its fodder by."""
ROLE_TEXT = {
    "threat": "Cast {alts}",
    "land": "Play {alts}",
    "binner": "Put {goal} into the graveyard with {alts}",
    "outlet": "Discard {goal} with {alts}",
    "inHand": "Have {alts} in hand",
    "reanimation": "Reanimate {goal} with {alts}",
    "fromHand": "Put {goal} into play from hand with {alts}",
    "permission": "Play {alts}, then cast {goal} for free",
    "stopper": "Play {alts}: entering triggers nothing",
    "deathTrigger": "Play {alts}: a dying creature deals its power",
    "fling": "In response to the trigger, sacrifice {goal} with {alts}: damage equal to its power",
    "powerToCards": "In response to the trigger, sacrifice {goal} to {alts}: draw cards equal to its power",
    "copy": "Play {alts} and copy {goal} (the copy does not enter: no counters)",
    "dyingCreature": "Play {alts}, which deals its power when it dies",
    "pump": "Cast {alts} exiling a card: +X where X is its mana value",
    "pitch": "Have {alts} in hand to exile",
    "support": "Cast {alts}",
    "supportLand": "Play {alts}",
    "loopPiece": "Have {alts} on the battlefield",
    "loopFinisher": "Finish with {alts}",
    "librarySetter": "Cast {alts}, putting the win card and draws in the pile",
    "draw": "Draw into the pile with {alts}",
    "loopBinner": "Put {label} into the graveyard with {alts}",
    "loopOutlet": "Discard {label} with {alts}",
}




def percent(p: float) -> str:
    """Percentage: 0.3%, 12%."""
    value = p * 100
    text = f"{value:.1f}" if value < 10 else f"{value:.0f}"
    return text + "%"


@dataclass(order=True)
class Node:
    priority: float
    order: int
    goal: tuple[str, ...] = field(compare=False)
    family: str = field(compare=False)
    groups: tuple[Group, ...] = field(compare=False)
    open: tuple[tuple[str, Any], ...] = field(compare=False)
    impact: float = field(compare=False)
    condition: dict[str, Any] | None = field(compare=False, default=None)
    supports: tuple[str, ...] = field(compare=False, default=())
    notes: list[str] = field(compare=False, default_factory=list)
    damage: float = field(compare=False, default=0.0)
    timing: str = field(compare=False, default="")
    """When the last piece is cast, if the line needs a window: "unblocked" = after blockers are declared,
    on a goal creature that attacks and is not blocked (its own combat-damage trigger finishes the line)."""
    """Non-combat damage (a fling) or cards drawn (`powerToCards`) the family converts the goal into."""
    gain: Push | None = field(compare=False, default=None)
    """A loop line's gain per iteration (`loops.Loop.gain`): the axis it wins on."""


@dataclass
class FoundLine:
    goal: tuple[str, ...]
    family: str
    groups: tuple[Group, ...]
    impact: float
    curve: list[float]
    method: str
    model: LineModel
    condition: dict[str, Any] | None = None
    supports: tuple[str, ...] = ()
    notes: list[str] = field(default_factory=list)
    reason: str = ""
    damage: float = 0.0
    """Non-combat damage (a fling) or cards drawn (`powerToCards`): see `Node.damage`."""
    lock: tuple[Any, ...] = ()
    """A lock line's effects (`locks.LockEffect`)."""
    gain: Push | None = None
    """A loop line's gain per iteration: see `Node.gain`."""
    exact: list[float] | None = None
    """With land engines: the one-land-a-turn curve (exact, or the names condition's own simulation)."""

    @property
    def score(self) -> float:
        return self.impact * sum(self.curve) / len(self.curve)

    def signature(self) -> tuple[Any, ...]:
        groups = sorted((g.phase, g.land, g.delay, tuple(sorted((a.card, a.cost, a.then) for a in g.alternatives)))
                        for g in self.groups)
        return tuple(groups), str(self.condition), self.supports


class LineSearch:
    skip_families: frozenset[str] = frozenset()
    """Line families `run` does not start (`run_lines`)."""

    def __init__(self, graph: Mapping[str, Any], side: str = "me", *, chains: Sequence[Mapping[str, Any]] | None = None,
                 horizon: int = HORIZON, threshold: float = THRESHOLD, on_the_play: bool = True,
                 samples: int = 2000, max_nodes: int = MAX_NODES,
                 definitions: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] | None = None,
                 deck: DeckView | None = None, win: WinTargets | None = None) -> None:
        """`definitions`: the compiled cards (with `rules`) of this side, for the lethal layer (tokens,
        keywords); `deck`: a changed decklist view (an opponent's lock applied to my mana); `win`: the
        opponent's thresholds (life, poison, library; Commander's 40 life and 21 commander damage)."""
        self.graph = graph
        self.side = side
        self.horizon = horizon
        self.threshold = threshold
        self.on_the_play = on_the_play
        self.samples = samples
        self.max_nodes = max_nodes
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.cards = {c["name"]: c for c in graph["cards"] if c["side"] == side}
        self.deck = deck or DeckView.from_graph_cards(list(self.cards.values()))
        self.definitions: dict[str, Mapping[str, Any]] = {}
        self.set_definitions(definitions)
        self.win = win or WinTargets.for_deck(self.deck.size)
        self.routes: dict[str, list[dict[str, Any]]] = {}
        for node in graph["nodes"]:
            if node["type"] == "route" and node["side"] == side:
                self.routes.setdefault(str(node["card"]), []).append(node)
        self.chains = [c for c in chains or [] if c.get("side") == side]
        self._curves: dict[tuple[Any, ...], list[float]] = {}
        self._models: dict[tuple[Any, ...], LineModel] = {}
        self.max_land_mana = max((len(u) for u in self.deck.lands.values()), default=1) or 1
        self.fast_mana = sum(len(u) * self.deck.copies[n] for n, u in self.deck.oneshot.items()) \
            + 2 * sum(self.deck.copies[n] for n in self.deck.rituals)
        self.expanded = 0
        self.seconds = 0.0
        self._engine: LandEngine | None = None
        self._growers: list[Grower] | None = None

    def growers(self) -> list[Grower]:
        """Threats whose body grows with an event the deck produces (`factors.growers`), built once."""
        if self._growers is None:
            from .factors import growers

            self._growers = growers(self)
        return self._growers

    def land_engine(self) -> LandEngine:
        """The deck's land engines (`land_play.LandEngine`), built once; `.active` says whether it has any."""
        if self._engine is None:
            self._engine = LandEngine(self.graph, self.side, self.deck, self.on_the_play)
        return self._engine

    def engine_curve(self, line: FoundLine, horizon: int) -> list[float]:
        """P(line online by T), T = 1..horizon, with the deck's land engines: the exact one-land-a-turn curve
        plus the engine's gain over the shared orders (a names condition: the play-out's own turn)."""
        engine = self.land_engine()
        model = line.model if line.model.horizon >= horizon else LineModel(line.groups, self.deck, horizon)
        if line.condition:
            return engine.curve(model, horizon, self.samples, line.goal, names=True)
        exact = line.exact if line.exact is not None and len(line.exact) == horizon else             exact_curve(model, horizon, on_the_play=self.on_the_play)
        return engine.curve(model, horizon, self.samples, line.goal, exact=exact)

    def set_definitions(self, definitions: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] | None) -> None:
        if not definitions:
            return
        items = definitions.values() if isinstance(definitions, Mapping) else definitions
        for card in items:
            if not card.get("isSideboard") and str(card.get("name")) in self.cards:
                self.definitions.setdefault(str(card["name"]), card)

    # -- goals and first steps ---------------------------------------------------------

    def push(self, name: str) -> tuple[Push, Push]:
        """(what the card does to the opponent's axes the turn it lands, what it does each turn after):
        its power attacks each turn (as poison with infect, plus toxic), its damage hits once; poison
        counters and milled cards come once from a spell, each turn from a permanent's ability."""
        effect = card_effect(self.graph, self.nodes, f"{self.side}:{name}")
        rules = (self.definitions.get(name) or {}).get("rules") or []
        from .lethal import keywords_of

        attack = combat_push(effect["power"], keywords_of(rules), toxic_of(rules))
        extra = Push(poison=effect.get("poison", 0.0), mill=effect.get("mill", 0.0))
        spell = any(t in str((self.cards.get(name) or {}).get("typeLine") or "") for t in ("Instant", "Sorcery"))
        once = Push(life=effect["damage"]) + (extra if spell else Push())
        return once, attack + (Push() if spell else extra)

    def threats(self) -> dict[str, float]:
        """Every card that moves an axis of the win, with its absolute impact (`win.impact`)."""
        out = {}
        for name in self.cards:
            once, per_turn = self.push(name)
            size = impact(once, per_turn, self.win)
            if size > 0:
                out[name] = size
        return out

    def rider_lines(self) -> list[Node]:
        """Lines for a creature that loses itself as it enters (Phyrexian Dreadnought): never a threat
        alone, but one with a piece that stops enter triggers (Torpor Orb), turns its death into damage
        (Stalking Vengeance) or flings it in response to the trigger (Self-Destruct)."""
        side = self.side
        stoppers: dict[str, Cost] = {}
        converters: dict[str, Cost] = {}
        flings: dict[str, Cost] = {}
        drawers: dict[str, Cost] = {}
        died = f"event:{side}:permanentDied"
        converting = {e["to"] for e in self.graph["edges"] if e["type"] == "triggersOn" and e["from"] == died}
        for edge in self.graph["edges"]:
            card = str((edge.get("provenance") or {}).get("card") or "")
            if edge["side"] != side or card not in self.cards:
                continue
            if edge["type"] == "enables" and edge.get("stops") == "enterTriggers" and edge["to"] == f"perm:{side}:stopsEnterTriggers":
                stoppers[card] = self.cost(card)
            elif edge["type"] == "targets" and edge.get("powerOf") == "triggering" and edge["from"] in converting:
                converters[card] = self.cost(card)
            elif edge["type"] == "targets" and edge.get("powerOf") in {"ownCreature", "sacrificed"}:
                flings[card] = self.cost(card)
            elif edge["type"] == "produces" and edge["to"] == f"res:{side}:hand" and edge.get("powerOf") == "sacrificed":
                drawers[card] = self.cost(card)
        nodes: list[Node] = []
        for name in self.cards:
            effect = card_effect(self.graph, self.nodes, f"{side}:{name}")
            rider = card_rider(self.nodes, f"{side}:{name}")
            value = effect.get("riderPower", 0.0)
            if rider is None or value <= 0:
                continue
            kept = impact(Push(), Push(life=value), self.win)
            dealt = impact(Push(life=value), Push(), self.win)
            threat = Group("threat", name, (Alternative(name, self.cost(name)),))
            options = [("stopper", stoppers if rider["when"] == "enters" else {}, "setup"),
                       ("deathTrigger", converters, "setup"), ("fling", flings, "deploy"),
                       ("powerToCards", drawers, "deploy")]
            for family, pieces, phase in options:
                pieces = {c: cost for c, cost in pieces.items() if c != name}
                if not pieces:
                    continue
                group = Group(family, family, tuple(Alternative(c, cost) for c, cost in sorted(pieces.items())),
                              phase=phase)
                # Cards are an advantage, not a win: half the weight of a clock of the same size.
                weight = 0.5 * min(1.0, value / 12) if family == "powerToCards" else \
                    kept if family == "stopper" else dealt
                node = self._node((name,), family, (group, threat), (), weight)
                node.damage = value
                nodes.append(node)
                if family == "stopper":
                    # The same line with the threat searched onto the battlefield (Urza's Saga, chapter III):
                    # it never enters from the stack, so a stopper in play still keeps its rider off.
                    for tutor, delay in sorted(self.tutors(name).items()):
                        searched = Group("threat", f"{tutor} (searches {name})", (Alternative(tutor, self.cost(tutor)),),
                                         land=bool(self.cards[tutor]["profile"].get("isLand")), delay=delay)
                        found = self._node((name,), family, (group, searched), (), weight)
                        found.damage = value
                        found.notes = [f"{tutor} puts {name} onto the battlefield from the library"
                                       + (f", {delay} turn{'s' if delay > 1 else ''} after it enters." if delay else ".")]
                        nodes.append(found)
                if family == "powerToCards":
                    node.notes = [
                        f"Sacrificed as an additional cost, trigger on the stack: draws {value:g} cards"
                        " (card advantage, not a win)."]
        return nodes

    def pump_lines(self) -> list[Node]:
        """A creature that deals its power as damage when it dies (Heartfire Hero, Cacophony Scamp) plus a
        pump whose X is the mana value of a card exiled from hand (Blazing Shoal): the pitched card's mana
        value becomes damage. The fodder is whatever matches the pitch filter (a red card for Shoal)."""
        from .cast_profile import matches

        side = self.side
        dying: dict[str, Cost] = {}
        for edge in self.graph["edges"]:
            card = str((edge.get("provenance") or {}).get("card") or "")
            if edge["side"] == side and edge["type"] == "targets" and edge.get("powerOf") == "self"                     and card in self.cards and "Creature" in str(self.cards[card].get("typeLine")):
                dying[card] = self.cost(card)
        nodes: list[Node] = []
        if not dying:
            return nodes
        # A dying creature that sacrifices itself when it deals combat damage to a player (Cacophony
        # Scamp): its power is spent twice, once in combat and once as it dies.
        hit_abilities = {e["to"] for e in self.graph["edges"] if e["side"] == side and e["type"] == "triggersOn"
                         and self.nodes.get(e["from"], {}).get("event") == "combatDamageToPlayer"}
        attack_sacrifice = {
            str((e.get("provenance") or {}).get("card")) for e in self.graph["edges"]
            if e["side"] == side and e["type"] == "consumes" and e["to"] in hit_abilities
            and e["from"] in {f"res:{side}:permanents", f"res:{side}:creatures"}
        } & set(dying)
        for pump, info in self.cards.items():
            pumps = any(e["side"] == side and e["type"] == "produces" and e["to"] == f"res:{side}:creatures"
                        and (e.get("provenance") or {}).get("card") == pump
                        and (e.get("quantity") or {}).get("kind") == "decisionResult" for e in self.graph["edges"])
            alts = [a for a in info["profile"].get("alternativeCosts") or [] if a.get("pitchX") == "manaValue"]
            if not pumps or not alts:
                continue
            fodder = {}
            for name, card in self.cards.items():
                value = int(parse_cost(card.get("manaCost"))["total"])
                if value > 0 and matches(card, alts[0]["exileFromHand"]) and (name != pump or self.deck.copies[name] > 1):
                    fodder[name] = value
            if not fodder:
                continue
            best = max(fodder.values())
            # The pitch worth making: within half of the biggest one.
            chosen = {n: v for n, v in fodder.items() if v * 2 >= best}
            value = min(chosen.values())
            def power(name: str) -> float:
                text = str(self.cards[name].get("power") or "")
                return float(text) if text.isdigit() else 0.0

            size = impact(Push(life=value + max(power(c) for c in dying)), Push(), self.win)
            creatures = tuple(sorted(dying))
            groups = (
                Group("dyingCreature", "creature", tuple(Alternative(c, dying[c]) for c in creatures), phase="setup"),
                Group("pump", pump, (Alternative(pump),)),
                Group("pitch", "card to exile", tuple(Alternative(n) for n in sorted(chosen))),
            )
            node = self._node(creatures, "pumpToDamage", groups, (), size)
            node.damage = value + max(power(c) for c in dying)
            nodes.append(node)
            if attack_sacrifice:
                # Cast on one turn, attack on the next: pumped in combat, the hit triggers its own sacrifice.
                attackers = tuple(sorted(attack_sacrifice))
                twice = 2 * (value + max(power(c) for c in attackers))
                attack = (Group("dyingCreature", "creature", tuple(Alternative(c, dying[c]) for c in attackers),
                                phase="setup", delay=1),) + groups[1:]
                hit = self._node(attackers, "pumpToDamage", attack, (), impact(Push(life=twice), Push(), self.win))
                hit.damage = twice
                hit.timing = "unblocked"
                hit.notes = [
                    f"{' / '.join(attackers)} attacks the turn after it is cast, {pump} pumps it by {value} or more,"
                    f" it deals {twice // 2:g} combat damage, sacrifices itself on the hit and deals"
                    f" {twice // 2:g} more as it dies: {twice:g} in all. Needs the attack unblocked.",
                ]
                nodes.append(hit)
            # The pitch group above needs the fodder seen; a pilot keeps it for the line (and the big
            # fodder worth pitching can rarely be cast first). Shown: the plain hand odds of `pitch_odds`.
            from .interaction import describe_filter, pitch_fodder, pitch_odds

            where = alts[0]["exileFromHand"]
            copies = sum(self.deck.copies.get(n, 0) for n in chosen) - (1 if pump in chosen else 0)
            any_fodder = pitch_fodder(self.cards, pump, where)
            in_hand = pitch_odds(copies, self.deck.size, PITCH_TURN, self.on_the_play)
            node.notes = [
                f"{pump} exiles a card from hand (mana value X) for +X: {value} or more"
                f" ({', '.join(f'{n} {v}' for n, v in sorted(chosen.items()))}).",
                f"{pump}: {any_fodder} other {describe_filter(where)} cards, {copies} worth {value} or more —"
                f" one in hand {round(in_hand * 100)}% of the time by T{PITCH_TURN}.",
                f"{' / '.join(creatures)} must die to deal its power: sacrifice, block or a deck effect.",
            ]
        return nodes

    def copy_lines(self, threats: Mapping[str, float]) -> list[Node]:
        """A land whose threat waits for its own counters to go (Dark Depths) with a land that becomes a
        copy of it without entering (Thespian's Stage): the copy has no counters."""
        side = self.side
        enablers: dict[str, Cost] = {}
        costs: dict[str, int] = {}
        for edge in self.graph["edges"]:
            if edge["side"] == side and edge["type"] == "consumes" and edge["from"] == f"res:{side}:mana"                     and edge.get("manaCost"):
                costs[edge["to"]] = cost_total(cost_key(parse_cost(edge["manaCost"])))
        for edge in self.graph["edges"]:
            card = str((edge.get("provenance") or {}).get("card") or "")
            if edge["side"] == side and edge["type"] == "copies" and not edge.get("entering")                     and card in self.cards and self.cards[card]["profile"]["isLand"]:
                # Its activation, plus the copy land's own mana (it taps itself).
                enablers[card] = (costs.get(edge["from"], 0) + 1, ())
        nodes: list[Node] = []
        for name in self.cards:
            condition = card_condition(self.graph, f"{side}:{name}")
            if not condition or condition["kind"] != "counterGate" or not enablers:
                continue
            power = card_effect(self.graph, self.nodes, f"{side}:{name}")["power"]
            size = threats.get(name) or impact(Push(), Push(life=power), self.win)
            gate = Group("land", name, (Alternative(name),), land=True)
            copy = Group("copy", "copy", tuple(Alternative(c, cost) for c, cost in sorted(enablers.items())), land=True)
            nodes.append(self._node((name,), "copy", (gate, copy), (), size))
        return nodes

    def tutors(self, name: str) -> dict[str, int]:
        """Cards that put `name` onto the battlefield from the library (a search whose filter it
        matches), with the turns before it arrives: a Saga's chapter N fires N - 1 turns after it enters."""
        from .cast_profile import matches

        side = self.side
        found: dict[str, int] = {}
        battlefield = {f"res:{side}:{r}" for r in ("permanents", "artifacts", "creatures", "lands")}
        for edge in self.graph["edges"]:
            origin = edge.get("provenance") or {}
            tutor = str(origin.get("card") or "")
            if (edge["side"] != side or edge["type"] != "moves" or edge["from"] != f"res:{side}:library"
                    or edge["to"] not in battlefield or tutor == name or tutor not in self.cards
                    or not edge.get("filter") or not matches(self.cards[name], edge["filter"])):
                continue
            rules = (self.definitions.get(tutor) or {}).get("rules") or []
            index = origin.get("ability")
            rule = rules[index] if isinstance(index, int) and index < len(rules) else {}
            event = rule.get("event") or {}
            chapters = [int(c["value"]) for c in event.get("chapters") or []
                        if isinstance(c, Mapping) and isinstance(c.get("value"), int)]
            delay = chapters[0] - 1 if event.get("kind") == "sagaChapterReached" and chapters else 0
            found[tutor] = min(delay, found.get(tutor, delay))
        return found

    def cost(self, name: str) -> Cost:
        return cost_key(self.cards[name]["profile"]["cost"]) if name in self.cards else ZERO

    def starts(self) -> list[Node]:
        threats = self.threats()
        nodes: list[Node] = self.rider_lines() + self.copy_lines(threats) + self.pump_lines()
        open_items: tuple[tuple[str, Any], ...]
        families: dict[tuple[str, str, int, float], dict[str, Any]] = {}
        for threat, size in threats.items():
            for route in self.routes.get(threat, []):
                kind = route["routeKind"]
                deploy = cost_key(route.get("deploy"))
                if kind in {"hardCast", "delve"} or (kind == "alternativeCost" and not route.get("pitch")):
                    if kind == "delve":
                        deploy = (max(0, deploy[0] - (self.horizon - 1)), deploy[1])
                    nodes.append(self.cast_node(threat, kind, deploy, size))
                elif kind == "landDrop":
                    group = Group("land", threat, (Alternative(threat),), land=True)
                    condition = card_condition(self.graph, f"{self.side}:{threat}")
                    if condition and condition["kind"] == "counterGate":
                        continue  # never online by itself: see copy_lines
                    open_items = (("condition", condition),) if condition else ()
                    nodes.append(self._node((threat,), kind, (group,), open_items, size, condition=condition))
                elif kind in CHEAT_KINDS and route.get("enabler"):
                    # Put onto the battlefield or cast for free: X is 0, it enters with its most counters.
                    options = self.enter_options(threat)
                    delay = self.enter_delay(threat, options[0]) if options else 0
                    # Threats of one size share a cheat line: reanimating a 1/1 is not the line that
                    # reanimates Griselbrand, so each impact is its own line.
                    family = families.setdefault((kind, str(route["enabler"]), delay, round(size, 2)),
                                                 {"threats": {}, "routes": []})
                    family["threats"][threat] = size
                    family["routes"].append(route)
        merged: dict[tuple[str, frozenset[str], int], list[dict[str, Any]]] = {}
        for (kind, _enabler, delay, _size), family in families.items():
            merged.setdefault((kind, frozenset(family["threats"]), delay), []).append(family)
        for (kind, goal_set, delay), parts in merged.items():
            goal = tuple(sorted(goal_set))
            best = max(i for p in parts for i in p["threats"].values())
            alternatives = []
            routes = [r for p in parts for r in p["routes"]]
            for part in parts:
                route = part["routes"][0]
                setup = route.get("setup")
                if setup:
                    alternatives.append(Alternative(str(route["enabler"]), cost_key(setup.get("mana")), cost_key(route.get("deploy"))))
                else:
                    alternatives.append(Alternative(str(route["enabler"]), cost_key(route.get("deploy"))))
            phase = "setup" if kind == "permission" else "deploy"
            enabler = Group(kind, kind, tuple(alternatives), phase=phase, delay=delay)
            groups: tuple[Group, ...] = (enabler,)
            open_items = ()
            if kind == "reanimation":
                binners = {b["card"]: b for r in routes for b in r.get("binners") or []}
                open_items = (("bin", tuple(binners.values())),)
            else:
                groups += (self._in_hand(goal, "deploy"),)
            node = self._node(goal, kind, groups, open_items, best)
            notes = [n for t in goal for o in self.enter_options(t)[:1] for n in [self.enter_note(t, o)] if n]
            if notes:
                node.notes = notes
            nodes.append(node)
        return nodes + self.loop_lines() + self.library_lines()

    def loop_lines(self) -> list[Node]:
        """Free repeatable loops (`loops.find_loops`, from the IR): unbounded on an axis, impact 1, a kill
        the turn the pieces are in place. A piece on the battlefield is cast (a setup piece when a creature
        without haste taps in the loop: in play since the turn before); a piece in the graveyard needs a
        card that puts it there, as a reanimation route's "bin" step: a search into the graveyard (Goblin
        Engineer) or a discard outlet with the piece in hand. Self-mill and a piece cast then sacrificed
        are not counted (approximation): a loop with no binner for its graveyard piece is no line."""
        from .cast_profile import matches
        from .loops import GRAVEYARD, find_loops
        from .routes import RouteFinder

        definitions = {n: d for n, d in self.definitions.items() if n in self.cards}
        if not definitions:
            return []
        loops = find_loops(definitions, self.deck.copies)
        binners = RouteFinder(self.graph).binners(self.side) if any(
            p.zone == GRAVEYARD for loop in loops for p in loop.pieces) else []
        nodes = []
        for loop in loops:
            groups: list[Group] = []
            open_items: list[tuple[str, Any]] = []
            for piece in loop.pieces:
                if piece.zone == GRAVEYARD:
                    usable = tuple(b for b in binners if b["card"] != piece.card
                                   and cost_total(cost_key(b["mana"])) < self.horizon
                                   and matches(definitions[piece.card], b.get("filter")))
                    open_items += [("loopBin", (piece.card, usable))] * piece.count
                    continue
                if piece.zone == "hand":
                    groups += [Group("inHand", piece.card, (Alternative(piece.card),), phase="deploy")] * piece.count
                    continue
                phase = "setup" if piece.card in loop.sick else "deploy"
                groups += [Group("loopPiece", piece.card, (Alternative(piece.card, self.cost(piece.card)),),
                                 phase=phase)] * piece.count
            if loop.casts and not loop.gain.any():
                # A spell loop only counts spells: it kills with a finisher (a storm spell, cast free in the
                # loop when its permission allows, or a cast-trigger payoff), seen by the turn it runs.
                finish = tuple(Alternative(card, ZERO if free else self.cost(card))
                               for card, free in loop.finishers if card in self.cards)
                if not finish:
                    continue
                groups.append(Group("loopFinisher", "finisher", finish, phase="deploy"))
            node = self._node(loop.cards(), "loop", tuple(groups), tuple(open_items), 1.0)
            node.notes = loop.notes()
            node.gain = loop.gain if loop.gain.any() else None
            nodes.append(node)
        return nodes

    def library_lines(self) -> list[Node]:
        """Alternate wins gated on my library size (Thassa's Oracle: library <= devotion, `factors` goal
        axis "win"), with a card that leaves N cards in it (Doomsday, `factors.library_setter`). The setter
        chooses the N cards: the win card and draws go there, so the line needs the setter, mana for the win
        card and, while N exceeds the win card's floor, one draw in hand to start drawing the pile (the pile
        holds the rest of the draws). Impact 1: a win the turn it resolves."""
        from .factors import card_factors, library_setter, net_draws

        library_key = '{"of": "cards", "owner": "me", "stat": "count", "where": null, "zone": "library"}'
        wins: dict[str, int] = {}
        setters: dict[str, int] = {}
        drawers: dict[str, Cost] = {}
        for name in self.cards:
            definition = self.definitions.get(name)
            if not definition:
                continue
            for factor in card_factors(definition):
                goal = factor.goal or {}
                if goal.get("axis") == "win" and goal.get("stat") == library_key and goal.get("operator") == "<=":
                    wins[name] = max(wins.get(name, 0), int(goal.get("value") or 0))
            left = library_setter(definition)
            if left is not None:
                setters[name] = left
            if net_draws(definition) > 0:
                drawers[name] = self.cost(name)
        nodes = []
        for win, floor in sorted(wins.items()):
            for setter, left in sorted(setters.items()):
                pay = add_costs((self.cost(setter), self.cost(win)))
                groups = [Group("librarySetter", setter, (Alternative(setter, pay),))]
                draws = {c: cost for c, cost in drawers.items() if c not in {setter, win}}
                if left > floor:
                    if not draws:
                        continue
                    groups.append(Group("draw", "draw", tuple(Alternative(c, cost) for c, cost in sorted(draws.items()))))
                node = self._node((win, setter), "altWin", tuple(groups), (), 1.0)
                node.notes = [f"{setter} leaves {left} cards in the library, {win} among them; {win} wins with at"
                              f" most {floor} (its own devotion): draw {max(0, left - floor)} of the pile first."]
                nodes.append(node)
        return nodes

    def enter_options(self, name: str) -> list[dict[str, Any]]:
        """How the threat enters (`cast_profile.entering_options`): counters, tapped, X."""
        return list(self.cards[name]["profile"].get("enters") or []) if name in self.cards else []

    def enter_delay(self, name: str, option: Mapping[str, Any]) -> int:
        """Turns after it enters before it is the clock counted for it: its stun counters. A body that
        grows with events (-1/-1 counters shed as cards reach the graveyard) is online when it lands; the
        lethal clock counts its growth per game (`factors.growers`)."""
        return int(option.get("delay", 0))

    def enter_note(self, name: str, option: Mapping[str, Any]) -> str | None:
        counters = ", ".join(f"{n} {c} counter{'s' if n > 1 else ''}"
                             for c, n in sorted((option.get("counters") or {}).items()) if n)
        x = f" (X={option['x']})" if len(self.enter_options(name)) > 1 else ""
        if not counters and not option.get("tapped"):
            # The X that skips the counters (Slumbering Trudge with X = 3): say which X the line pays.
            return f"{name}{x} enters with no counter." if x else None
        effect = card_effect(self.graph, self.nodes, f"{self.side}:{name}")
        printed = str(self.cards[name].get("power") or "")
        parts = [f"{name}{x} enters with {counters or 'no counter'}" + (", tapped" if option.get("tapped") else "")]
        if printed.isdigit() and option.get("power"):
            parts.append(f"power {max(0, int(printed) + int(option['power']))} instead of {printed}")
        if effect.get("growth"):
            parts.append("it removes a counter when cards go to the graveyard: the lethal clock counts the"
                         " events the deck produces in each game")
        delay = self.enter_delay(name, option)
        if delay:
            parts.append(f"a threat {delay} turn{'s' if delay > 1 else ''} after it enters")
        return "; ".join(parts) + "."

    def cast_node(self, threat: str, kind: str, deploy: Cost, impact: float) -> Node:
        """Cast the threat itself; with entering counters that depend on X, the X whose line scores best
        (a bigger X costs more mana and enters with fewer stun counters)."""
        options = self.enter_options(threat)
        if not options:
            return self._node((threat,), kind, (Group("threat", threat, (Alternative(threat, deploy),)),), (), impact)
        best_power = max(int(o["power"]) for o in options)
        printed = str(self.cards[threat].get("power") or "")
        base = int(printed) if printed.isdigit() else 0
        best: tuple[float, Node, dict[str, Any]] | None = None
        for option in options:
            cost = add_costs([deploy, (int(option["x"]), ())])
            group = Group("threat", threat, (Alternative(threat, cost),), delay=self.enter_delay(threat, option))
            size = max(0, base + int(option["power"]))
            top = max(0, base + best_power)
            weight = impact * (size / top if top else 1.0)
            node = self._node((threat,), kind, (group,), (), weight)
            score = weight * sum(self.curve((group,))) / self.horizon
            if best is None or score > best[0]:
                best = (score, node, option)
        assert best is not None
        note = self.enter_note(threat, best[2])
        if note:
            best[1].notes = [note]
        return best[1]

    def _in_hand(self, goal: tuple[str, ...], phase: str) -> Group:
        return Group("inHand", "threat in hand", tuple(Alternative(t) for t in goal), phase=phase)

    # -- expansion ---------------------------------------------------------------------

    def expand(self, node: Node) -> list[Node]:
        (kind, payload), rest = node.open[0], node.open[1:]
        children = []
        if kind == "bin":
            usable = [b for b in payload if cost_total(cost_key(b["mana"])) < self.horizon]
            search = tuple(Alternative(b["card"], cost_key(b["mana"])) for b in usable if b["kind"] == "search")
            outlet = tuple(Alternative(b["card"], cost_key(b["mana"])) for b in usable if b["kind"] == "outlet")
            if search:
                group = Group("binner", "card that fills the graveyard", search, phase="setup")
                children.append(self._child(node, (*node.groups, group), rest))
            if outlet:
                group = Group("outlet", "discard outlet", outlet, phase="setup")
                children.append(self._child(node, (*node.groups, group, self._in_hand(node.goal, "setup")), rest))
        elif kind == "loopBin":
            piece, binners = payload
            search = tuple(Alternative(b["card"], cost_key(b["mana"])) for b in binners if b["kind"] == "search")
            outlet = tuple(Alternative(b["card"], cost_key(b["mana"])) for b in binners if b["kind"] == "outlet")
            if search:
                group = Group("loopBinner", piece, search, phase="setup")
                children.append(self._child(node, (*node.groups, group), rest))
            if outlet:
                held = Group("inHand", piece, (Alternative(piece),), phase="setup")
                group = Group("loopOutlet", piece, outlet, phase="setup")
                children.append(self._child(node, (*node.groups, group, held), rest))
        elif kind == "condition":
            children.append(self._child(node, node.groups, rest))
            for cards in self.supports(node.goal[0]):
                groups = tuple(
                    Group("supportLand" if self.cards[c]["profile"]["isLand"] else "support", c,
                          (Alternative(c, ZERO if self.cards[c]["profile"]["isLand"] else self.cost(c)),),
                          phase="setup", land=self.cards[c]["profile"]["isLand"])
                    for c in cards
                )
                children.append(self._child(node, (*node.groups, *groups), rest, supports=cards))
        return children

    def supports(self, payoff: str) -> list[tuple[str, ...]]:
        """Card sets of the analysis chains that feed a condition of `payoff`."""
        found: dict[frozenset[str], tuple[str, ...]] = {}
        for chain in self.chains:
            cards = list(chain.get("cards") or [])
            steps = chain.get("steps") or []
            if not cards or cards[-1] != payoff or not steps or steps[-1].get("relation") != "condition":
                continue
            prefix = tuple(c for c in cards[:-1] if c in self.cards)
            if prefix and any(not self.cards[c]["profile"]["isLand"] for c in prefix):
                found.setdefault(frozenset(prefix), prefix)
        return sorted(found.values(), key=lambda p: (len(p), p))[:MAX_SUPPORTS]

    def _node(self, goal: tuple[str, ...], family: str, groups: tuple[Group, ...], open_items: tuple[tuple[str, Any], ...],
              impact: float, *, condition: dict[str, Any] | None = None, supports: tuple[str, ...] = ()) -> Node:
        node = Node(0.0, 0, goal, family, groups, open_items, impact, condition, supports)
        node.priority = -self.bound(node)
        return node

    def _child(self, node: Node, groups: tuple[Group, ...], open_items: tuple[tuple[str, Any], ...],
               supports: tuple[str, ...] = ()) -> Node:
        child = self._node(node.goal, node.family, groups, open_items, node.impact, condition=node.condition,
                           supports=supports or node.supports)
        child.notes = list(node.notes)
        child.damage = node.damage
        child.gain = node.gain
        return child

    # -- odds ----------------------------------------------------------------------------

    def model(self, groups: Sequence[Group]) -> LineModel:
        key = tuple(groups)
        if key not in self._models:
            self._models[key] = LineModel(groups, self.deck, self.horizon)
        return self._models[key]

    def curve(self, groups: Sequence[Group]) -> list[float]:
        key = tuple(groups)
        if key not in self._curves:
            self._curves[key] = exact_curve(self.model(groups), self.horizon, on_the_play=self.on_the_play)
        return self._curves[key]

    def earliest_turn(self, node: Node) -> int:
        """Lower bound on the turn: all the line's mana, with every land the best and all fast mana."""
        need = sum(min(cost_total(a.cost) + cost_total(a.then) for a in g.alternatives) for g in node.groups)
        delay = max((g.delay for g in node.groups), default=0)
        for kind, payload in node.open:
            if kind == "bin":
                need += min((cost_total(cost_key(b["mana"])) for b in payload), default=0)
        turn = 1
        while turn < self.horizon and turn * self.max_land_mana + self.fast_mana < need:
            turn += 1
        return min(self.horizon, turn + delay)

    def piece_curve(self, groups: Sequence[Group]) -> list[float]:
        """Exact odds of holding the pieces, every cost waived: an upper bound of the line's odds."""
        key = ("pieces", *groups)
        if key not in self._curves:
            self._curves[key] = exact_curve(self.model(groups).pieces_only(), self.horizon,
                                            on_the_play=self.on_the_play)
        return self._curves[key]

    def bound_curve(self, node: Node) -> list[float]:
        """Odds of the committed pieces (cheap, admissible); a condition line's supports are left out."""
        if node.condition:
            return self.piece_curve([g for g in node.groups if g.role not in {"support", "supportLand"}])
        return self.piece_curve(node.groups)

    def bound(self, node: Node) -> float:
        curve = self.bound_curve(node)
        first = self.earliest_turn(node)
        bounded = [0.0 if t < first else p for t, p in enumerate(curve, start=1)]
        return node.impact * sum(bounded) / len(bounded)

    def finish(self, node: Node) -> FoundLine:
        model = self.model(node.groups)
        method, notes = "exact", list(node.notes)
        if node.family in {"stopper", "deathTrigger", "fling"}:
            notes.append(f"{node.goal[0]} is lost as it enters: never a threat on its own.")
        if not node.condition:
            curve = self.curve(node.groups)
        else:
            curve = condition_curve(self.graph, self.side, self.deck, node.groups, node.condition, node.goal[0],
                                    horizon=self.horizon, on_the_play=self.on_the_play, samples=self.samples)
            method = "monteCarlo"
            notes.append(f"Condition \"{node.condition['atLeast']} different land names\" simulated by Monte Carlo"
                         f" ({self.samples} samples).")
            for card in node.supports:
                if support_effect(self.graph, self.side, card)["kind"] == "none":
                    notes.append(f"The effect of {card} is not simulated: only its presence counts.")
        found = FoundLine(node.goal, node.family, node.groups, node.impact, curve, method, model,
                          node.condition, node.supports, notes, damage=node.damage, gain=node.gain)
        engine = self.land_engine()
        if engine.active:
            found.exact = curve
            found.curve = self.engine_curve(found, self.horizon)
            found.method = "monteCarlo"
            gain = found.curve[-1] - curve[-1]
            notes.append(f"With the deck's land engines ({', '.join(engine.cards[:4])}"
                         f"{'…' if len(engine.cards) > 4 else ''}): simulated over {self.samples} shuffles"
                         f" (fixed seed), the better of one land a turn and the engine play; one land a turn:"
                         f" {percent(curve[-1])} by turn {self.horizon}"
                         + (f" (+{percent(gain)})." if gain > 0.0005 else "."))
        return found

    # -- the search ---------------------------------------------------------------------------

    def run(self, *, max_lines: int = MAX_LINES, budget: float = 20.0) -> tuple[list[FoundLine], list[FoundLine]]:
        start = time.monotonic()
        try:
            return self._search(start, max_lines, budget)
        finally:
            self.seconds = time.monotonic() - start

    def _search(self, start: float, max_lines: int, budget: float) -> tuple[list[FoundLine], list[FoundLine]]:
        counter = itertools.count()
        heap: list[Node] = []
        lines: dict[tuple[Any, ...], FoundLine] = {}
        pruned: dict[tuple[Any, ...], FoundLine] = {}
        for node in self.starts():
            if node.family in self.skip_families:
                continue
            node.order = next(counter)
            heapq.heappush(heap, node)
        while heap and len(lines) < max_lines and self.expanded < self.max_nodes and time.monotonic() - start < budget:
            node = heapq.heappop(heap)
            self.expanded += 1
            if not node.open:
                found = self.finish(node)
                target = lines if found.curve[-1] >= self.threshold else pruned
                if found.curve[-1] < self.threshold:
                    found.reason = self.reason(found)
                self._merge(target, found)
                continue
            for child in self.expand(node):
                child.order = next(counter)
                if self.bound_curve(child)[-1] < self.threshold:
                    partial = FoundLine(child.goal, child.family, child.groups, child.impact, self.bound_curve(child),
                                        "exact", self.model(child.groups), child.condition, child.supports)
                    partial.reason = self.reason(partial)
                    self._merge(pruned, partial)
                else:
                    heapq.heappush(heap, child)
        ordered = sorted(lines.values(), key=lambda f: -f.score)
        if self.land_engine().active:
            ordered = self._one_per_condition(ordered)
        return ordered, sorted(pruned.values(), key=lambda f: -f.curve[-1])[:MAX_PRUNED]

    @staticmethod
    def _one_per_condition(ordered: Sequence[FoundLine]) -> list[FoundLine]:
        """With land engines, a condition's support chains all reach the engine's own names turn: keep the best
        line per condition, the others named in its notes."""
        best: dict[tuple[Any, ...], FoundLine] = {}
        others: dict[tuple[Any, ...], list[str]] = {}
        out = []
        for line in ordered:
            if not line.condition:
                out.append(line)
                continue
            key = (line.goal, str(line.condition))
            if key in best:
                others[key].append(line_label(line))
                continue
            best[key] = line
            others[key] = []
            out.append(line)
        for key, labels in others.items():
            if labels:
                shown = "; ".join(labels[:3]) + (f" and {len(labels) - 3} more" if len(labels) > 3 else "")
                best[key].notes.append(f"Same goal through other supports, merged (the land engines dominate): {shown}.")
        return out

    def _merge(self, found: dict[tuple[Any, ...], FoundLine], line: FoundLine) -> None:
        key = line.signature()
        if key in found:
            seen = found[key]
            seen.goal = tuple(dict.fromkeys(seen.goal + line.goal))
            seen.impact = max(seen.impact, line.impact)
        else:
            found[key] = line

    def reason(self, line: FoundLine) -> str:
        """Why a line is too unlikely: its pieces, its mana or its condition."""
        horizon = self.horizon
        pieces = exact_curve(line.model.pieces_only(), horizon, on_the_play=self.on_the_play)[-1]
        groups = [g for g in line.groups]
        singles = sum(1 for g in groups if sum(self.deck.copies.get(c, 0) for c in g.cards()) == 1)
        if pieces < self.threshold:
            detail = f", {singles} of them single copies" if singles else ""
            return f"{len(groups)} piece(s){detail}: {percent(pieces)} by turn {horizon}"
        if line.condition and line.method == "monteCarlo":
            return (f"condition \"{line.condition['atLeast']} different land names\": "
                    f"{percent(line.curve[-1])} by turn {horizon}")
        mana = cost_text(add_costs([g.alternatives[0].cost for g in groups] + [g.alternatives[0].then for g in groups]))
        return (f"mana: {mana} — {percent(line.curve[-1])} by turn {horizon}"
                f" (pieces assembled {percent(pieces)})")


# -- report -------------------------------------------------------------------------------------


def _group_dict(group: Group, deck: DeckView) -> dict[str, Any]:
    alternatives = [{"card": a.card, "copies": deck.copies.get(a.card, 0), "cost": cost_text(a.cost)}
                    for a in group.alternatives]
    return {"role": group.role, "label": " / ".join(group.cards()), "phase": group.phase, "land": group.land,
            "copies": sum(a["copies"] for a in alternatives), "alternatives": alternatives}


def _steps(line: FoundLine) -> list[dict[str, Any]]:
    """Ordered steps. `committed` (cards and mana spent so far) is the hook for later phases: the
    weight of an opponent's answer at a step is P(they have it) x what is committed before it.
    `reveals` (what the step tells the opponent) is left empty until that phase is built."""
    goal = " / ".join(line.goal)
    steps = []
    cards = mana = 0
    for group in sorted(line.groups, key=lambda g: g.phase != "setup"):
        alts = " / ".join(group.cards())
        if group.role != "inHand":
            cards += 1
            mana += min(cost_total(a.cost) + cost_total(a.then) for a in group.alternatives)
        steps.append({"phase": group.phase, "text": ROLE_TEXT.get(group.role, "{alts}").format(alts=alts, goal=goal, label=group.label),
                      "committed": {"cards": cards, "mana": mana}, "reveals": []})
    if line.condition:
        steps.append({"phase": "deploy", "text": f"Reach {line.condition['atLeast']} different land names"
                                                 f" with {goal} in play, then have a land enter",
                      "committed": {"cards": cards, "mana": mana}, "reveals": []})
    return steps


def line_label(line: FoundLine) -> str:
    if line.family == "lock":
        return " + ".join(" / ".join(g.cards()) for g in line.groups) + " (lock)"
    if line.family == "loop":
        return " + ".join(line.goal) + " (loop)"
    if line.family == "altWin":
        return " → ".join((*line.goal[1:], *(c for g in line.groups if g.role == "draw" for c in g.cards()[:1]),
                           line.goal[0])) + " (wins the game)"
    parts = [" / ".join(g.cards()) for g in sorted(line.groups, key=lambda g: g.phase != "setup")
             if g.role not in {"threat", "land", "inHand"}]
    goal = " / ".join(line.goal)
    return (" → ".join(parts) + f" → {goal}") if parts else goal


def line_dict(line: FoundLine, deck: DeckView, index: int, lethal: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """`curve` is P(the line is online by T): its threat installed, not the opponent dead; `lethal` (when
    given) is what the threat does to their life (`lethal.line_lethal`)."""
    setup = add_costs(a.cost for g in line.groups if g.phase == "setup" for a in g.alternatives[:1])
    deploy = add_costs([a.cost for g in line.groups if g.phase == "deploy" for a in g.alternatives[:1]]
                       + [a.then for g in line.groups for a in g.alternatives[:1]])
    mana = f"Deploy: {cost_text(deploy)}"
    if cost_total(setup):
        mana = f"Setup: {cost_text(setup)} · " + mana
    first = next((t for t, p in enumerate(line.curve, start=1) if p > 0), None)
    return {
        "id": f"line-{index}",
        "label": line_label(line),
        "goal": list(line.goal),
        "family": line.family,
        "impact": round(line.impact, 3),
        "steps": _steps(line),
        "pieces": [_group_dict(g, deck) for g in line.groups],
        "mana": {"setup": cost_text(setup), "deploy": cost_text(deploy), "text": mana},
        "curve": [round(p, 4) for p in line.curve],
        "earliestTurn": first,
        "score": round(line.score, 4),
        "method": line.method,
        **({"exactCurve": [round(p, 4) for p in line.exact]} if line.exact is not None else {}),
        "notes": line.notes,
        **({"lethal": dict(lethal)} if lethal is not None else {}),
        **({"reason": line.reason} if line.reason else {}),
    }


def _token_name(graph: Mapping[str, Any], side: str, card: str) -> str:
    for edge in graph["edges"]:
        if edge["side"] == side and edge.get("tokenName") and (edge.get("provenance") or {}).get("card") == card:
            return str(edge["tokenName"])
    return f"The threat of {card}"


def explosive(search: LineSearch) -> dict[str, Any] | None:
    """The lucky starts of a land deck, whatever the pruning: lands in play, land names, the copy combo
    and the land-names payoff by turn (the land play-out of `land_play`, a labelled Monte Carlo over the
    same shuffles as the lines)."""
    engine = search.land_engine()
    play = engine.play_out
    used = play.used_cards()
    if not any(k in used for k in ("drops", "bloom", "dump", "reveal", "take", "gate", "namesPayoff")):
        return None
    traces = [engine.trace(order) for order in engine.orders(search.samples)]
    result = play.run(search.horizon, search.on_the_play, traces=traces)
    lands, horizon = result["lands"], search.horizon
    metrics = []
    if horizon >= 2:
        metrics.append({"id": "lands4T2", "label": "At least 4 lands in play on turn 2 (extra drops, lands put from hand)",
                        "p": round(at_least(lands[1], 4), 4), "kind": "advantage"})
    if horizon >= 3:
        metrics.append({"id": "lands6T3", "label": "At least 6 lands in play on turn 3 (mana advantage)",
                        "p": round(at_least(lands[2], 6), 4), "kind": "advantage"})
    if result["field"] and horizon >= 4:
        name = sorted(play.fields)[0]
        metrics.append({"id": "namesPayoffT4", "label": f"{name} active on turn 4 ({play.fields[name]} names):"
                        " a clock installed, one token a land", "p": result["field"][3], "kind": "clock"})
    if result["maritLage"]:
        token = _token_name(search.graph, search.side, sorted(play.gates)[0])
        for turn in (2, 3):
            if horizon >= turn:
                # The token is made on turn T (or at their end step): it attacks, and kills, on turn T + 1.
                metrics.append({"id": f"copyComboT{turn}",
                                "label": f"{token} on turn {turn}: lethal attack on turn {turn + 1}",
                                "p": result["maritLage"][turn - 1], "kind": "kill", "lethalTurn": turn + 1})
    if result.get("rebuys"):
        metrics.append({"id": "rebuy", "label": f"{', '.join(used['rebuy'])} puts a dig back on top by turn"
                        f" {horizon} (drawn again next turn)", "p": result["rebuys"], "kind": "advantage"})
    return {
        "method": "monteCarlo", "samples": result["samples"], "metrics": metrics,
        "lands": [rounded(law) for law in lands], "names": [rounded(law) for law in result["names"]],
        "comboCurve": result["maritLage"], "namesPayoffCurve": result["field"], "cards": used,
        "note": "Played with no opponent and no mulligan, a fixed greedy policy; each dig has its exact law"
                " below, their sequence is sampled. The lines above use the same shuffles.",
    }


def dig_laws(search: LineSearch) -> list[dict[str, Any]]:
    """Exact laws of the lands each draw or dig card puts in hand, from the decklist (minus that card)."""
    from .quantities import LAND_FILTER

    hand = f"res:{search.side}:hand"
    library_of = {name: dict(card) for name, card in search.deck.cards.items()}
    out: dict[str, dict[str, Any]] = {}
    for edge in search.graph["edges"]:
        card = str((edge.get("provenance") or {}).get("card") or "")
        quantity = edge.get("quantity") or {}
        if edge["side"] != search.side or edge["type"] != "produces" or edge["to"] != hand or card in out                 or card not in search.deck.copies or search.cards[card]["profile"]["isLand"]:
            continue
        kind = quantity.get("kind")
        if kind not in {"revealUntil", "revealTake"} and not (kind == "integer" and "filter" not in edge):
            continue
        if kind == "revealUntil" and "track" in quantity:
            continue
        library = [library_of[n] for n, k in search.deck.copies.items() for _ in range(k - (1 if n == card else 0))]
        law = quantity_distribution(quantity, library, LAND_FILTER)
        if law is None:
            continue
        out[card] = {"card": card, "kind": kind, "law": rounded(law), "mean": round(mean(law), 2),
                     "atLeast": {str(k): round(at_least(law, k), 4) for k in range(1, 7) if at_least(law, k) >= 0.0005},
                     "method": "exact"}
    return sorted(out.values(), key=lambda d: -d["mean"])


def run_lines(graph: Mapping[str, Any], side: str = "me", *, chains: Sequence[Mapping[str, Any]] | None = None,
              horizon: int = HORIZON, threshold: float = THRESHOLD, on_the_play: bool = True,
              samples: int = 2000, definitions: Sequence[Mapping[str, Any]] | None = None,
              win: WinTargets | None = None, skip_families: Iterable[str] = ()
              ) -> tuple[LineSearch, list[FoundLine], list[FoundLine]]:
    """`definitions`: the side's compiled cards (with `rules`): tokens and keywords for the lethal layer
    (infect, toxic); `win`: the opponent's thresholds (default: a duel of decks the size of mine);
    `skip_families`: line families not searched (a caller that only wants assembled lines skips
    "hardCast", one creature cast from hand)."""
    search = LineSearch(graph, side, chains=chains, horizon=horizon, threshold=threshold,
                        on_the_play=on_the_play, samples=samples, definitions=definitions, win=win)
    search.skip_families = frozenset(skip_families)
    if not search.cards:
        return search, [], []
    lines, pruned = search.run()
    return search, lines, pruned


def analyze_lines(graph: Mapping[str, Any] | None = None, side: str = "me", *,
                  chains: Sequence[Mapping[str, Any]] | None = None, horizon: int = HORIZON,
                  threshold: float = THRESHOLD, on_the_play: bool = True, samples: int = 2000,
                  found: tuple[LineSearch, list[FoundLine], list[FoundLine]] | None = None) -> dict[str, Any]:
    """The surviving lines of one side, the pruned ones with why, and the keep/mulligan profiles.

    `found`: a `run_lines` result to report instead of searching `graph` again.
    """
    from .hands import hand_profiles

    started = time.monotonic()
    if found is None:
        if graph is None:
            raise ValueError("analyze_lines needs a graph or a run_lines result")
        found = run_lines(graph, side, chains=chains, horizon=horizon, threshold=threshold,
                          on_the_play=on_the_play, samples=samples)
    search, lines, pruned = found
    from .lethal import LETHAL_HORIZON, line_lethal, threat_of

    lethal = [line_lethal(search, line, threat_of(search, line, i)) for i, line in enumerate(lines)]
    return {
        "side": search.side,
        "params": {"horizon": search.horizon, "threshold": search.threshold, "onThePlay": search.on_the_play,
                   "lethalHorizon": LETHAL_HORIZON},
        "lines": [line_dict(line, search.deck, i, lethal[i - 1]) for i, line in enumerate(lines, start=1)],
        "pruned": [line_dict(line, search.deck, i) for i, line in enumerate(pruned, start=1)],
        "expanded": search.expanded,
        "searchSeconds": round(search.seconds, 3),
        "profiles": hand_profiles(search, lines),
        "explosive": explosive(search),
        "digs": dig_laws(search),
        "seconds": round(time.monotonic() - started + search.seconds, 3),
        "approximations": APPROXIMATIONS,
    }


def evaluate_hand(hand: Sequence[str], graph: Mapping[str, Any] | None = None, side: str = "me", *,
                  chains: Sequence[Mapping[str, Any]] | None = None, horizon: int = HORIZON,
                  threshold: float = THRESHOLD, on_the_play: bool = True, samples: int = 2000,
                  found: tuple[LineSearch, list[FoundLine]] | None = None) -> dict[str, Any]:
    """P(the opponent is dead by turn T | this opening hand), per line alone (exact) and for the deck's
    cumulative clock (Monte Carlo), with a keep verdict.

    Raises ValueError when the hand is not seven cards of the deck.
    """
    from .hands import HAND, HandEvaluator, verdict

    if len(hand) != HAND:
        raise ValueError(f"An opening hand has {HAND} cards ({len(hand)} received).")
    if found is None:
        if graph is None:
            raise ValueError("evaluate_hand needs a graph or a run_lines result")
        search, lines, _ = run_lines(graph, side, chains=chains, horizon=horizon, threshold=threshold,
                                     on_the_play=on_the_play, samples=samples)
    else:
        search, lines = found
    unknown = sorted({c for c in hand if c not in search.deck.copies})
    if unknown:
        raise ValueError("Cards not in the deck: " + ", ".join(unknown))
    if not lines:
        from .lethal import LETHAL_HORIZON

        return {"hand": list(hand), "curve": [0.0] * LETHAL_HORIZON, "method": "exact", "lines": [], "best": None,
                "verdict": "mulligan", "baseline": None, "text": "No viable line in this deck."}
    evaluator = HandEvaluator(search, lines[:8])
    result = evaluator.evaluate(hand)
    baseline = evaluator.baseline()
    per_line = [{"id": f"line-{i}", "label": line_label(line), "curve": curve}
                for i, (line, curve) in enumerate(zip(evaluator.lines, result["lines"], strict=True), start=1)]
    per_line.sort(key=lambda item: -sum(item["curve"]))
    decision = verdict(result["curve"], baseline)
    p, base = result["curve"][-1], baseline["mulligan6"][-1]
    return {
        **result,
        "lines": per_line,
        "best": per_line[0] if per_line and per_line[0]["curve"][-1] > 0 else None,
        "verdict": decision,
        "baseline": baseline,
        "horizon": evaluator.horizon,
        "text": f"{percent(p)} to have killed by turn {evaluator.horizon}, against {percent(base)} after a"
                f" mulligan to 6: {decision}.",
    }


APPROXIMATIONS = [
    "Explosive starts (lands in play, land names, copy combo, names condition): labelled Monte Carlo,"
    " a fixed greedy policy, no mulligan; an exact chain was tried and dropped (state explosion).",
    "With land engines (extra land drops, lands put from hand, digs for lands, a rebuy on top of the"
    " library) every line is simulated over the same shuffles: the better of one land a turn and the"
    " engine play, the engine's own spells paid on earlier turns; the one-land-a-turn curve stays as"
    " `exactCurve`. Without engines, piece lines do not count the extra cards seen through draw or dig"
    " spells; each of those spells has its own exact law (\"digs\" section).",
    "Odds are exact (multivariate hypergeometric) for pieces and mana; "
    "a land-names condition (Field of the Dead) is simulated by Monte Carlo.",
    "A land entering tapped costs its mana only if every chosen land enters tapped.",
    "Fast mana (Lotus Petal, rituals) is split at best between the setup turn and the deploy turn.",
    "Delve: the graveyard is estimated at one object per elapsed turn.",
    "A creature entering with stun counters is a threat only after removing them"
    " (one per turn); with an X that sets those counters, the line keeps the best-scoring X.",
    "A creature entering with -1/-1 counters that removes them when cards go to the graveyard"
    " (Moonshadow) is counted with two counters removed, one per turn (only one if the deck does not"
    " put its own permanents into the graveyard).",
    "No opponent interaction and no mulligan in the line curves; the mulligan to 6 only appears in the"
    " hand comparison baseline.",
    "A line's curve is the turn its threat is online (a clock installed), not a win; the lethal layer"
    " (lethal.py) turns it into the turn the opponent is dead: exact for one line alone (its curve shifted by"
    " the hits it needs), Monte Carlo for the deck's cumulative clock (one new threat a turn).",
    "Loops (loops.py): a free repeatable loop with a gain is a kill the turn its pieces are in place; the"
    " search covers untap, token-copy, return-from-graveyard, sacrifice, damage and mana effects of my own"
    " objects only; a creature that must tap is a setup piece, but the odds still let setup and deploy share"
    " one turn; a graveyard piece needs a search-to-graveyard card or a discard outlet (no self-mill).",
]
