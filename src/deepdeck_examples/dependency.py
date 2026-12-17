"""A deck's dependency profile: its ways to win, the pieces each needs, their redundancy, and how
much one answer or one named card takes away. Composition only, exact odds, a few milliseconds.

A **path** is a way to win made of **roles**. A role is a set of interchangeable cards (copies
and functional substitutes) of which the path needs ``need``. The path is **assembled** by turn
t when every role has its count among the cards seen, **tutors** filling the missing pieces.

- combat: one role, the creatures the deck casts (any one of them is a threat);
- reanimation: a reanimation spell and a creature too big to cast;
- combo: the free loops the effect graph finds (`effect_graph.loops.find_loops`), with roles
  read from substitution: two cards share a role when swapping one for the other in a loop
  gives another loop (Splinter Twin / Kiki-Jiki, Deceiver Exarch / Pestermite);
- alternative win: a card that says "you win the game".

**Fragility** of a path, both read on P(assembled by turn t):

- **one answer** (a removal, a counter, a discard, graveyard hate, each able to hit some roles):
  the path then needs one more piece in the role the answer hurts most;
- **a named card** (Surgical Extraction, Lost Legacy): every copy of one card leaves the deck,
  the one that hurts most.

A combo with one piece per role loses most of its chance to one answer; a tempo deck with a dozen
interchangeable threats loses little. Simplifications: mana is not counted (see `deck_profile`);
a tutor fills any missing piece of a path it can find a card of; a reanimation target in hand is
assumed binned; answers act once, in time.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

from .deck_profile import (
    CHEAT_ABOVE,
    _front,
    _kinds,
    _power,
    _reanimates,
    _rules,
    _walk,
    cards_seen,
    cheapest_cost,
    disruptor_kind,
    is_land,
)

TURN = 3
"""Paths are read by this turn on the play (9 cards seen); an alternative win by `LATE_TURN`."""
LATE_TURN = 6
MIN_THREAT_POWER = 2
"""A creature counts as a threat of the combat path from this printed power (not mana dorks)."""

ANSWERS = ("removal", "counter", "discard", "graveyardHate", "nameCard")
ANSWER_WORDS = {
    "removal": "creature removal", "counter": "counterspells", "discard": "hand disruption",
    "graveyardHate": "graveyard hate", "nameCard": "cards that name a card",
    "manaValueLock": "Chalice-type locks",
    "landDestruction": "land destruction", "abilityCounter": "ability counters",
}
LOCK_VALUES = (0, 1, 2)
"""The mana values a Chalice of the Void is set on in practice."""


# -- reading the cards ------------------------------------------------------------------------


def answer_kinds(card: Mapping[str, Any]) -> set[str]:
    """What a card can answer with, read from its IR."""
    kinds: set[str] = set()
    land_hit = {"wasteland": "landDestruction", "stifle": "abilityCounter"}.get(str(disruptor_kind(card)))
    if land_hit:
        kinds.add(land_hit)
    if is_land(card):
        return kinds
    if disruptor_kind(card) == "graveyardHate":
        kinds.add("graveyardHate")
    for rule in _rules(card):
        nodes = list(_walk(rule))
        found = {str(n.get("kind")) for n in nodes}
        if rule.get("kind") == "spellAbility" and found & {"counterSpell", "counterStackObject"} and (
                "isActivatedAbility" not in found):
            kinds.add("counter")
        if "discardCards" in found and "revealHand" in found:
            kinds.add("discard")  # Thoughtseize, Cabal Therapy: look at their hand, they discard
        if "sharesCharacteristic" in found and "library" in found and "exile" in found:
            kinds.add("nameCard")
        if rule.get("kind") not in {"spellAbility", "triggeredAbility", "activatedAbility"}:
            continue
        if "moveCards" in found and "battlefield" in found:
            continue  # reanimation or blink, not removal
        targets_creature = any(
            n.get("kind") == "chooseTargets" and (
                (n.get("candidates") or {}).get("kind") == "anyTarget"  # Lightning Bolt, Orcish Bowmasters
                or any(m.get("kind") == "cardTypeContains" and m.get("value") == "Creature" for m in _walk(n)))
            for n in nodes)
        sweeper = any(  # Wrath of the Skies, Mogg Infestation: destroy each creature (of a player)
            n.get("kind") in {"destroyPermanent", "destroyPermanents", "exilePermanent"}
            and (n.get("permanent") or {}).get("kind") == "eachPermanent"
            and any(m.get("kind") == "cardTypeContains" and m.get("value") == "Creature" for m in _walk(n))
            for n in nodes)
        creature = any(n.get("kind") == "cardTypeContains" and n.get("value") == "Creature" for n in nodes)
        edict = "sacrificePermanents" in found and "opponentsOf" in found and creature  # Sheoldred's Edict
        shrink = (rule.get("kind") == "spellAbility" and "modifyPowerToughness" in found  # Massacre
                  and "eachPermanent" in found and creature)
        if (targets_creature and found & {"destroyPermanent", "exilePermanent", "dealDamage",
                                          "returnPermanentToOwnersHand"}) or sweeper or edict or shrink:
            kinds.add("removal")
    if mana_value_lock(card):
        kinds.add("manaValueLock")
    return kinds


def mana_value_lock(card: Mapping[str, Any]) -> bool:
    """Read from the effect graph: an ability that counters the opponent's spells, triggered by a
    spell cast under a guard on that spell's mana value (Chalice of the Void)."""
    from .effect_graph import build_effect_graph

    name = str(card.get("name"))
    if name not in _LOCKS:
        graph = build_effect_graph([dict(card)])
        guarded = {e["to"] for e in graph["edges"] if e["type"] == "triggersOn"
                   and any(n.get("kind") == "manaValueOf" for n in _walk(e.get("guard") or {}))}
        _LOCKS[name] = any(e["type"] == "targets" and e.get("effect") == "counterSpell" and e["from"] in guarded
                           and e["to"].startswith("res:opponent:") for e in graph["edges"])
    return _LOCKS[name]


