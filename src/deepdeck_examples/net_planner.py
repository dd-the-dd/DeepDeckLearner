"""Playbook v3: plan in the net, then play the plan's first step in the Engine.

At each priority, attack or block decision the agent reads the marking of the decision in the v2
Petri net (`effect_graph/petri.py`) and runs A* (`effect_graph/search.py`) to `Victory(me)`, with a
budget in nodes and in milliseconds. The plan's first action is mapped to a legal Engine action:

- a cast, a land or an activation picks the card; the fallback agent (Playbook v2) then picks how
  (payment, targets) among that card's legal actions;
- a pass is "pass priority";
- an attack plan ("so many of this kind") and a block plan are decided once per combat, then
  declared one attacker or blocker at a time.

Anything else falls back to Playbook v2 (the main pilot with its playbook, combat plans and cast
equity): no plan within the budget, a dead end, or a plan step with no legal action. Every
fallback is counted by reason. Opponent actions stay outside the search (it is optimistic, like
h); the chance and opponent nodes of AO* plug into `NetSearch.successors`.
"""

from __future__ import annotations

import re
import time
import traceback
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from deepdeck_agent import Agent, Decision, DecisionResponse, Game
from deepdeck_agent.decisions import Action
from deepdeck_agent.protocol import DecisionResolvedRequest

from .block_rescue import block_rank, saving_block, size
from .effect_graph.adversarial import block_parts
from .effect_graph.petri import (
    PetriNet,
    Transition,
    build_petri_net,
    known_library_depth,
    marking_from_decision,
)
from .effect_graph.petri_ir import _wished
from .effect_graph.petri_net import NetTooLarge
from .effect_graph.relaxed import Relaxation
from .effect_graph.search import NetSearch, SearchResult, Step
from .phase_clock import PhaseClock

PLANNED = frozenset({"priority", "attackers", "blockers"})
NOT_ACTIONS = frozenset({"mana", "trigger", "draw", "discard", "delve", "hit", "strike", "die", "lose", "claim",
                         "attach", "putBack", "look", "offer"})
"""Plan steps the Engine does by itself (mana is paid inside a cast's action; an Equipment
attaches as its equip ability resolves, to the creature the activation targeted)."""
PASSES = frozenset({"pass", "resolve"})
"""Plan steps played by passing priority: a pass, or the resolution of an activation the plan
left waiting on the stack (`held_activations`: the top one resolves once both players pass)."""
GRAVEYARD_SUFFIXES = ("@flashback", "@escape", "@jumpStart", "@retrace", "@graveyardCastWithDiscard", "@permitted")
MODEL = "net-astar/v1"
WISHES_FIT = 28_000
"""The transitions a net with the sideboard's cards may have while it is built; beyond, it is built without them."""
ALTERNATIVE = re.compile(r"@alt\d")
"""A cast transition for one of the card's alternative costs (`casts`: `@alt<i>`)."""


def _fold(name: str | None) -> str:
    return (name or "").casefold()


def _acting_card(net: PetriNet, t: Transition) -> str | None:
    """The card whose Engine action fires a transition: an ability granted to a creature (the
    net's piece moved onto the creature's kind, `grantedTo`) is activated from that creature; a
    face cast or played on its own (an Adventure, a half of a split card, `faceOf`) is its card's."""
    holder = t.provenance.get("grantedTo")
    if t.kind == "cast" and isinstance(t.provenance.get("fused"), str):
        return str(t.provenance["fused"])  # a fused split spell is cast from its card
    if t.kind == "activate" and isinstance(holder, str):
        info = net.kinds.get((t.side or "me", holder))
        return str((info or {}).get("card") or holder)
    return _cast_card(t)


def _cast_card(t: Transition) -> str | None:
    """The card a move is of: the whole card for a face cast or played on its own (`faceOf`)."""
    face_of = t.provenance.get("faceOf")
    return face_of if t.kind in {"cast", "land"} and isinstance(face_of, str) else t.card


SACRIFICED_STATES = {"bf": "bf", "tapped": "tapped", "new": "new", "atk": "atk", "struck": "atk", "done": "atk",
                     "blocking": "blocking"}
"""The net zone a sacrifice takes its permanent from (`own_sacrifices`, `own_card_sacrifices`),
as the state the Engine shows it in (`_permanent_state`): an attacker is attacking before and
after its combat damage."""


def _given_as_cost(t: Transition) -> str | None:
    """The kind of the permanent the move gives up: sacrificed, or returned to its owner's hand as a cost."""
    kind = t.provenance.get("sacrifices") or t.provenance.get("returnsCost")
    return kind if isinstance(kind, str) else None


