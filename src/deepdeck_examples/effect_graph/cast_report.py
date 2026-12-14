"""Cast-layer metrics: per route, per card and per deck, plus route-cutting.

- Per route: P(ready by turn T), the turn it is ready 80% of the time, the
  mean turn, its mana and its tempo (effect per mana).
- Per card: the intended route (the most reliable cheap one), the hard cast
  as a fallback, the zone values that follow from the routes, redundancy.
- Per deck: a curve and tempo summary and the earliest win turn, a simple
  clock built from the threats' intended routes.
- Per interaction: which routes it cuts and how far it delays the threats.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from .cast_profile import matches
from .castability import SAMPLES, TURNS, Simulator, mean_turn, reliable_turn

OPPONENT_LIFE = 20
CLOCK_HORIZON = 20
NO_CLOCK = 12
"""Same horizon as equity.NO_CLOCK: a card online at turn 12 or later is worth 0."""
HORIZON = TURNS + 1
REALISTIC = 0.25


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, Mapping) and value.get("kind") == "integer":
        return float(value.get("value", 0))
    if isinstance(value, str) and value.isdigit():
        return float(value)
    return None


def _turn(value: int | None) -> int:
    return HORIZON if value is None else value


def _label(turn: int | None) -> str:
    return f"turn {turn}" if turn is not None else f"after turn {TURNS}"


def card_effect(graph: Mapping[str, Any], nodes: Mapping[str, Mapping[str, Any]], key: str) -> dict[str, float]:
    """What `side:name` does to the clock and the cards: power, damage, cards drawn, answers."""
    side, name = key.split(":", 1)
    power = damage = cards = answers = poison = mill = 0.0
    for edge in graph["edges"]:
        if edge["provenance"].get("card") != name or edge["side"] != side:
            continue
        target = nodes.get(edge["to"], {})
        resource = target.get("resource")
        theirs = target.get("side") not in {None, side}
        if edge["type"] == "produces" and resource == "counters" and theirs and edge.get("counter") == "poison":
            poison += edge.get("expected") or 0.0
        elif edge["type"] == "moves" and theirs and resource == "graveyard" \
                and nodes.get(edge["from"], {}).get("resource") == "library":
            mill += edge.get("expected") or 0.0
        elif edge["type"] == "produces" and resource == "creatures":
            value = _number(edge.get("power")) or 0.0
            power += value * (_number(edge.get("expected")) or 1.0 if edge.get("token") else 1.0)
        elif edge["type"] == "produces" and resource == "hand":
            cards += edge.get("expected") or 0.0 if "filter" not in edge else 0.0
        elif edge["type"] == "targets" and resource == "life" and target.get("side") != side:
            damage += edge.get("expected") or 0.0
        elif edge["type"] == "targets":
            answers = 1.0
    growth = card_growth(graph, nodes, key)
    power += growth
    rider = card_rider(nodes, key)
    lost = 0.0
    if rider is not None:
        # It is sacrificed or exiled as it enters (or each upkeep): no clock by itself. The power is
        # kept for the lines that stop the trigger or turn the death into damage.
        lost, power = power, 0.0
    return {"power": power, "damage": damage, "cards": cards, "answers": answers,
            "total": power + damage + cards + answers, "riderPower": lost, "growth": growth,
            "poison": poison, "mill": mill}


GROWTH_EVENTS = 2
"""Cards put into the graveyard while a shrunken creature waits, with the deck's own ways to bin them."""


def _fills_graveyard(graph: Mapping[str, Any], side: str) -> bool:
    """The side puts its own cards into its graveyard with its cards (sacrifice, discard, mill, fetch)."""
    graveyard = f"res:{side}:graveyard"
    for edge in graph["edges"]:
        if edge["side"] != side:
            continue
        if edge["type"] == "moves" and edge["to"] == graveyard and str(edge.get("via", "")).startswith("ability:"):
            return True
        if edge["type"] == "consumes" and edge["from"] in {f"res:{side}:creatures", f"res:{side}:permanents"}:
            return True
    return False