_LOCKS: dict[str, bool] = {}


def printed_mana_value(card: Mapping[str, Any]) -> int:
    """Mana value of the front face's printed cost (X counts 0), what Chalice of the Void reads."""
    total = 0
    for symbol in re.findall(r"\{([^}]+)\}", str(card.get("manaCost") or "").split("//")[0]):
        if symbol.isdigit():
            total += int(symbol)
        elif symbol.upper() not in {"X", "Y", "Z"}:
            total += max((int(part) for part in symbol.split("/") if part.isdigit()), default=1)
    return total


def _tutor_target(card: Mapping[str, Any]) -> str | None:
    """"any" for a tutor to hand or play, "graveyard" for one to the graveyard (Entomb)."""
    if is_land(card):
        return None
    for rule in _rules(card):
        found = _kinds(rule)
        if not {"recordLibrarySearch", "moveCards"} <= found:
            continue
        destinations = {str((n.get("to") or {}).get("kind", n.get("to"))) for n in _walk(rule)
                        if n.get("kind") == "moveCards"}
        if destinations & {"hand", "battlefield"}:
            return "any"
        if "graveyard" in destinations:
            return "graveyard"
    return None


# -- paths ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Role:
    label: str
    cards: tuple[tuple[str, int], ...]
    answers: frozenset[str]
    need: int = 1

    @property
    def copies(self) -> int:
        return sum(n for _, n in self.cards)

    def words(self) -> str:
        names = ", ".join(f"{n} {name}" for name, n in self.cards[:4])
        more = f" and {len(self.cards) - 4} more" if len(self.cards) > 4 else ""
        return f"{self.label}: {self.copies} card{'s' if self.copies != 1 else ''} ({names}{more})"


@dataclass(frozen=True)
class Path:
    kind: str
    label: str
    roles: tuple[Role, ...]
    tutors: int
    size: int
    turn: int = TURN
    win: tuple[float, ...] = ()
    """P(the path has won by turn t), t = 1.., when a play-out measured it (the names payoff's army);
    `p` stays the odds of holding the roles, which answers change."""

    def p(self, turn: int | None = None) -> float:
        turn = self.turn if turn is None else turn
        return assembled(tuple(r.copies for r in self.roles), tuple(r.need for r in self.roles), self.tutors,
                         self.size, cards_seen(turn))


