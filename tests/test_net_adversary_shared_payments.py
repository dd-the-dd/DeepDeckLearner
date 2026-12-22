"""Payments found once per marking for all the moves paid alike (`Mover._payment_class`, `_Taps`) are
the ones each move finds for itself: same payments, same moves, same order, same markings."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.mover import (
    FLOAT_BASES,
    FLOAT_TAPS,
    PAYMENT_SLACK,
    PAYMENTS,
    Mover,
)
from deepdeck_examples.effect_graph.petri import (
    PetriNet,
    Transition,
    build_petri_net,
    initial_marking,
)
from deepdeck_examples.effect_graph.search import PLENTY, Step


class PlainMover(Mover):
    """The payments found move by move, each tapping for itself: what the shared ones must equal."""

    def with_mana(self, marking: Mapping[str, float], t: Transition) -> list[Step] | None:
        """`t` with the mana it needs made first: [] when enabled as is, None when no mana makes
        it enabled. Mana abilities that make a colour `t` takes go first, then the others."""
        if self.net.enabled(marking, t):
            return []
        if not self.mana or t.generic is None and not any(p.startswith("mana:") for p, _ in t.inputs):
            return None  # any move with a mana cost: a spell, an ability, an attack paying a tax
        rich = dict(marking)
        for place in self.mana_places:
            rich[place] = PLENTY
        if not self.net.enabled(rich, t):
            return None
        current = dict(marking)
        steps: list[Step] = []
        colours = [(p, w) for p, w in t.inputs if p.startswith(f"mana:{self.player}:")]
        sources = self.sources(t)
        while len(steps) < 40:
            # first the abilities making a colour `t` still lacks (not the mana count every
            # ability adds to; a creature tapped for convoke pays a colour too), those paid by no
            # mana before the filters; the other abilities of a permanent that could make it last
            # (a land making {C}, or any colour for {1}, is kept for the colour); a creature
            # tapped for convoke after the mana abilities, for {1} unless it pays a colour still
            # lacking; the sources with the fewest choices first; then by id
            missing = {p for p, w in colours if current.get(p, 0.0) < w.value(current)}
            makers = [m for m in sources if any(p in missing or p.replace("cvk:", "mana:", 1) in missing
                                                for p, _ in m.outputs)]
            kept = {p for m in makers for p, _ in m.inputs if not p.startswith("mana:")}
            ready = [m for m in sources if self.net.enabled(current, m)]
            if not ready:
                return None
            m = min(ready, key=lambda m: (m not in makers, bool(m.provenance.get("convoke")),
                                          m.provenance.get("pays") not in (None, "generic"),
                                          any(p.startswith("mana:") for p, _ in m.inputs),
                                          any(p in kept for p, _ in m.inputs),
                                          max((self.flexibility[p] for p, _ in m.inputs), default=0),
                                          len(m.inputs), m.id))
            current = self.net.fire(current, m)
            steps.append(Step(m.id))
            if self.net.enabled(current, t):
                return steps
        return None

    def payments(self, marking: Mapping[str, float], t: Transition) -> list[list[Step]]:
        """Every distinct way to make the mana `t` needs, the greedy one (`with_mana`) first: []
        when none does, [[]] when `t` is enabled as is. A payment is a multiset of taps, one per
        class of interchangeable abilities (`mana_classes`) and count, and minimal (no tap can be
        left out), then the few that tap more so that mana my hand or known library needs floats
        (`floats`). At most `PAYMENTS`."""
        greedy = self.with_mana(marking, t)
        if greedy is None:
            return []
        if not greedy:
            return [[]]
        out = [greedy]
        seen = {self._payment_key(greedy)}
        limit = len(greedy) + PAYMENT_SLACK

        convoke = bool(t.provenance.get("convoke"))

        def tap(current: Mapping[str, float], group: int) -> Transition | None:
            return next((m for m in self.groups[group] if (convoke or not m.provenance.get("convoke"))
                         and self.net.enabled(current, m)), None)

        def walk(current: dict[str, float], first: int, taps: list[Transition]) -> None:
            for group in range(first, len(self.groups)):
                if len(out) >= PAYMENTS:
                    self.truncated += 1
                    return
                m = tap(current, group)
                if m is None:
                    continue
                after = self.net.fire(current, m)
                chosen = [*taps, m]
                if self.net.enabled(after, t):
                    steps = [Step(x.id) for x in chosen]
                    key = self._payment_key(steps)
                    if key not in seen and self._minimal(marking, t, chosen):
                        seen.add(key)
                        out.append(steps)
                elif len(chosen) < limit:
                    walk(after, group, chosen)

        walk(dict(marking), 0, [])
        for steps in self.floats(marking, t, out[:FLOAT_BASES], list(out)):
            key = self._payment_key(steps)
            if key in seen:
                continue
            if len(out) >= PAYMENTS:
                self.truncated += 1
                break
            seen.add(key)
            out.append(steps)
        return out

    def floats(self, marking: Mapping[str, float], t: Transition, bases: Sequence[Sequence[Step]],
               minimal: Sequence[Sequence[Step]] = ()) -> list[list[Step]]:
        """Payments that tap more than `t` needs so that mana a later card needs stays in the pool
        once `t` is paid (CR 106.4: it stays until the step ends): a land making two colours at
        once whose second colour the generic part would spend, a colour a card known on top of my
        library will need once drawn. Each is a minimal payment of `bases` and up to `FLOAT_TAPS`
        more taps, one at a time, each leaving more of the pips my hand and known library need
        (`demand`) in the pool than without it. Kept only when tapping before `t` beats paying `t`
        with its base, or another of the `minimal` payments its taps hold, and tapping the rest
        after it (`_beats_deferring`): else the float is a line the search already has. Not
        minimal: `payments` keeps these few only."""
        need = self.demand(marking, t)
        if not need:
            return []

        def pooled(after: Mapping[str, float]) -> float:
            return sum(min(after.get(c, 0.0), n) for c, n in need.items())

        def kept(current: Mapping[str, float]) -> float:
            return pooled(self.net.fire(current, t))

        convoke = bool(t.provenance.get("convoke"))
        out: list[list[Step]] = []
        for base in bases:
            current: Mapping[str, float] = marking
            for step in base:
                current = self.net.fire(current, step.transition)
            best = kept(current)
            extra: list[Step] = []
            while len(extra) < FLOAT_TAPS:
                pick: tuple[float, Transition, dict[str, float]] | None = None
                for group in self.groups:
                    m = next((x for x in group if (convoke or not x.provenance.get("convoke"))
                              and self.net.enabled(current, x)), None)
                    if m is None:
                        continue
                    trial = self.net.fire(current, m)
                    if not self.net.enabled(trial, t):
                        continue
                    score = kept(trial)
                    if score > best and (pick is None or score > pick[0]):
                        pick = (score, m, trial)
                if pick is None:
                    break
                best, current = pick[0], pick[2]
                extra.append(Step(pick[1].id))
            if extra and self._beats_deferring(marking, [*base, *extra], best, [base, *minimal], t, pooled):
                out.append([*base, *extra])
        return out

    def scarce_first(self, marking: Mapping[str, float], payments: list[list[Step]], t: Transition) -> list[Step]:
        """The payment searched first: the one that leaves the most of the scarcest colour, as
        untapped sources making it less the pips the cards in my hand and those known in my
        library need of it, the card `t` casts left out (the greedy one, first, on a tie)."""
        p = self.player
        demand: dict[str, float] = defaultdict(float)
        for card, need in self.pips.items():
            copies = marking.get(f"hand:{p}:{card}", 0.0) + marking.get(f"lib:{p}:{card}", 0.0)
            if t.kind == "cast" and card == t.card:
                copies = max(0.0, copies - 1.0)
            for colour, n in need.items():
                demand[colour] += copies * n
        if not demand:
            return payments[0]

        def slack(steps: list[Step]) -> tuple[float, ...]:
            current: Mapping[str, float] = marking
            for step in steps:
                current = self.net.fire(current, step.transition)
            supply: dict[str, float] = defaultdict(float)
            for m in self.mana:
                if self.makes[m.id] and self.net.enabled(current, m):
                    source = m.inputs[0][0] if m.inputs else None
                    count = current.get(source, 1.0) if source else 1.0
                    for colour in self.makes[m.id]:
                        supply[colour] += count
            return tuple(sorted(supply[c] - n for c, n in demand.items()))

        return max(payments, key=slack)  # max keeps the first of equal ones

    def _minimal(self, marking: Mapping[str, float], t: Transition, taps: Sequence[Transition]) -> bool:
        """No tap of `taps` can be left out: without any one of them, `t` is not enabled."""
        for skip in range(len(taps)):
            current: Mapping[str, float] = marking
            for i, m in enumerate(taps):
                if i != skip and self.net.enabled(current, m):
                    current = self.net.fire(current, m)
            if self.net.enabled(current, t):
                return False
        return True


    def _paid(self, marking: Mapping[str, float], mana: Sequence[Step]) -> dict[str, float]:
        current = dict(marking)
        for s in mana:
            current = self.net.fire(current, s.transition)
        return current


SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}


def _land(name: str, *mana: str) -> dict[str, Any]:
    """A land with one tap ability per entry of `mana`."""
    return {"name": name, "typeLine": "Land", "manaCost": "", "rules": [
        {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
         "effects": [{"kind": "addMana", "mana": m, "player": YOU}]} for m in mana]}


def _creature(name: str, cost: str, *mana: str) -> dict[str, Any]:
    return {**_land(name, *mana), "typeLine": "Creature — Elf", "manaCost": cost, "power": "1", "toughness": "2"}


def _filter(name: str) -> dict[str, Any]:
    """{1}, tap: one mana of any of two colours (an ability paid with mana)."""
    out = _land(name, "{U}", "{R}")
    for rule in out["rules"]:
        rule["costs"].insert(0, {"kind": "payMana", "manaCost": "{1}"})
    return out


def _bolt(name: str, cost: str, *extra: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": cost, "rules": [*extra, {
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                     "recipient": {"kind": "chosenTarget", "id": "target"}, "source": SELF}]}]}


CONVOKE = {"kind": "keywordAbility", "ability": {"kind": "convoke"}, "source": SELF}
SPARK, BLAZE, CHILL, CHORUS = (_bolt("Spark", "{R}"), _bolt("Blaze", "{2}{R}"), _bolt("Chill", "{1}{U}"),
                               _bolt("Chorus", "{2}{G}", CONVOKE))
SPRING, GROVE, REEF, PRISM = _land("Spring", "{U}", "{R}"), _land("Grove", "{G}"), _land("Reef", "{U}"), _filter("Prism")
TENDER, OTTER = _creature("Tender", "{G}", "{G}", "{R}"), _creature("Otter", "{1}{U}")
OGRE = _creature("Ogre", "{3}")
MINE = [SPARK, BLAZE, CHILL, CHORUS, SPRING, GROVE, REEF, PRISM, TENDER, OTTER]


def _position() -> tuple[PetriNet, dict[str, float]]:
    """Four targeted spells of one or more colours, one with convoke; lands making one or two colours, one
    paid with mana, and a creature that taps for mana and may be a spell's target too."""
    net = build_petri_net(MINE, [OGRE])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me": 4, **{f"hand:me:{c}": 1 for c in ("Spark", "Blaze", "Chill", "Chorus")},
                    "bf:me:Spring": 1, "bf:me:Grove": 1, "bf:me:Reef": 1, "bf:me:Prism": 1, "lands:me": 4,
                    "bf:me:Tender": 1, "bf:me:Otter": 1, "creatures:me": 2, "perms:me": 6,
                    "bf:opponent:Ogre": 2, "creatures:opponent": 2, "perms:opponent": 2,
                    "lib:me": 2, "lib:me:Spark": 1, "lib:me:Chill": 1, "startLife:opponent": 20})
    return net, net.settle(marking)


