"""The fast comparator: our deck against N decks of the metagame, in one pass, without a match.

For each opponent it puts side by side what composition alone can say (`deck_profile`,
`dependency`):

- **paths and fragility**: each side's ways to win, P(assembled by turn t), and what one answer or
  one named card leaves of them;
- **cross fragilities**: what our answers really take away from *their* paths, and the reverse.
  An answer kind (creature removal, counterspell, hand disruption, graveyard hate, a card that
  names a card) is worth P(we hold one by the path's turn) × the points it cuts from the path it
  hurts most. The verdict is about the hit itself: **strong** when one hit leaves at most 60% of
  the path, **weak** when it leaves 85% or more;
- **mana**: our land disruption (Wasteland, Port, Daze, Stifle) against their mana base, as the
  points of P(key mana by turn K + 1) one hit costs (`deck_profile`);
- **Maze of Ith**: one attacker untapped each turn. Against a combat path, the share of games in
  which the opponent has at most as many threats out by turn 4 as we have Mazes in play: then
  its combat clock is off (the lock regime, `combat_game.clock_under_maze`);
- **regime outlook** and plain-language strengths and weaknesses.

It runs in milliseconds per opponent; full matches only confirm (`matchup_sheet` holds the deeper,
slower effect-graph reading).
"""

from __future__ import annotations

import math
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .deck_profile import (
    DeckProfile,
    _kinds,
    _rules,
    cards_seen,
    disruptor_kind,
    is_land,
    main_deck,
    profile_deck,
)
from .dependency import (
    ANSWER_WORDS,
    LOCK_VALUES,
    Dependency,
    Hit,
    after_answer,
    after_lock,
    after_naming,
    answer_kinds,
    dependency_profile,
    printed_mana_value,
    without_card,
)

STRONG = 0.6
"""One hit that leaves at most this share of a path is strong."""
WEAK = 0.85
"""One hit that leaves at least this share of a path is weak."""
MAZE_TURN = 4
MANA_WORDS = {"wasteland": "land destruction (Wasteland)", "port": "land tapping (Rishadan Port)",
              "daze": "soft counters (Daze)", "stifle": "ability counters (Stifle)"}


def at_least_one(copies: int, size: int, seen: int) -> float:
    return 0.0 if copies <= 0 else 1 - math.comb(max(0, size - copies), seen) / math.comb(size, seen)


def is_maze(card: Mapping[str, Any]) -> bool:
    """Untaps an attacking creature and prevents its damage (Maze of Ith)."""
    return any(
        r.get("kind") == "activatedAbility" and {"untapPermanent", "preventDamage", "isAttacking"} <= _kinds(r)
        for r in _rules(card)
    )


@dataclass
class Deck:
    name: str
    cards: list[Mapping[str, Any]]
    """Main deck, one entry per physical card."""
    sideboard: list[Mapping[str, Any]] = field(default_factory=list)
    profile: DeckProfile | None = None
    paths: list[Dependency] = field(default_factory=list)

    @classmethod
    def read(cls, name: str, raw: Sequence[Mapping[str, Any]], *, opponents: int = 1) -> Deck:
        cards = main_deck(raw)
        side = [c for c in raw if c.get("isSideboard") or str(c.get("section", "main")) == "sideboard"]
        return cls(name, cards, side, profile_deck(name, cards, opponents=opponents), dependency_profile(cards))

    @property
    def mana_values(self) -> dict[str, int]:
        return {str(c.get("name")): printed_mana_value(c) for c in self.cards if not is_land(c)}

    @property
    def library(self) -> int:
        return sum(1 for c in self.cards if not c.get("isCommander"))

    def answers(self, *, sideboard: bool = False) -> dict[str, Counter[str]]:
        out: dict[str, Counter[str]] = {}
        for card in self.cards + (self.sideboard if sideboard else []):
            for kind in answer_kinds(card):
                out.setdefault(kind, Counter())[str(card.get("name"))] += 1
        return out