@lru_cache(maxsize=4096)
def assembled(copies: tuple[int, ...], needs: tuple[int, ...], tutors: int, size: int, seen: int) -> float:
    """P(every role has its need among `seen` cards, tutors filling the gaps): exact."""
    seen = min(seen, size)
    sizes = [*copies, tutors]
    others = size - sum(sizes)
    whole = math.comb(size, seen)
    total = 0.0

    def rec(i: int, left: int, counts: list[int], weight: int) -> None:
        nonlocal total
        if i == len(sizes):
            if left <= others:
                missing = sum(max(0, n - c) for n, c in zip(needs, counts[:-1], strict=True))
                if missing <= counts[-1]:
                    total += weight * math.comb(others, left) / whole
            return
        for k in range(min(sizes[i], left) + 1):
            rec(i + 1, left - k, [*counts, k], weight * math.comb(sizes[i], k))

    rec(0, seen, [], 1)
    return total


def _creature_answers(card: Mapping[str, Any]) -> frozenset[str]:
    return frozenset({"removal", "counter", "discard", "nameCard"})


def _role(label: str, cards: Iterable[str], copies: Mapping[str, int], answers: Iterable[str], need: int = 1) -> Role:
    named = Counter({c: copies[c] for c in cards})
    return Role(label, tuple(sorted(named.items(), key=lambda kv: (-kv[1], kv[0]))), frozenset(answers), need)


def _substitution_roles(loops: Sequence[tuple[str, ...]]) -> list[set[str]]:
    """Group loop pieces into roles: a ~ b when swapping a for b in a loop gives another loop."""
    sets = {frozenset(loop) for loop in loops}
    cards = sorted({c for loop in sets for c in loop})
    parent = {c: c for c in cards}

    def find(c: str) -> str:
        while parent[c] != c:
            c = parent[c]
        return c

    for loop in sets:
        for a in loop:
            for b in cards:
                if b not in loop and frozenset(loop - {a} | {b}) in sets:
                    parent[find(a)] = find(b)
    groups: dict[str, set[str]] = {}
    for c in cards:
        groups.setdefault(find(c), set()).add(c)
    return list(groups.values())


def deck_paths(cards: Sequence[Mapping[str, Any]]) -> list[Path]:
    """`cards`: the main deck, one entry per physical card (`deck_profile.main_deck`)."""
    from .effect_graph.loops import find_loops

    library = [c for c in cards if not c.get("isCommander")]
    size = len(library)
    copies = Counter(str(c.get("name")) for c in cards)
    by_name = {str(c.get("name")): c for c in cards}
    spells = [c for c in by_name.values() if not is_land(c)]
    tutors = Counter(_tutor_target(c) for c in library)
    paths: list[Path] = []

    creatures = [c for c in spells if "Creature" in _front(c.get("typeLine"))]
    fighters = [str(c["name"]) for c in creatures
                if (cheapest_cost(c) <= CHEAT_ABOVE and _power(c) >= MIN_THREAT_POWER) or c.get("isCommander")]
    if fighters:
        threat = _role("threats", fighters, copies, ("removal", "counter", "discard", "nameCard"))
        creature_tutors = sum(1 for c in library if _tutor_target(c) == "any" and "Creature" in str(
            [n.get("value") for n in _walk(_rules(c)) if n.get("kind") == "cardTypeContains"]))
        paths.append(Path("combat", "combat", (threat,), creature_tutors, size))
    enablers = [str(c["name"]) for c in spells if _reanimates(c)]
    targets = [str(c["name"]) for c in creatures if cheapest_cost(c) > CHEAT_ABOVE]
    if enablers and targets:
        paths.append(Path("reanimation", "reanimation", (
            _role("reanimation spells", enablers, copies, ("counter", "discard", "nameCard")),
            _role("big creatures", targets, copies, ("graveyardHate", "removal", "nameCard")),
        ), tutors["graveyard"] + tutors["any"], size))
    definitions = {name: dict(c) for name, c in by_name.items() if not is_land(c)}
    loops = [tuple(sorted(set(loop.cards()))) for loop in find_loops(definitions, {n: copies[n] for n in definitions})]
    if loops:
        roles = []
        for group in sorted(_substitution_roles(loops), key=lambda g: sorted(g)):
            first = by_name[sorted(group)[0]]
            answers = _creature_answers(first) if "Creature" in _front(first.get("typeLine")) else frozenset(
                {"counter", "discard", "nameCard"})
            roles.append(_role(" / ".join(sorted(group)), group, copies, answers))
        paths.append(Path("combo", "combo: " + " + ".join(r.label for r in roles), tuple(roles), tutors["any"], size))
    # a graph line inside a path already read (a loop's line split by substitute) adds nothing
    seen = [frozenset(c for r in p.roles for c in r.cards) for p in paths if p.kind != "combat"]
    for path in graph_paths(cards, copies, by_name, tutors["any"], size):
        key = frozenset(c for r in path.roles for c in r.cards)
        if not any(key <= other for other in seen):
            seen.append(key)
            paths.append(path)
    for c in spells:
        if "winGame" in _kinds(_rules(c)) and not loops:
            role = _role(str(c["name"]), [str(c["name"])], copies, ("counter", "discard", "nameCard"))
            paths.append(Path("altWin", f"alternative win: {c['name']}", (role,), tutors["any"], size, LATE_TURN))
    return paths