def _movers(net: PetriNet) -> tuple[Mover, Mover]:
    return (Mover(net, "me", relevant=None, own_turn_moves=True), PlainMover(net, "me", relevant=None, own_turn_moves=True))


@pytest.mark.parametrize("seed", range(4))
def test_shared_payments_are_the_ones_each_move_finds_for_itself(seed: int) -> None:
    net, start = _position()
    shared, plain = _movers(net)
    rng = random.Random(seed)
    marking, compared, several = start, 0, 0
    for _ in range(14):
        for t in shared.choices:
            assert shared.with_mana(marking, t) == plain.with_mana(marking, t), t.id
            payments = shared.payments(marking, t)
            assert payments == plain.payments(marking, t), t.id
            compared += bool(payments)
            several += len(payments) > 1
        assert shared.lone_pass(marking) == plain.lone_pass(marking)
        assert shared.moves(marking, greedy_only=True) == plain.moves(marking, greedy_only=True)
        assert shared.held_back == plain.held_back
        moves = shared.moves(marking)
        assert moves == plain.moves(marking)
        assert shared.truncated == plain.truncated
        if not moves:
            break
        # a tap by itself too: the next payments start from floating mana
        taps = [m for m in shared.mana if net.enabled(marking, m)]
        marking = net.settle(net.fire(marking, rng.choice(taps))) if taps and rng.random() < 0.3 else rng.choice(moves)[1]
        if rng.random() < 0.2:
            marking = start
    assert compared > 20 and several > 5