@dataclass
class CrossHit:
    actor: str
    victim: str
    kind: str
    cards: Counter[str]
    p_held: float
    path: str
    target: str
    before: float
    after: float
    turn: int
    sideboard: bool = False
    note: str = ""

    @property
    def residual(self) -> float:
        return self.after / self.before if self.before else 1.0

    @property
    def value(self) -> float:
        return self.p_held * (self.before - self.after)

    @property
    def verdict(self) -> str:
        return "strong" if self.residual <= STRONG else "weak" if self.residual >= WEAK else "moderate"

    def sentence(self) -> str:
        names = ", ".join(f"{n} {c}" for c, n in self.cards.most_common(3))
        where = " (sideboard)" if self.sideboard else ""
        if self.kind in MANA_WORDS:
            return (f"{self.actor}'s {MANA_WORDS[self.kind]}{where} ({names}; {round(100 * self.p_held)}% held by "
                    f"turn 2): one hit takes {self.victim}'s key mana on time from {round(100 * self.before)}% to "
                    f"{round(100 * self.after)}%: {self.verdict}.")
        if self.kind == "maze":
            return (f"{self.actor}'s Maze of Ith ({names}) stops one attacker a turn: {self.victim}'s combat "
                    f"clock is off in {round(100 * (1 - self.after))}% of games by turn {self.turn} (at most "
                    f"one threat out), {self.verdict}.")
        return (f"{self.actor}'s {ANSWER_WORDS[self.kind]}{where} ({names}; {round(100 * self.p_held)}% held by "
                f"turn {self.turn}) hit {self.victim}'s {self.path} on {self.target}: from "
                f"{round(100 * self.before)}% to {round(100 * self.after)}% assembled by turn {self.turn}, "
                f"{self.verdict}{self.note}.")


def hit_of(kind: str, dep: Dependency, actor: Deck, victim: Deck) -> tuple[Hit, str]:
    """One answer of `kind` on the path, and a note for the sentence."""
    if kind == "nameCard":
        return after_naming(dep.path), ""
    if kind != "manaValueLock":
        return after_answer(dep.path, {kind}), ""
    values = victim.mana_values
    hit = min((after_lock(dep.path, values, v) for v in LOCK_VALUES), key=lambda h: h.after)
    value = int(hit.target.rsplit(" ", 1)[1])
    own = sum(1 for c in actor.cards if not is_land(c) and printed_mana_value(c) == value
              and not answer_kinds(c) & {"manaValueLock"})
    theirs = sum(1 for c in victim.cards if not is_land(c) and printed_mana_value(c) == value)
    return hit, (f"; set on {value} it turns off {theirs} of {victim.name}'s spells in all, and {own} of "
                 f"{actor.name}'s own")


PRIORITY = ("combo", "reanimation", "altWin", "combat")


def primary(deck: Deck) -> list[Dependency]:
    """The paths a deck is built around: its combos and reanimation when it has them (a Twin
    deck's Pestermites also attack, but the deck is built for the loop), else all of them."""
    for kind in PRIORITY[:2]:
        found = [d for d in deck.paths if d.path.kind == kind]
        if found:
            return found
    return list(deck.paths)


def answer_hits(actor: Deck, victim: Deck, *, sideboard: bool = False) -> list[CrossHit]:
    """For each answer kind of `actor`, its hit on the victim path it hurts most."""
    hits = []
    main = actor.answers()
    for kind, names in actor.answers(sideboard=sideboard).items():
        if sideboard and kind in main:
            continue  # the sideboard pass only adds the kinds the main deck lacks
        best: CrossHit | None = None
        for dep in primary(victim):
            hit, note = hit_of(kind, dep, actor, victim)
            if hit.after >= hit.before:
                continue
            held = at_least_one(sum(names.values()), actor.library, cards_seen(dep.path.turn))
            candidate = CrossHit(actor.name, victim.name, kind, names, held, dep.path.label, hit.target,
                                 hit.before, hit.after, dep.path.turn, sideboard and kind not in main, note)
            if best is None or candidate.before - candidate.after > best.before - best.after:
                best = candidate
        if best is not None:
            hits.append(best)
    return hits