LAND_ANSWERS = ("landDestruction", "abilityCounter", "nameCard")
SPELL_ANSWERS = ("counter", "discard", "nameCard")
GRAPH_SAMPLES = 600
"""Shuffles behind each graph line's curve in `graph_paths`: enough to rank, cheap per deck."""


def graph_paths(cards: Sequence[Mapping[str, Any]], copies: Mapping[str, int], by_name: Mapping[str, Mapping[str, Any]],
                tutors: int, size: int) -> list[Path]:
    """Win paths read from the effect graph's line search: each fast kill line becomes a path (a
    "giantThreat" for a clock that needs two pieces or more, Karn + Dreadnought, by turn 6), its
    pieces become roles (alternatives pooled), the answers by what each piece is (land, creature,
    spell) and its turn the line's typical kill turn. No card names: the line search reads the IR."""
    from .effect_graph import build_effect_graph
    from .effect_graph.lethal import line_lethal, threat_of
    from .effect_graph.lines import line_dict, run_lines

    graph = build_effect_graph(list(cards))
    search, found, _ = run_lines(graph, "me", definitions=list(cards), samples=GRAPH_SAMPLES,
                                  # one creature from hand is the combat path, a reanimation the reanimation path
                                  skip_families=("hardCast", "reanimation"))
    out: list[Path] = []
    for i, found_line in enumerate(found):
        lethal = line_lethal(search, found_line, threat_of(search, found_line, i))
        line = line_dict(found_line, search.deck, i + 1, lethal)
        typical = lethal.get("typicalTurn")
        giant = lethal.get("kind") == "clock" and len(line.get("pieces") or ()) >= 2 \
            and typical is not None and typical <= LATE_TURN
        if not line.get("pieces") or not (lethal.get("kind") == "kill" or giant):
            continue
        roles = []
        for piece in line["pieces"]:
            names = [a["card"] for a in piece.get("alternatives", []) if a.get("card") in by_name]
            if not names:
                continue
            first = by_name[names[0]]
            if piece.get("land"):
                answers: Iterable[str] = LAND_ANSWERS
            elif "Creature" in _front(first.get("typeLine")):
                answers = _creature_answers(first)
            else:
                answers = SPELL_ANSWERS
            roles.append(_role(" / ".join(names), names, copies, answers))
        if roles:
            turn = int(lethal.get("typicalTurn") or LATE_TURN)
            kind, words = ("giantThreat", "assembled threat: ") if giant else ("combo", "combo: ")
            out.append(Path(kind, words + " + ".join(r.label for r in roles), tuple(roles), tutors, size,
                            min(turn, LATE_TURN)))
    out += army_paths(search, copies, tutors, size)
    return out


ARMY_SAMPLES = 600


def army_paths(search: Any, copies: Mapping[str, int], tutors: int, size: int) -> list[Path]:
    """The land-names payoff as a win path: its tokens attack, measured by the land play-out
    (`sequences.army_kill_turns`). Roles: the payoff (land answers) and the accelerators (spell
    answers) that make it come before turn 7."""
    from .effect_graph import sequences as sq

    found = sq.roles(search)
    if not found["payoff"] or not found["accelerators"] or sq.payoff_token_power(search) <= 0:
        return []
    win = tuple(sq.curve(sq.army_kill_turns(search, sq.shuffles(search, ARMY_SAMPLES)), 10))
    roles = (_role(" / ".join(found["payoff"]), found["payoff"], copies, LAND_ANSWERS),
             _role(" / ".join(found["accelerators"]), found["accelerators"], copies, SPELL_ANSWERS))
    by = ", ".join(f"turn {t} {round(100 * win[t - 1])}%" for t in (6, 8, 10))
    return [Path("army", f"army: {roles[0].label} tokens, 20 damage by {by}", roles, tutors, size, LATE_TURN, win)]