def card_growth(graph: Mapping[str, Any], nodes: Mapping[str, Mapping[str, Any]], key: str) -> float:
    """Power a creature that enters with -1/-1 counters gets back by removing them when cards reach a
    graveyard: a static estimate for ranking lines and the simple cast-layer clock only, `GROWTH_EVENTS`
    such cards when the deck bins its own cards, one otherwise. The lethal clock does not use it: it
    counts the events the deck's feeders produce in each game (`factors.growers`)."""
    side, name = key.split(":", 1)
    entered = 0
    for edge in graph["edges"]:
        if edge["side"] == side and (edge.get("provenance") or {}).get("card") == name and edge.get("enters"):
            entered = int((edge["enters"].get("counters") or {}).get("-1/-1", 0))
    if not entered:
        return 0.0
    readers = {e["to"] for e in graph["edges"]
               if e["type"] == "reads" and e["side"] == side and e["from"] == f"res:{side}:graveyard"}
    removes = any(
        e["type"] == "consumes" and e["side"] == side and e["to"] in readers and e.get("selfTarget")
        and e.get("counter") == "-1/-1" and (nodes.get(e["to"]) or {}).get("card") == name
        for e in graph["edges"]
    )
    if not removes:
        return 0.0
    return float(min(entered, GROWTH_EVENTS if _fills_graveyard(graph, side) else 1))


def enter_delay(card: Mapping[str, Any], growth: float = 0.0) -> int:
    """Turns before the card is a clock once castable: its stun counters and each extra X mana counted as
    a turn of mana (the best X of `cast_profile.entering_options`). Shedding counters (`growth`) is no
    delay: the body is a clock when it lands and grows as the events come (`factors`)."""
    options = (card.get("profile") or {}).get("enters") or []
    return min((int(o["x"]) + int(o["delay"]) for o in options), default=0)


def card_rider(nodes: Mapping[str, Mapping[str, Any]], key: str) -> dict[str, Any] | None:
    """The card's self-loss drawback (`walker.rider`), if any."""
    side, name = key.split(":", 1)
    for node in nodes.values():
        if node.get("type") == "ability" and node.get("side") == side and node.get("card") == name \
                and node.get("rider"):
            return dict(node["rider"])
    return None