def card_hits(card: Mapping[str, Any], actor: Deck, victim: Deck) -> list[CrossHit]:
    """One card's best hit on the victim, for each thing it can do (Surgical Extraction: graveyard
    hate and naming a card), as if `actor` played it."""
    name = str(card.get("name"))
    probe = Deck(actor.name, [*actor.cards, card], [], actor.profile, actor.paths)
    hits = []
    for kind in sorted(answer_kinds(card)):
        best: CrossHit | None = None
        for dep in primary(victim):
            hit, note = hit_of(kind, dep, actor, victim)
            if hit.after >= hit.before:
                continue
            candidate = CrossHit(actor.name, victim.name, kind, Counter({name: 1}),
                                 at_least_one(1, probe.library, cards_seen(dep.path.turn)), dep.path.label,
                                 hit.target, hit.before, hit.after, dep.path.turn, note=note)
            if best is None or candidate.residual < best.residual:
                best = candidate
        if best is not None:
            hits.append(best)
    return hits


def best_verdict(hits: Sequence[CrossHit]) -> str:
    """The verdict of a card's best use ("none" when it has nothing to hit)."""
    if not hits:
        return "none"
    return min(hits, key=lambda h: h.residual).verdict


def mana_hits(actor: Deck, victim: Deck) -> list[CrossHit]:
    out: list[CrossHit] = []
    if victim.profile is None:
        return out
    kinds: dict[str, Counter[str]] = {}
    for card in actor.cards:
        kind = disruptor_kind(card)
        if kind in MANA_WORDS:
            kinds.setdefault(str(kind), Counter())[str(card.get("name"))] += 1
    p = victim.profile
    for kind, names in kinds.items():
        held = at_least_one(sum(names.values()), actor.library, cards_seen(2))
        out.append(CrossHit(actor.name, victim.name, kind, names, held, "mana", "lands", p.one_late,
                            p.disruption[kind], p.key_mana + 1))
    return out


def maze_hits(actor: Deck, victim: Deck) -> list[CrossHit]:
    """Maze of Ith against the victim's combat path: off when at most `mazes` threats are out."""
    mazes = Counter(str(c.get("name")) for c in actor.cards if is_maze(c))
    combat = next((d for d in victim.paths if d.path.kind == "combat"), None)
    if not mazes or combat is None:
        return []
    threats = combat.path.roles[0].copies + combat.path.tutors
    seen = cards_seen(MAZE_TURN)
    size = combat.path.size
    # P(1 <= threats seen <= 1): one Maze answers a lone attacker; zero threats is no clock anyway.
    some = at_least_one(threats, size, seen)
    one = threats * math.comb(size - threats, seen - 1) / math.comb(size, seen)
    off = one / some if some else 0.0
    # Strong when the clock is off at least 40% of the time (residual 0.6), weak under 15%.
    held = at_least_one(sum(mazes.values()), actor.library, seen)
    return [CrossHit(actor.name, victim.name, "maze", mazes, held, combat.path.label, "attackers", 1.0, 1 - off,
                     MAZE_TURN)]