def _sacrificed_state(t: Transition) -> str | None:
    """The state the move's sacrifice (`_given_as_cost`) takes its permanent in: the zone of its
    input place `<zone>:<side>:<kind>` (`SACRIFICED_STATES`). None when it sacrifices nothing."""
    kind = _given_as_cost(t)
    if kind is None:
        return None
    own = f"{t.side or 'me'}:{kind}"
    zones = [zone for zone, _, rest in (place.partition(":") for place, _ in t.inputs)
             if rest == own and zone in SACRIFICED_STATES]
    return SACRIFICED_STATES[zones[-1]] if zones else None


def _permanent_state(game: Game, instance_id: str) -> str | None:
    """The state the Engine shows a permanent in, as the net's zones read it
    (`marking_from_decision`): attacking (`atk`), `blocking`, `tapped`, summoning sick (`new`: a
    creature without haste) or ready (`bf`). None when it is not on the battlefield."""
    card = game.permanent(instance_id)
    if card is None:
        return None
    combat = game.raw.get("combat")
    combat = combat if isinstance(combat, Mapping) else {}
    for key, ident, state in (("attackers", "attackerId", "atk"), ("blockers", "blockerId", "blocking")):
        if any(isinstance(e, Mapping) and str(e.get(ident)) == instance_id for e in combat.get(key) or ()):
            return state
    if card.tapped:
        return "tapped"
    all_stats = game.raw.get("calculatedStats")
    stats = all_stats.get(instance_id) if isinstance(all_stats, Mapping) else None
    stats = stats if isinstance(stats, Mapping) else {}
    creature = "Creature" in card.type_line or "currentPower" in stats
    keywords = [*(stats.get("keywords") or ()), *(card.definition.get("keywords") or ())]
    sick = bool(card.raw.get("summoningSick") or card.raw.get("summoningSickness")) and creature and \
        not any("haste" in str(k).casefold() for k in keywords)
    return "new" if sick else "bf"


def _alternative_cost(t: Transition, actions: list[Action]) -> list[Action]:
    """A cast for an alternative cost (`@alt<i>`, evoke): only the options that use one, of the
    same mode when the move names it (an option that names none is kept). Any other cast: the
    options that pay the card's own cost, when some do."""
    def used(a: Action) -> bool:
        return bool((a.raw.get("decisions") or {}).get("useAlternativeCost"))

    def free(a: Action) -> bool:  # a permanent lets it be cast for no mana (Omniscience)
        return bool((a.raw.get("decisions") or {}).get("withoutPayingManaCost"))

    if t.provenance.get("free"):
        return [a for a in actions if free(a)]
    if not (ALTERNATIVE.search(t.id) or t.provenance.get("evoke")):
        return [a for a in actions if not used(a) and not free(a)] or [a for a in actions if not used(a)] or actions
    mode = "evoke" if t.provenance.get("evoke") else t.provenance.get("alternativeCostMode")
    picked = [a for a in actions if used(a)]
    if isinstance(mode, str):
        picked = [a for a in picked if _fold(str((a.raw.get("decisions") or {}).get("alternativeCostMode") or mode))
                  == _fold(mode)]
    return picked


def _names(name: str | None) -> set[str]:
    """A card's name and its faces' names (a net card is named by its full name). A token the
    Engine names `X Token` is `X` in the net: both names are its."""
    folded = _fold(name)
    if not folded:
        return set()
    names = {folded, *(part.strip() for part in folded.split("//"))}
    return names | {n.removesuffix(" token") for n in names if n.endswith(" token") and n != "token"}


def _same_card(wanted: str | None, name: str | None) -> bool:
    """Do two names call the same card? The net names an adventure or split card by its full
    name ("Front // Back"); the Engine may call it by one face: a face name in common is enough,
    either way round."""
    return bool(_names(wanted) & _names(name))


def _same_face(t: Transition, action: Action) -> bool:
    """Is a cast option of a card with faces the face the net's cast plays? A face cast on its
    own (`faceOf`) is the option that casts it as an Adventure or names it ("Cast <face> ...");
    the card's own cast is one that does neither. Any other move fits any option."""
    card = _cast_card(t)
    if t.kind != "cast" or " // " not in str(card):
        return True
    label = _fold(action.label)
    decisions = action.raw.get("decisions") or {}
    faces = [part.strip() for part in _fold(card).split("//")]

    def casts(face: str) -> bool:  # "Cast <face> from hand", "Cast <face>: <modes>", ...
        return label == f"cast {face}" or label.startswith((f"cast {face} ", f"cast {face}:"))

    if t.provenance.get("faceOf"):
        return decisions.get("castAsAdventure") is True or casts(_fold(t.card))
    return decisions.get("castAsAdventure") is not True and not any(casts(face) for face in faces[1:])