def test_a_target_that_makes_mana_is_not_paid_like_another_target() -> None:
    net, marking = _position()
    mover = _movers(net)[0]
    ogre, own, otter = (net.transitions[f"cast:me:Blaze@{x}"] for x in ("Ogre", "Tender:mine", "Otter:mine"))
    assert mover._payment_class(ogre) == mover._payment_class(net.transitions["cast:me:Blaze"])  # my mana reads neither
    assert mover._payment_class(ogre) != mover._payment_class(own)  # its mana taps it: it is there no more
    assert mover._payment_class(own) != mover._payment_class(otter)
    taps = [{s.transition.split(":")[2] for s in p} for p in mover.payments(marking, own)]
    assert taps and all("Tender" not in used for used in taps)
    assert any("Tender" in {s.transition.split(":")[2] for s in p} for p in mover.payments(marking, ogre))


def test_the_sources_are_tapped_once_per_marking_whatever_the_number_of_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = _position()
    shared, plain = _movers(net)
    asked: Counter[str] = Counter()
    enabled = PetriNet.enabled

    def counted(self: PetriNet, at: Mapping[str, float], t: Transition) -> bool:
        if t.kind == "mana":
            asked["mana"] += 1
        return enabled(self, at, t)

    monkeypatch.setattr(PetriNet, "enabled", counted)
    expected = plain.moves(marking)
    alone = asked.pop("mana")
    assert shared.moves(marking) == expected
    assert asked["mana"] * 4 < alone


def test_a_caller_may_change_its_marking_between_two_calls() -> None:
    net, marking = _position()
    shared, plain = _movers(net)
    blaze = next(t for t in shared.choices if t.id == "cast:me:Blaze")
    assert shared.payments(marking, blaze)
    marking["bf:me:Spring"] = marking["bf:me:Tender"] = marking["bf:me:Prism"] = 0.0  # no source of {R} is left
    assert shared.payments(marking, blaze) == plain.payments(marking, blaze) == []


def test_a_proof_is_the_same_with_payments_shared_or_not(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = _position()
    results = []
    for life in (6, 13):
        start = {**marking, "startLife:opponent": life}
        shared = AndOrSearch(net, "me").prove(start, max_nodes=400, max_seconds=60)
        with monkeypatch.context() as patch:
            for name in ("with_mana", "payments", "floats", "scarce_first", "_minimal", "_paid"):
                patch.setattr(Mover, name, getattr(PlainMover, name))
            alone = AndOrSearch(net, "me").prove(start, max_nodes=400, max_seconds=60)
        assert (shared.status, shared.nodes, shared.evaluations) == (alone.status, alone.nodes, alone.evaluations)
        assert shared.line == alone.line
        results.append(shared.status)
    assert results[0] == "proven"