def regime_outlook(us: Deck, them: Deck) -> str:
    def best(deck: Deck) -> Dependency | None:
        return max(primary(deck), key=lambda d: d.p, default=None)

    ours, theirs = best(us), best(them)
    if theirs is None:
        return (f"unread: no way to win of {them.name} is read from its list (a lands or toolbox engine), so "
                "only the mana and Maze lines below apply")
    if theirs and theirs.path.kind in {"combo", "reanimation"} and theirs.p >= 0.3:
        return (f"combo imminent: {them.name}'s {theirs.path.label} is assembled by turn {theirs.path.turn} in "
                f"{round(100 * theirs.p)}% of games; our answers must be ready by then")
    if theirs.path.kind in {"combo", "reanimation"}:
        return (f"combo, not yet imminent: {them.name}'s {theirs.path.label} is assembled by turn "
                f"{theirs.path.turn} in only {round(100 * theirs.p)}% of games, so it plays a longer game around it; "
                "our answers to its pieces matter more than our clock")
    if ours and ours.path.kind in {"combo", "reanimation"} and ours.p >= 0.3:
        return f"combo imminent on our side: our {ours.path.label} by turn {ours.path.turn} in {round(100 * ours.p)}%"
    if theirs and theirs.path.kind == "altWin" and not any(d.path.kind == "combat" for d in them.paths):
        return f"race then attrition: {them.name} has no creature clock and wins late with {theirs.path.label}"
    if theirs.path.kind == "army":
        return (f"land engine: {them.name}'s {theirs.path.label}; it wins late, so answers to its payoff "
                "and its accelerators buy turns, and our clock must land before its army")
    giant = next((d for d in them.paths if d.path.kind == "giantThreat"), None)
    if giant:
        return (f"single giant threat: {them.name}'s {giant.path.label} lands by turn {giant.path.turn} in "
                f"{round(100 * giant.p)}% of games; one answer to that creature decides the race")
    return "race: both decks win through creatures; the side that answers threats one for one keeps the late game"


@dataclass
class Comparison:
    us: str
    them: str
    outlook: str
    paths: dict[str, list[str]]
    strengths: list[CrossHit]
    weaknesses: list[CrossHit]
    blanks: list[CrossHit]
    """Our answers and disruption that barely touch them (a weak verdict): cards to cut here."""
    sideboard: list[CrossHit]
    """What our sideboard-only answers would do, strong or weak: cards to bring in, or not."""
    seconds: float
    cards: list[CardScore] = field(default_factory=list)
    unscored: frozenset[str] = frozenset()
    """Lands and cards whose job the scores do not read (card flow), left out of "doing nothing"."""

    def lines(self) -> list[str]:
        out = [f"Regime outlook: {self.outlook}."]
        out += [f"{side}: {text}" for side, texts in self.paths.items() for text in texts]
        out += ["Strength: " + h.sentence() for h in self.strengths]
        out += ["Weakness: " + h.sentence() for h in self.weaknesses]
        out += ["Low value here: " + h.sentence() for h in self.blanks]
        out += ["Sideboard: " + h.sentence() for h in self.sideboard]
        out += ["Card score: " + c.sentence() for c in self.cards[:5]]
        idle = [f"{c.copies} {c.name}" for c in self.cards if c.score < 0.005 and not c.sideboard and c.why == ""
                and c.name not in self.unscored]
        if idle:
            out.append("Read as doing nothing here (main deck): " + ", ".join(idle) + ".")
        return out


def compare(us: Deck, them: Deck, *, sideboard: bool = True, top: int = 4) -> Comparison:
    start = time.perf_counter()
    ours = answer_hits(us, them) + mana_hits(us, them) + maze_hits(us, them)
    extra = sorted(answer_hits(us, them, sideboard=True), key=lambda h: h.residual) if sideboard else []
    theirs = answer_hits(them, us) + mana_hits(them, us) + maze_hits(them, us)
    ranked = sorted(ours, key=lambda h: -h.value)
    against = sorted(theirs, key=lambda h: -h.value)
    paths = {deck.name: [d.sentence() for d in deck.paths] for deck in (us, them)}
    scores = card_scores(us, them)
    unscored = frozenset(str(c.get("name")) for c in us.cards if not (
        disruptor_kind(c) or (not is_land(c) and (answer_kinds(c) or "Creature" in str(c.get("typeLine") or "")))))
    return Comparison(us.name, them.name, regime_outlook(us, them), paths,
                      [h for h in ranked if h.value >= 0.01 and h.verdict != "weak"][:top],
                      [h for h in against if h.value >= 0.01 and h.verdict != "weak"][:top],
                      [h for h in ours if h.verdict == "weak"][:top], extra, time.perf_counter() - start, scores,
                      unscored)