def stacked_spells(raw: Mapping[str, Any], player_id: str) -> list[Mapping[str, Any]]:
    """The opponent's spells I may answer: those of `answered`, the stack of a position read as if it were empty."""
    found: dict[str, Mapping[str, Any]] = {}
    for item in raw.get("answered") or []:
        definition = (item.get("card") or {}).get("definition")
        if definition and definition.get("name") and not item.get("abilityKind") and str(item.get("controller")) != player_id:
            found[str(definition["name"])] = definition
    return list(found.values())


class NetPlannerAgent(Agent):
    """Playbook v3 around a fallback agent (Playbook v2). Every hook the planner does not use is
    the fallback's; attributes it does not have are the fallback's too."""

    def __init__(self, fallback: Agent, *, max_nodes: int = 200, max_ms: float = 300.0) -> None:
        self.fallback = fallback
        self.max_nodes = max_nodes
        self.max_ms = max_ms
        self._deck: list[Mapping[str, Any]] = []
        self._wished: list[Mapping[str, Any]] = []
        """The sideboard's cards a wish of the deck can take: the net holds them, outside the library."""
        self._rules: dict[str, Mapping[str, Any]] = {}
        self._nets: dict[frozenset[str], tuple[PetriNet, NetSearch]] = {}
        self.light = False
        """Build the nets without the relaxed heuristic's tables and read each decision's position once:
        for an agent that uses the planner as a bridge to the Engine and never runs its searches
        (Playbook v3.2, `net_value.py`)."""
        self._known_depth = 0
        """The deepest known library top a decision of this game has shown (`known_library_depth`):
        it only grows, so the net is not rebuilt each time fewer cards are known."""
        self._combat: dict[str, Any] = {}
        self._explanation: dict[str, object] | None = None
        self._sacrifice: str | None = None
        """The card of the creature the last chosen plan step sacrifices: an effect that has me
        choose it as it resolves (a `resolutionChoice`) takes that one."""
        self._sacrifice_state: str | None = None
        """The state the plan's step sacrifices that creature in (`_sacrificed_state`): of two
        copies of the card, the one in that state."""
        self.counters: Counter[str] = Counter()
        self.decision_ms: list[float] = []
        self.search_ms: list[float] = []
        self.nodes: list[int] = []
        self.plan_lengths: list[int] = []
        self.errors: list[str] = []
        self._lookups: dict[str | None, tuple[Any, set[str]]] | None = None
        """While a decision's moves are matched (`_looked_up`): each option's card and names by
        instance id, looked up once (`_option`)."""
        self.unmapped: Counter[str] = Counter()
        """Plan steps with no legal Engine action, by transition kind and side (no card names)."""
        """The first planner errors (each falls back to Playbook v2)."""
        self.clock = PhaseClock()
        """The phases of the decision being made: `netPlan["phases"]` (ms by phase)."""
        self.phase_ms: dict[str, float] = {}
        """Each phase's ms over every decision with a `netPlan` (the summary's `phaseMs`)."""
        self.phase_decisions: Counter[str] = Counter()
        """The decisions each phase ran in."""

    def __getattr__(self, name: str) -> Any:
        if name == "fallback":
            raise AttributeError(name)
        return getattr(self.fallback, name)

    # -- the fallback's hooks ------------------------------------------------------------------

    def use_deck(self, cards: Sequence[Mapping[str, Any]]) -> None:
        """My compiled list (with Engine `rules`): the net's side "me". The bench gives it; else
        each game's known deck does, when it carries the rules."""
        self._set_deck(cards)
        use = getattr(self.fallback, "use_deck", None)
        if callable(use):
            use(cards)

    def _set_deck(self, cards: Sequence[Any]) -> None:
        deck = [c for c in cards if isinstance(c, Mapping)]
        if deck != self._deck:
            self._deck = deck
            self._rules = {_fold(str(c.get("name"))): c for c in deck if c.get("rules")}
            self._wished = _wished(deck)
            self._nets.clear()
            self._known_depth = 0

    async def analyze_starting_situation(self, observation: dict[str, object],
                                         known_deck: list[dict[str, object]]) -> None:
        await self.fallback.analyze_starting_situation(observation, known_deck)

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        if any(isinstance(c, Mapping) and c.get("rules") for c in known_deck):
            self._set_deck(known_deck)
        self._combat = {}
        await self.fallback.on_game_start(game, known_deck)

    async def on_observation(self, game: Game) -> None:
        await self.fallback.on_observation(game)

    async def on_event(self, event: Any, game: Game) -> None:
        await self.fallback.on_event(event, game)

    async def on_decision_resolved(self, result: DecisionResolvedRequest) -> None:
        await self.fallback.on_decision_resolved(result)

    async def on_game_end(self, outcome: dict[str, object]) -> None:
        await self.fallback.on_game_end(outcome)

    @property
    def last_decision_explanation(self) -> dict[str, object] | None:
        return self._explanation

    # -- decisions -----------------------------------------------------------------------------

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        started = time.perf_counter()
        self.clock.start()
        try:
            planned = self._planned_sacrifice(decision)
            if planned is not None:
                return planned
            if decision.kind not in PLANNED:
                return await self._fall_back(decision, None)
            self.counters["decisions"] += 1
            if not self._deck:
                return await self._fall_back(decision, "noDeck")
            try:
                if decision.kind == "priority":
                    return await self._priority(decision)
                return await self._combat_step(decision)
            except Exception as error:  # noqa: BLE001 - the planner never stops the game
                if len(self.errors) < 5:
                    self.errors.append("".join(traceback.format_exception_only(type(error), error)).strip()
                                       + " @ " + traceback.extract_tb(error.__traceback__)[-1].name)
                self._combat = {}
                return await self._fall_back(decision, "error")
        finally:
            if decision.kind in PLANNED:
                self.decision_ms.append(1000 * (time.perf_counter() - started))
            self._time_phases()

    def _time_phases(self) -> None:
        """The decision's phases (`clock`) into its `netPlan`: `phases` (ms by phase, `other` the
        time no phase holds), `decisionMs` (the whole decision) and `phaseNotes` (cache hits)."""
        explanation = self._explanation
        if not isinstance(explanation, dict) or not isinstance(explanation.get("netPlan"), Mapping):
            return
        total, phases = self.clock.report()
        for name, ms in phases.items():
            self.phase_ms[name] = self.phase_ms.get(name, 0.0) + ms
            self.phase_decisions[name] += 1
        plan = {**explanation["netPlan"], "phases": phases, "decisionMs": total}  # type: ignore[dict-item]
        if self.clock.notes:
            plan["phaseNotes"] = dict(self.clock.notes)
        # a copy: the explanation may be the fallback's own dict
        self._explanation = {**explanation, "netPlan": plan}

    async def _ask_fallback(self, decision: Decision) -> DecisionResponse:
        """Playbook v2's answer (its time is the `playbookV2` phase)."""
        with self.clock.phase("playbookV2"):
            return await self.fallback.make_decision(decision)

    async def _fall_back(self, decision: Decision, reason: str | None,
                         search: SearchResult | None = None) -> DecisionResponse:
        if reason is not None:
            self.counters["fallback"] += 1
            self.counters[f"fallback.{reason}"] += 1
        response = await self._ask_fallback(decision)
        explanation = getattr(self.fallback, "last_decision_explanation", None)
        self._explanation = explanation
        if reason is not None:
            self._explanation = {**(explanation or {}), "netPlan": {
                "model": MODEL, "fallback": reason, **(search.to_dict() if search is not None else {})}}
        return response

    def _search(self, decision: Decision) -> tuple[PetriNet, SearchResult]:
        net, search = self._net(decision)
        with self.clock.phase("marking"):
            marking = marking_from_decision(net, {"playerId": decision.player_id, "observation": decision.game.raw},
                                            decks={"me": self._deck})
        with self.clock.phase("search"):
            result = search.search(marking, max_nodes=self.max_nodes, max_seconds=self.max_ms / 1000)
        self.search_ms.append(1000 * result.seconds)
        self.nodes.append(result.nodes)
        self.counters[f"search.{result.status}"] += 1
        if result.status == "found":
            self.plan_lengths.append(len(result.plan))
        return net, result

    def _net(self, decision: Decision) -> tuple[PetriNet, NetSearch]:
        """The net of my list, my tokens in play, and the opponents' cards seen so far (their rules
        read from my list when I play the same card; otherwise the visible body only). Rebuilt
        when a new card shows, or more cards on top of a library are known than it keeps."""
        key, mine, seen = self._listed(decision.game.raw, decision.player_id)
        if key not in self._nets:
            with self.clock.phase("buildNet"):
                self._nets[key] = self._built(self._deck, mine, seen, self._known_depth)
            self.clock.note("buildNet", "built")
        elif "buildNet" not in self.clock.notes:
            self.clock.note("buildNet", "hit")
        return self._nets[key]

    def _listed(self, raw: Mapping[str, Any], player_id: str) -> tuple[
            frozenset[str], list[Mapping[str, Any]], list[Mapping[str, Any]]]:
        """What the net of an observation is built from: (its key, my tokens in play, the opponents'
        cards seen)."""
        seen: dict[str, Mapping[str, Any]] = {}
        mine: dict[str, Mapping[str, Any]] = {}
        for player in raw.get("players") or []:
            if not isinstance(player, Mapping):
                continue
            if str(player.get("id")) == player_id:
                for card in player.get("battlefield") or []:
                    definition = card.get("definition") if isinstance(card, Mapping) else None
                    if not isinstance(definition, Mapping) or not definition.get("name"):
                        continue
                    if definition.get("isToken") or card.get("isToken"):
                        mine.setdefault(str(definition["name"]), {**definition, "isToken": True})
                    elif str(card.get("owner") or player_id) != player_id:
                        # an opponent's card I control (a gain of control): its rules stay on its
                        # owner's side, read from my list when I play it too
                        name = _fold(str(definition["name"]))
                        seen.setdefault(name, self._rules.get(name, definition))
                continue
            for zone in ("battlefield", "graveyard", "exile"):
                for card in player.get(zone) or []:
                    definition = card.get("definition") if isinstance(card, Mapping) else None
                    if isinstance(definition, Mapping) and definition.get("name"):
                        name = _fold(str(definition["name"]))
                        seen.setdefault(name, self._rules.get(name, definition))
        for definition in stacked_spells(raw, player_id):  # (cast for the first time, it is in no zone yet: it is what I answer)
            name = _fold(str(definition["name"]))
            seen.setdefault(name, self._rules.get(name, definition))
        self._known_depth = max(self._known_depth, known_library_depth(raw))
        key = frozenset(seen) | frozenset(f"token:{name}" for name in mine) | {f"knownDepth:{self._known_depth}"}
        return key, list(mine.values()), list(seen.values())

    def _built(self, deck: Sequence[Mapping[str, Any]], mine: Sequence[Mapping[str, Any]],
               seen: Sequence[Mapping[str, Any]], known_depth: int,
               most: int | None = None) -> tuple[PetriNet, NetSearch]:
        """The net of those cards. It reads no state of the agent's but `light`: another thread may ask."""
        outside = [{**c, "isSideboard": True, "quantity": 1} for c in self._wished]
        main = [c for c in deck if not c.get("isSideboard") and str(c.get("section", "main")) != "sideboard"]
        try:
            net = build_petri_net([*main, *mine, *outside], list(seen), known_depth=known_depth,
                                  most=min(most or WISHES_FIT, WISHES_FIT) if outside else most)
        except NetTooLarge:
            if not outside:
                raise
            net = build_petri_net([*main, *mine], list(seen), known_depth=known_depth, most=most)  # without the sideboard
        return net, NetSearch(net, "me", relaxation=Relaxation(net, "me", compiled=False) if self.light else None)

    def _reason(self, net: PetriNet, chosen: str, result: SearchResult) -> str:
        shown = [net.transitions[s.transition].label + (f" x{s.times}" if s.times > 1 else "")
                 for s in result.plan if net.transitions[s.transition].kind not in {"pass", *NOT_ACTIONS - {"draw"}}]
        passes = sum(1 for s in result.plan if net.transitions[s.transition].kind == "pass")
        return (f"{chosen}, because this plan wins in {len(result.plan)} actions: "
                f"{'; '.join(shown[:10]) or 'pass'}{'; ...' if len(shown) > 10 else ''} ({passes} passes).")

    def _explain(self, decision: Decision, choice: str, net: PetriNet, result: SearchResult,
                 base: Mapping[str, object] | None = None) -> None:
        self.counters["planned"] += 1
        self._explanation = {**(base or {}), "kind": decision.kind, "choice": choice,
                             "reason": self._reason(net, choice, result),
                             "netPlan": {"model": MODEL, **result.to_dict()}}

    async def _priority(self, decision: Decision) -> DecisionResponse:
        net, result = self._search(decision)
        return await self._act(decision, net, result)

    async def _act(self, decision: Decision, net: PetriNet, result: SearchResult) -> DecisionResponse:
        """The priority action the search's `result` plays (its plan's first action), or Playbook v2's."""
        if result.status != "found":
            return await self._fall_back(decision, result.status, result)
        step = self._first_action(net, result.plan)
        if step is None or net.transitions[step.transition].kind in PASSES:
            action = decision.first("passPriority")
            if action is None:
                self._unmapped(f"pass with no passPriority ({decision.kind})")
                return await self._fall_back(decision, "unmapped", result)
            self._explain(decision, action.label or action.id, net, result)
            return decision.choose(action)
        matches = self._matching(decision, net, step)
        if not matches:
            self._unmapped(step.transition)
            return await self._fall_back(decision, "unmapped", result)
        # The plan picks the card; Playbook v2 picks how (payment, targets) among its actions.
        narrowed = Decision(decision.request_id, decision.player_id,
                            {**decision.raw, "options": [a.raw for a in matches]}, decision.game)
        response = await self._ask_fallback(narrowed)
        base = getattr(self.fallback, "last_decision_explanation", None)
        label = next((a.label for a in matches if a.id == response.action_id), None) or str(response.action_id)
        self._explain(decision, label, net, result, base)
        return response

    def _unmapped(self, what: str) -> None:
        self.unmapped[what.split(":", 1)[0] if ":" not in what else ":".join(what.split(":")[:2])] += 1

    @staticmethod
    def _first_action(net: PetriNet, plan: Sequence[Step]) -> Step | None:
        for step in plan:
            if net.transitions[step.transition].kind not in NOT_ACTIONS:
                return step
        return None

    def _planned_sacrifice(self, decision: Decision) -> DecisionResponse | None:
        """A choice made as an effect resolves (`resolutionChoice`) of the permanent to sacrifice:
        the creature of the card the plan's step sacrificed, when an option names only that card;
        of two copies, the one in the state the step sacrificed it in (`_sacrifice_state`)."""
        if decision.kind != "resolutionChoice" or not self._sacrifice:
            return None
        wanted = _fold(self._sacrifice)
        named: list[tuple[Action, list[str]]] = []
        for action in decision.actions:
            chosen = action.raw.get("decisions") or {}
            ids = [i for key, value in chosen.items() if "sacrific" in str(key).casefold() and isinstance(value, list)
                   for i in value if isinstance(i, str)]
            if ids and all(_same_card(wanted, getattr(decision.game.card(i), "name", None)) for i in ids):
                named.append((action, ids))
        if not named:
            return None
        state = self._sacrifice_state
        fitting = [(a, ids) for a, ids in named
                   if state is None or all(_permanent_state(decision.game, i) == state for i in ids)]
        if not fitting:
            self.counters["line.sacrificeState"] += 1  # no copy in the planned state: the first one
        action, ids = (fitting or named)[0]
        self._sacrifice = None
        self._sacrifice_state = None
        self.counters["planned.sacrifice"] += 1
        self._explanation = {"kind": decision.kind, "choice": action.label or action.id,
                             "reason": f"{action.label or action.id}: the plan's step sacrifices it.",
                             "netPlan": {"model": MODEL}}
        if (decision.choice or {}).get("kind") == "cardSelection":
            return decision.choose_cards(*ids)  # a card selection is answered with its cards
        return decision.choose(action)

    def _option(self, decision: Decision, action: Action) -> tuple[Any, set[str]]:
        """The option's card (`decision.card_for`) and its names (`_names`): looked up once per
        instance while a decision's moves are matched (`_lookups`), else each time."""
        memo = self._lookups
        key = action.card_instance_id
        got = memo.get(key) if memo is not None else None
        if got is None:
            card = decision.card_for(action)
            got = (card, _names(getattr(card, "name", None)))
            if memo is not None:
                memo[key] = got
        return got

    def _matching(self, decision: Decision, net: PetriNet, step: Step) -> list[Action]:
        """The Engine's legal actions for a plan step (its time is the `matching` phase)."""
        with self.clock.phase("matching"):
            return self._match_actions(decision, net, step)

    def _match_actions(self, decision: Decision, net: PetriNet, step: Step) -> list[Action]:
        t = net.transitions[step.transition]
        sacrificed = _given_as_cost(t)
        info = net.kinds.get(("me", sacrificed)) if isinstance(sacrificed, str) else None
        self._sacrifice = str((info or {}).get("card") or sacrificed) if sacrificed else None
        self._sacrifice_state = _sacrificed_state(t) if sacrificed else None
        kind = {"cast": "castSpell", "land": "playLand", "activate": "activateAbility"}.get(t.kind)
        if kind is None or t.side not in (None, "me"):
            return []
        wanted = _fold(_acting_card(net, t))
        actions = [a for a in decision.actions_of(kind)
                   if _names(wanted) & self._option(decision, a)[1]]
        if t.kind == "cast":
            # a card with faces: the option of the face the net casts
            actions = [a for a in actions if _same_face(t, a)]
            zone = "graveyard" if any(s in t.id for s in GRAVEYARD_SUFFIXES) else None
            preferred = [a for a in actions if (a.raw.get("decisions") or {}).get("castSourceZone") == zone] \
                if zone else [a for a in actions if (a.raw.get("decisions") or {}).get("castSourceZone") != "graveyard"]
            actions = preferred or actions
            actions = _alternative_cost(t, actions)
            # a fused split spell is the Engine's fused cast of the card; a half is not
            fused = bool(t.provenance.get("fused"))
            actions = [a for a in actions if bool((a.raw.get("decisions") or {}).get("fused")) == fused]
        if t.kind == "land":
            zone = "graveyard" if t.id.endswith("@gy") else "hand"
            actions = [a for a in actions if (a.raw.get("decisions") or {}).get("castSourceZone", "hand") == zone] \
                or actions
        if t.kind == "activate" and not t.provenance.get("grantedTo"):  # a granted one: not the card's own index
            index = t.provenance.get("ability")
            exact = [a for a in actions if (a.raw.get("decisions") or {}).get("abilityRuleIndex") == index]
            actions = exact or actions
        return actions

    # -- combat: decided once per combat, declared one creature at a time ----------------------

    async def _combat_step(self, decision: Decision) -> DecisionResponse:
        key = f"{decision.kind}:{decision.game.turn}"
        if self._combat.get("key") != key:
            self._combat = {"key": key, **await self._combat_plan(decision)}
        plan = self._combat
        if plan.get("fallback"):
            return await self._fall_back(decision, plan["fallback"], plan["result"])
        finish = decision.first("finishAttackers" if decision.kind == "attackers" else "finishBlockers")
        rescue: Action | None = None
        taken: dict[str, int] = plan.setdefault("taken", {})  # the attackers blocked so far, by block
        for index, (attacker, blocker, block) in enumerate(plan["todo"]):
            action = self._declare(decision, attacker, blocker, plan["listed"], taken, block)
            if action is not None:
                plan["todo"].pop(index)
                if action.attacker_id:
                    taken[action.attacker_id] = block
                self._explain(decision, action.label or action.id, plan["net"], plan["result"])
                return decision.choose(action)
        if decision.kind == "blockers" and not self._sure(decision, plan):
            rescue = saving_block(decision)
        if rescue is not None:
            self.counters["savingBlock"] += 1
            plan["reason"] = "the attackers left unblocked are lethal, and this block keeps me alive."
            self._explain(decision, rescue.label or rescue.id, plan["net"], plan["result"])
            return decision.choose(rescue)
        if finish is None:
            self._unmapped(f"no finish ({decision.kind})")
            return await self._fall_back(decision, "unmapped", plan["result"])
        self._explain(decision, finish.label or finish.id, plan["net"], plan["result"])
        return decision.choose(finish)

    @staticmethod
    def _sure(decision: Decision, plan: Mapping[str, Any]) -> bool:
        """Whether the combat's line wins whatever happens (`sure`), read on a net that names every attacker:
        the sizes of the creatures it does not name are only an average."""
        attackers = (decision.game.raw.get("combat") or {}).get("attackers") or []
        names = [getattr(decision.game.permanent(str(a.get("attackerId"))), "name", None) for a in attackers]
        return bool(plan.get("sure")) and all(_names(name) & plan["listed"] for name in names)

    async def _combat_plan(self, decision: Decision) -> dict[str, Any]:
        """The declarations of this combat from the plan's steps before its first pass:
        `(attacker kind's card, None, 0)` per attacker, `(attacker's card, blocker's card, block)` per
        blocker (`block_declarations`)."""
        net, result = self._search(decision)
        if result.status != "found":
            return {"fallback": result.status, "result": result}
        todo: list[tuple[str | None, str | None, int]] = []
        blocks: list[Step] = []
        for step in result.plan:
            t = net.transitions[step.transition]
            if t.kind == "pass":
                break
            if t.kind == "attack" and t.side == "me":
                card = self._kind_card(net, "me", t.id.split(":", 2)[2])
                todo += [(card, None, 0)] * step.times
            elif t.kind == "block" and t.side == "me":
                blocks.append(step)
        todo += self.block_declarations(net, blocks)
        listed = {face for info in net.kinds.values() if info.get("cardCopy") for face in _names(str(info["card"]))}
        return {"net": net, "result": result, "todo": todo, "listed": listed}

    @classmethod
    def block_declarations(cls, net: PetriNet, steps: Sequence[Step]) -> list[tuple[str | None, str | None, int]]:
        """`(attacker's card, blocker's card, block)` per blocker. The number of the block says which blockers
        share an attacker: two attackers of one name (two tokens) are blocked apart unless the net joins them."""
        todo: list[tuple[str | None, str | None, int]] = []
        last: dict[tuple[str, str], int] = {}
        count = 0
        for step in steps:
            t = net.transitions[step.transition]
            p, a, _, names = block_parts(t)
            joins = not any(place.startswith("atk:") for place, _ in t.inputs) and (p, a) in last
            for _ in range(step.times):
                if not joins:
                    count += 1
                    last[p, a] = count
                todo += [(cls._kind_card(net, p, a), cls._kind_card(net, "me", b), last[p, a]) for b in names]
        return todo

    @staticmethod
    def _kind_card(net: PetriNet, side: str, kind: str) -> str | None:
        """The card a kind is named after; None for a token or an unlisted creature (any
        creature no list names)."""
        info = net.kinds.get((side, kind))
        return str(info["card"]) if info and info.get("cardCopy") else None

    @staticmethod
    def _declare(decision: Decision, attacker: str | None, blocker: str | None,
                 listed: set[str], taken: Mapping[str, int] | None = None, block: int = 0) -> Action | None:
        """A legal declaration of this attacker (and blocker): a named card by name, a token or
        unlisted creature as any creature whose card no list names. `taken`: the attackers blocked
        already, by block: `block` goes on with its own, or takes one that no other has."""

        def fits(name: str | None, wanted: str | None) -> bool:
            if wanted is not None:
                return _same_card(wanted, name)
            return not (_names(name) & listed)

        if decision.kind == "attackers":
            options = [a for a in decision.actions_of("declareAttacker")
                       if fits(getattr(decision.card_for(a), "name", None), attacker)]
            players = [a for a in options if any("player" in str(v) for v in (a.raw.get("targets") or {}).values())]
            chosen = players or options
            return chosen[0] if chosen else None
        begun = block in (taken or {}).values()

        def order(action: Action) -> tuple[float, tuple[int, float]]:
            card = decision.game.card(action.attacker_id) if action.attacker_id else None
            return -size(decision.game, card)[0] if card is not None else 0.0, block_rank(decision, action)

        # The net gives the creatures it cannot name one power, their average, and the copies of a card too: any of
        # them is the one it blocks, and what gets through is the least when that is the strongest. The copy that
        # blocks it is the one best at it.
        for action in sorted(decision.actions_of("declareBlocker"), key=order):
            of = (taken or {}).get(action.attacker_id or "")
            if of != block if begun else of is not None:
                continue
            attacking = decision.game.card(action.attacker_id) if action.attacker_id else None
            if fits(getattr(decision.card_for(action), "name", None), blocker) and \
                    fits(getattr(attacking, "name", None), attacker):
                return action
        return None

    # -- report --------------------------------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        """Per game or bench: decisions planned and fallen back (by reason), time and nodes."""
        def median(values: Sequence[float]) -> float | None:
            ordered = sorted(values)
            return round(ordered[len(ordered) // 2], 2) if ordered else None

        def p95(values: Sequence[float]) -> float | None:
            ordered = sorted(values)
            return round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 2) if ordered else None

        return {"model": MODEL, "maxNodes": self.max_nodes, "maxMs": self.max_ms,
                "counters": dict(self.counters),
                "decisionMs": {"median": median(self.decision_ms), "p95": p95(self.decision_ms),
                               "n": len(self.decision_ms)},
                "searchMs": {"median": median(self.search_ms), "p95": p95(self.search_ms)},
                "nodes": {"median": median(self.nodes), "p95": p95(self.nodes)},
                "planLength": {"median": median(self.plan_lengths), "p95": p95(self.plan_lengths),
                               "n": len(self.plan_lengths)},
                "errors": self.errors, "unmapped": dict(self.unmapped),
                "decisionMsList": [round(x, 1) for x in self.decision_ms],
                "planLengths": self.plan_lengths,
                "phaseMs": {name: {"total": round(ms, 2), "n": self.phase_decisions[name]}
                            for name, ms in sorted(self.phase_ms.items(), key=lambda item: -item[1])}}