# -- fragility --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Hit:
    how: str
    """An answer kind of `ANSWERS`, or "nameCard" for a named card."""
    target: str
    """The role or card the hit lands on (the worst one for the path)."""
    before: float
    after: float

    @property
    def cut(self) -> float:
        return self.before - self.after

    @property
    def residual(self) -> float:
        return self.after / self.before if self.before else 1.0


def after_answer(path: Path, kinds: Iterable[str], answers: int = 1, turn: int | None = None) -> Hit:
    """The path after `answers` answers of `kinds`, each hitting the role that hurts most."""
    kinds = set(kinds)
    before = path.p(turn)
    current, target = path, "nothing it can hit"
    for _ in range(answers):
        options = [replace(current, roles=tuple(replace(r, need=r.need + 1) if j == i else r
                                                for j, r in enumerate(current.roles)))
                   for i, role in enumerate(current.roles) if role.answers & kinds]
        if not options:
            break
        current = min(options, key=lambda p: p.p(turn))
        target = next(r.label for r, o in zip(current.roles, path.roles, strict=True) if r.need != o.need)
    return Hit(",".join(sorted(kinds)), target, before, current.p(turn))


def after_lock(path: Path, mana_values: Mapping[str, int], value: int, turn: int | None = None) -> Hit:
    """The path when no spell of mana value `value` resolves (Chalice of the Void on `value`): those
    cards stay in the deck but are dead."""
    before = path.p(turn)
    roles = tuple(replace(r, cards=tuple((c, k) for c, k in r.cards if mana_values.get(c) != value))
                  for r in path.roles)
    dead = sum(k for r in path.roles for c, k in r.cards if mana_values.get(c) == value)
    after = replace(path, roles=roles).p(turn) if dead else before
    return Hit("manaValueLock", f"mana value {value}", before, after)


def without_card(path: Path, name: str, turn: int | None = None) -> float:
    """P(path) if every copy of `name` were another card (the deck keeps its size)."""
    roles = tuple(replace(r, cards=tuple((c, k) for c, k in r.cards if c != name)) for r in path.roles)
    return replace(path, roles=roles).p(turn)


def after_naming(path: Path, turn: int | None = None) -> Hit:
    """The path after every copy of its most damaging card leaves the deck."""
    before = path.p(turn)
    best = Hit("nameCard", "nothing", before, before)
    for i, role in enumerate(path.roles):
        for name, n in role.cards:
            left = tuple((c, k) for c, k in role.cards if c != name)
            roles = tuple(replace(r, cards=left) if j == i else r for j, r in enumerate(path.roles))
            after = replace(path, roles=roles, size=path.size - n).p(turn)
            if after < best.after:
                best = Hit("nameCard", name, before, after)
    return best


@dataclass
class Dependency:
    path: Path
    p: float
    one_answer: Hit
    named: Hit

    @property
    def fragility(self) -> float:
        """Share of the path's chance one answer of any kind removes."""
        return 1 - self.one_answer.residual

    def sentence(self) -> str:
        roles = "; ".join(r.words() for r in self.path.roles)
        tutors = f", plus {self.path.tutors} tutors" if self.path.tutors else ""
        word = "fragile" if self.fragility >= 0.4 else "sturdy" if self.fragility < 0.2 else "exposed"
        return (f"{self.path.label} ({roles}{tutors}) is assembled by turn {self.path.turn} in {round(100 * self.p)}% of games. "
                f"One answer on {self.one_answer.target} leaves {round(100 * self.one_answer.after)}% "
                f"(fragility {self.fragility:.2f}, {word}); naming {self.named.target} leaves "
                f"{round(100 * self.named.after)}%.")


def dependency_profile(cards: Sequence[Mapping[str, Any]]) -> list[Dependency]:
    return [Dependency(p, p.p(), after_answer(p, ANSWERS), after_naming(p)) for p in deck_paths(cards)]