@dataclass
class CardScore:
    """What one card of ours (all its copies) is worth in one matchup, in points of games.

    - answer: P(a copy is held by the turn their main path needs) x the points one answer of its
      best kind cuts from that path (already weighted by how often they get there on time);
    - threat: the points our own path loses without it, weighted by 1 - P(their main path is on
      time): a clock matters only in the games that are races;
    - mana: P(a copy by turn 2) x the points one hit costs their key mana on time.
    Card flow (Brainstorm, Ponder) and late-game value are not scored."""

    name: str
    copies: int
    answer: float
    threat: float
    mana: float
    why: str
    sideboard: bool = False

    @property
    def score(self) -> float:
        return self.answer + self.threat + self.mana

    def sentence(self) -> str:
        where = " (sideboard)" if self.sideboard else ""
        return f"{self.copies} {self.name}{where}: {100 * self.score:.0f} points ({self.why or 'nothing read here'})"


def card_scores(us: Deck, them: Deck) -> list[CardScore]:
    main_names = Counter(str(c.get("name")) for c in us.cards)
    side_names = Counter(str(c.get("name")) for c in us.sideboard if str(c.get("name")) not in main_names)
    by_name = {str(c.get("name")): c for c in [*us.cards, *us.sideboard]}
    targets = primary(them)
    theirs = max((d.p for d in targets), default=0.0)
    race = 1 - theirs if any(d.path.kind in {"combo", "reanimation"} for d in targets) else 1.0
    profile = them.profile
    out = []
    for names, sideboard in ((main_names, False), (side_names, True)):
        for name, n in names.items():
            card = by_name[name]
            answer, threat, mana, why = 0.0, 0.0, 0.0, []
            for kind in sorted(answer_kinds(card)):
                for dep in targets:
                    hit, _ = hit_of(kind, dep, us, them)
                    value = at_least_one(n, us.library, cards_seen(dep.path.turn)) * hit.cut
                    if value > answer:
                        answer = value
                        why_answer = (f"{ANSWER_WORDS[kind]}: {round(100 * value / hit.cut) if hit.cut else 0}% held "
                                      f"by turn {dep.path.turn} x {round(100 * hit.cut)} points cut on {hit.target}")
            if answer:
                why.append(why_answer)
            for dep in us.paths:
                if any(name == c for r in dep.path.roles for c, _ in r.cards):
                    lost = dep.p - without_card(dep.path, name)
                    if race * lost > threat:
                        threat = race * lost
                        why_threat = (f"our {dep.path.label} loses {round(100 * lost)} points without it"
                                      + (f", x {round(100 * race)}% of games that are races" if race < 1 else ""))
            if threat:
                why.append(why_threat)
            disruptor = str(disruptor_kind(card))
            if disruptor in MANA_WORDS and profile is not None:
                cut = profile.one_late - profile.disruption[disruptor]
                mana = at_least_one(n, us.library, cards_seen(2)) * cut
                if mana > 0.005:
                    why.append(f"{MANA_WORDS[disruptor]}: {round(100 * cut)} points off their key mana on time")
                else:
                    mana = 0.0
            out.append(CardScore(name, n, answer, threat, mana, "; ".join(why), sideboard))
    return sorted(out, key=lambda c: -c.score)


def compare_all(us: Deck, opponents: Sequence[Deck], *, sideboard: bool = True) -> list[Comparison]:
    return [compare(us, them, sideboard=sideboard) for them in opponents]


__all__ = ["CardScore", "Comparison", "CrossHit", "Deck", "best_verdict", "card_hits", "card_scores", "compare",
           "compare_all", "is_land", "is_maze"]