def card_condition(graph: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    """A distinct-land-names threshold on the card's clock ability (Field of the Dead)."""
    side, name = key.split(":", 1)
    for node in graph["nodes"]:
        if node["type"] == "condition" and node["side"] == side and node.get("card") == name:
            expr = node.get("expression") or {}
            left, right = expr.get("left") or {}, expr.get("right") or {}
            if left.get("kind") == "countDistinctPermanentNames" and right.get("kind") == "integer":
                return {"kind": "distinctLandNames", "atLeast": int(right["value"])}
            if left.get("kind") == "countCounters" and (left.get("object") or {}).get("kind") == "self" \
                    and expr.get("operator") == "==" and right.get("value") == 0:
                # Online once its own counters are gone (Dark Depths): a copy that does not enter has none.
                return {"kind": "counterGate", "counter": left.get("counter")}
    return None


class CastLayer:
    def __init__(self, graph: Mapping[str, Any], *, samples: int = SAMPLES) -> None:
        self.graph = graph
        self.samples = samples
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.cards = {f"{c['side']}:{c['name']}": c for c in graph["cards"]}
        self.routes: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for node in graph["nodes"]:
            if node["type"] == "route":
                self.routes[f"{node['side']}:{node['card']}"].append(node)
        self.sims: dict[str, Simulator] = {}
        for side in ("me", "opponent"):
            cards = [c for c in graph["cards"] if c["side"] == side]
            if cards:
                self.sims[side] = Simulator(cards, samples=samples, land_accelerators=self.accelerators(side))
        self.metrics: dict[str, dict[str, Any]] = {}

    # -- graph reading ------------------------------------------------------------

    def accelerators(self, side: str) -> list[dict[str, Any]]:
        """Abilities that move lands from hand to play beyond the land drop (Manabond)."""
        found = {}
        for edge in self.graph["edges"]:
            if edge["type"] == "moves" and edge["side"] == side and edge["from"] == f"res:{side}:hand" \
                    and edge["to"] == f"res:{side}:lands" and str(edge.get("via", "")).startswith("ability:"):
                card = str(self.nodes[edge["via"]].get("card"))
                found[card] = {"card": card, "mana": self.cards[f"{side}:{card}"]["profile"]["cost"]}
        return list(found.values())

    def effect(self, key: str) -> dict[str, float]:
        return card_effect(self.graph, self.nodes, key)

    def condition(self, key: str) -> dict[str, Any] | None:
        return card_condition(self.graph, key)

    # -- metrics --------------------------------------------------------------------

    def route_metrics(self, route: Mapping[str, Any], sim: Simulator, *, tax: int = 0) -> dict[str, Any]:
        """turn80: castable 80% of the time given the pieces; natural curves for the rest."""
        given = sim.curve(route, start="given", tax=tax)
        binner = min((b["mana"]["total"] for b in route.get("binners") or []), default=0)
        setup = (route.get("setup") or {}).get("mana", {}).get("total", 0)
        mana = route["deploy"]["total"] + setup + binner
        if tax:
            return {"turn80": reliable_turn(given), "mana": mana}
        natural = sim.curve(route, start="library")
        pieces = sim.pieces_curve(route)
        return {
            "castableCurve": given, "turn80": reliable_turn(given), "readyCurve": natural,
            "meanTurn": mean_turn(natural), "piecesCurve": pieces, "mana": mana,
        }

    def card(self, key: str) -> dict[str, Any]:
        if key in self.metrics:
            return self.metrics[key]
        side = key.split(":", 1)[0]
        sim = self.sims[side]
        effect = self.effect(key)
        routes = []
        for route in self.routes.get(key, []):
            m = self.route_metrics(route, sim)
            free = m["mana"] == 0 and route["routeKind"] not in {"landDrop"}
            spent = 1 + (1 if route.get("pitch") else 0) + (1 if route.get("returnLand") else 0)
            tempo = effect["total"] / (spent if free else max(1, m["mana"]))
            routes.append({**route, **m, "tempo": round(tempo, 2), "free": free})
        routes.sort(key=lambda r: (_turn(r["turn80"]), r["meanTurn"], r["mana"]))
        # Realistic: its other pieces show up by turn 4 at least a third of the time.
        realistic = [r for r in routes if r["piecesCurve"][min(3, len(r["piecesCurve"]) - 1)] >= REALISTIC]
        intended = realistic[0] if realistic else (routes[0] if routes else None)
        hard = next((r for r in routes if r["routeKind"] == "hardCast"), None)
        condition = self.condition(key)
        online = None
        if intended is not None and condition is not None and condition["kind"] == "counterGate":
            # Never online by itself (ten ice counters); the copy line of the line analysis is the route.
            online = [0.0] * len(intended["castableCurve"])
        elif intended is not None and condition is not None:
            # Given its pieces: with a land accelerator (Manabond) in hand when the deck has one.
            accelerators = self.accelerators(side)
            given = Simulator([c for c in self.graph["cards"] if c["side"] == side], samples=self.samples,
                              land_accelerators=accelerators, assume_accelerators=True) if accelerators else sim
            online = given.threshold_curve(condition, intended["castableCurve"])
        result = {
            "card": key.split(":", 1)[1], "side": side, "routes": routes,
            "intended": intended["id"] if intended else None,
            "fallback": hard["id"] if hard and intended and hard["id"] != intended["id"] else None,
            "turn80": intended["turn80"] if intended else None,
            "meanTurn": intended["meanTurn"] if intended else None,
            "effect": effect, "condition": condition,
            "onlineCurve": online, "onlineTurn80": reliable_turn(online) if online else None,
        }
        if intended:
            cheap = {r.get("enabler") or r["routeKind"] for r in routes
                     if _turn(r["turn80"]) <= _turn(intended["turn80"]) + 1 and r["routeKind"] != "hardCast"}
            result["redundancy"] = max(1, len(cheap)) if intended["routeKind"] != "hardCast" else 1
        self.metrics[key] = result
        return result

    def best_turn(self, key: str, *, without: set[str] | None = None, sim: Simulator | None = None,
                  tax: int = 0) -> tuple[int | None, float, str]:
        """(reliable turn, mean castable turn, label) of the best route not cut by `without`."""
        best: tuple[int | None, float, str] = (None, float(HORIZON), "aucune route")
        info = self.card(key)
        for route in info["routes"]:
            if without and set(route.get("tags") or []) & without:
                continue
            curve = route["castableCurve"]
            if sim is not None or tax:
                curve = (sim or self.sims[info["side"]]).curve(route, start="given", tax=tax)
            turn, mean = reliable_turn(curve), mean_turn(curve)
            if (_turn(turn), mean) < (_turn(best[0]), best[1]):
                best = (turn, mean, route["label"])
        if info["condition"] and best[0] is not None and info["onlineTurn80"] is not None:
            best = (max(best[0], info["onlineTurn80"]), best[1], best[2])
        return best

    def zone_values(self, key: str) -> dict[str, Any]:
        info = self.card(key)
        sim = self.sims[info["side"]]
        values = {}
        for zone in ("hand", "graveyard", "library"):
            # The card starts in `zone`; its other pieces are drawn naturally.
            turn = min((mean_turn(sim.curve(r, start=zone)) for r in info["routes"]), default=float(HORIZON))
            values[zone] = {"meanTurn": turn, "value": round(max(0.0, (NO_CLOCK - turn) / NO_CLOCK), 3)}
        return values

    # -- deck -----------------------------------------------------------------------

    def clock(self, side: str) -> dict[str, Any]:
        """Deploy one threat a turn at its intended turn; creatures hit from the next turn."""
        threats = []
        for key, card in self.cards.items():
            if card["side"] != side:
                continue
            info = self.card(key)
            turn = info["onlineTurn80"] if info["condition"] else info["turn80"]
            effect = info["effect"]
            if turn is None or (effect["power"] <= 0 and effect["damage"] <= 0):
                continue
            intended: dict[str, Any] = next((r for r in info["routes"] if r["id"] == info["intended"]), {})
            turn += enter_delay(card, effect.get("growth", 0.0))
            threats.append({"card": card["name"], "turn": turn, "power": effect["power"],
                            "damage": effect["damage"], "haste": bool(intended.get("haste"))})
        threats.sort(key=lambda t: (t["turn"], -(t["power"] + t["damage"])))
        life, deployed, plan, last = float(OPPONENT_LIFE), [], [], 0
        queue = list(threats)
        for turn in range(1, CLOCK_HORIZON + 1):
            ready = [t for t in queue if t["turn"] <= turn and turn > last]
            if ready:
                pick = max(ready, key=lambda t: t["power"] * 3 + t["damage"])
                queue.remove(pick)
                last = turn
                plan.append({"card": pick["card"], "turn": turn})
                life -= pick["damage"]
                if pick["power"]:
                    deployed.append((pick, turn))
            life -= sum(t["power"] for t, d in deployed if d < turn or (d == turn and t["haste"]))
            if life <= 0:
                return {"earliestWinTurn": turn, "plan": plan, "threats": threats}
        return {"earliestWinTurn": None, "plan": plan, "threats": threats}

    def key_threats(self, deck: Mapping[str, Any], count: int = 3) -> list[str]:
        """The clock's biggest hitters among the deployed threats."""
        size = {t["card"]: t["power"] * 3 + t["damage"] for t in deck["threats"]}
        side = deck["side"]
        cards = sorted((p["card"] for p in deck["plan"]), key=lambda c: -size.get(c, 0))
        return [f"{side}:{c}" for c in cards[:count]]

    def summary(self, side: str) -> dict[str, Any]:
        spells = [self.card(k) for k, c in self.cards.items() if c["side"] == side and not c["profile"]["isLand"]]
        copies = {c["name"]: c["copies"] for c in self.cards.values() if c["side"] == side}
        curve: dict[str, int] = defaultdict(int)
        mana = tempo = weight = 0.0
        free = 0
        for info in spells:
            n = copies[info["card"]]
            route = next((r for r in info["routes"] if r["id"] == info["intended"]), None)
            if route is None:
                continue
            curve[str(route["turn80"]) if route["turn80"] else f">{TURNS}"] += n
            mana += route["mana"] * n
            tempo += route["tempo"] * n
            weight += n
            free += n if any(r["free"] for r in info["routes"]) else 0
        return {
            "side": side,
            "curve": dict(sorted(curve.items(), key=lambda kv: _turn(int(kv[0])) if kv[0].isdigit() else HORIZON)),
            "meanMana": round(mana / weight, 2) if weight else 0.0,
            "meanTempo": round(tempo / weight, 2) if weight else 0.0,
            "freeSpells": free,
            **self.clock(side),
        }

    # -- interactions -----------------------------------------------------------------

    def hates_graveyard(self, card: str, resource: str) -> bool:
        """Exiles from that graveyard (Surgical Extraction), not taking a card back to play."""
        for edge in self.graph["edges"]:
            if edge["provenance"].get("card") != card:
                continue
            if edge["type"] == "targets" and edge["to"] == resource:
                return True
            if edge["type"] == "moves" and edge["from"] == resource and str(edge["to"]).endswith(":exile"):
                return True
        return False

    def cut(self, interaction: Mapping[str, Any], key_threats: Sequence[str]) -> dict[str, Any] | None:
        actor = self.cards.get(f"{interaction['side']}:{interaction['card']}", {})
        profile = actor.get("profile", {})
        victim, resource = interaction["resource"].split(":")[1:3]
        if victim == interaction["side"]:
            return None
        mode: str | None = None
        without: set[str] = set()
        sim: Simulator | None = None
        tax = 0
        if resource == "graveyard" and self.hates_graveyard(str(interaction["card"]), interaction["resource"]):
            mode, without = "graveyard", {"zone:graveyard"}
        elif resource == "stack" and profile.get("counterTax"):
            mode, tax = "tax", int(profile["counterTax"])
        elif resource == "stack" and profile.get("counters") == "spells":
            mode = "counter"
        elif resource == "lands" or (resource == "stack" and profile.get("counters") == "abilities"):
            mode = "landDenial"
            target = next((e.get("filter") for e in self.graph["edges"]
                           if e["provenance"].get("card") == interaction["card"] and e["to"] == interaction["resource"]), None)
            if resource == "stack":
                def deny(card: Mapping[str, Any]) -> bool:
                    return bool(card["profile"]["isLand"] and card["profile"]["mana"].get("fetch"))
            else:
                def deny(card: Mapping[str, Any]) -> bool:
                    return bool(card["profile"]["isLand"] and matches(card, target))
            cards = [c for c in self.graph["cards"] if c["side"] == victim]
            sim = Simulator(cards, samples=self.samples, deny_land=deny, land_accelerators=self.accelerators(victim))
        if mode is None:
            return None
        effects = []
        for key in key_threats:
            info = self.card(key)
            old, old_mean, _ = self.best_turn(key)
            cut = set(without)
            if mode == "counter":
                intended = next((r for r in info["routes"] if r["id"] == info["intended"]), None)
                cut = {
                    t for t in (intended or {}).get("tags", [])
                    if t.startswith("spell:") and matches(self.cards.get(f"{victim}:{t[6:]}", {}), profile.get("counterFilter"))
                }
            new, new_mean, new_label = self.best_turn(key, without=cut, sim=sim, tax=tax)
            delay = _turn(new) - _turn(old)
            # The weight: how many turns later the threat is castable on average.
            effects.append({"card": info["card"], "from": old, "to": new, "delay": delay, "route": new_label,
                            "meanDelay": round(max(0.0, new_mean - old_mean), 2),
                            "redundancy": info.get("redundancy", 1)})
        effects.sort(key=lambda e: (-e["meanDelay"], -e["delay"]))
        top = effects[0] if effects else None
        if top is None:
            return None
        text = (f"{interaction['card']} cuts the route of {top['card']} : {_label(top['from'])} → {_label(top['to'])}"
                f" ({top['route']}, +{top['meanDelay']} turn on average)") if top["meanDelay"] > 0 else f"{interaction['card']} does not delay the key threats"
        return {"mode": mode, "weight": top["meanDelay"], "effects": effects, "text": text}

    def report(self, analysis: Mapping[str, Any]) -> dict[str, Any]:
        decks = {side: self.summary(side) for side in self.sims}
        key_threats = {side: self.key_threats(deck) for side, deck in decks.items()}
        threats = {}
        for side, keys in key_threats.items():
            for key in keys:
                info = self.card(key)
                threats[key] = {"card": info["card"], "side": side, "turn80": info["turn80"],
                                "redundancy": info.get("redundancy", 1), "zones": self.zone_values(key)}
        cuts = []
        for interaction in analysis.get("allInteractions", []):
            victim = interaction["resource"].split(":")[1]
            result = self.cut(interaction, key_threats.get(victim, []))
            if result is not None:
                cuts.append({"interaction": interaction["text"], "card": interaction["card"], "side": interaction["side"], **result})
        cuts.sort(key=lambda c: (-c["weight"], c["text"]))
        return {
            "cards": [self.card(k) for k in self.cards],
            "decks": decks,
            "keyThreats": threats,
            "routeCuts": cuts,
        }
