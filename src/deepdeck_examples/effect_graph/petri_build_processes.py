"""Net builder: the passes of a process that may start over, after its first one (`repeated_process`).

The first pass is in the effect itself (`petri_build_effects`). Then `againReq:` waits, before anyone acts:

- `again:...:all`: a card that gives every card of a library one more colour is on the battlefield, and every card of
  that library then passes the test: the process goes on until the library is empty. Certain, one move.
- `again:...:yes` and `again:...:no`: otherwise it depends on the cards milled. `turn_tree` reads them in the order of
  the library it plays; a chance node weighs both by the library left, a proof answers both.
"""

from __future__ import annotations

from .petri_build_graveyard_casts import GraveyardCastsBuilder
from .petri_net import ORDER, Expr, Guard, Least, Transition, const, tokens
from .petri_zones import PRIORITY_MOVES
from .repeated_process import Process, colours_every_card, processes, read_process


class ProcessesBuilder(GraveyardCastsBuilder):
    """The passes of a process after its first one."""

    def repeated_processes(self) -> None:
        """Each move that does a first pass asks for the next one (`againReq:side:card:ability:library`). Run once every
        variant of the moves is built, before the library's cards are named (`milled_names`)."""
        waits: list[Guard] = []
        for side in self.net.players:
            for name, definition in sorted(self.definitions[side].items()):
                for index, whole in processes(definition):
                    process = read_process(whole)
                    if process is None:
                        continue  # (reported where the effect is read, `petri_build_effects`)
                    for q in self.net.players:
                        first = [t for t in self.net.transitions.values() if t.side == side and t.card == name
                                 and t.provenance.get("ability") == index and any(p == f"lib:{q}" for p, _ in t.inputs)
                                 and any(p == f"gy:{q}" for p, _ in t.outputs)]
                        if not first:
                            continue
                        request = self.net.place(f"againReq:{side}:{name}:{index}:{q}", "rule", side)
                        for t in first:
                            t.outputs.append((request, const(1)))
                        waits.append(Guard(request, "<=", const(0), ORDER))
                        self._passes(side, name, index, q, process, request)
        for t in self.net.transitions.values() if waits else ():
            if t.kind == "pass" or t.kind in PRIORITY_MOVES and t.side is not None:
                t.guards.extend(waits)

    def _traits(self, process: Process, q: str) -> dict[str, tuple[str, ...]]:
        from .cast_profile import card_colors

        out = {}
        for card, definition in self.definitions[q].items():
            if process.where and not self._matches(definition, process.where):
                continue
            if process.trait == "colors":
                out[card] = tuple(sorted(card_colors(definition)))
            elif process.trait == "cardTypes":
                line = str(definition.get("typeLine") or "").split("—")[0]
                out[card] = tuple(w for w in line.split() if w not in {"Basic", "Legendary", "Snow", "World"})
            else:
                out[card] = ("accepted",)
        return out

    def _passes(self, side: str, name: str, index: int, q: str, process: Process, request: str) -> None:
        library, base = f"lib:{q}", request.replace("againReq:", "again:", 1)
        traits = self._traits(process, q)
        again = {"request": request, "of": q, "count": process.count, "common": process.common, "traits": traits}
        some = Guard(request, ">=", const(1))
        self.net.add(Transition(
            f"{base}:empty", "clear", side, name, f"{q} has no card left to mill ({name})", urgent=True,
            inputs=[(request, tokens(request))], guards=[some, Guard(library, "<=", const(0))], provenance={"card": name}))
        # what a pass does besides the mill, and what a pass that passed the test adds
        self._only_path = f"rules[{index}].effects"
        try:
            _, outputs, picks = self.effect_arcs(side, name, index)
        finally:
            self._only_path = None
        zones = {f"{zone}:{p}" for p in self.net.players for zone in ("lib", "libOut", "gy", "libSeen")}  # (the mill, whoever it aims at)
        extra: list[tuple[str, Expr]] = [(p, w) for p, w in outputs if p not in zones]
        for effect in process.then:
            count = effect.get("count") or {}
            if effect.get("kind") == "putCounters" and effect.get("counter") == "loyalty" and \
                    effect.get("permanent") == {"kind": "self"} and count.get("kind") == "integer":
                extra.append((self.net.place(f"loyalty:{side}:{name}", "counter", side), const(float(count["value"]))))
            else:
                self.net.unclassified[f"repeatProcess:then:{effect.get('kind')}"] += 1
        if picks:
            self.net.unclassified["repeatProcess:choice"] += 1
        # every card shares the colour given to all: only a card the test leaves out could stop it
        whole = [(owner, source) for owner, source, rule in self.statics if colours_every_card(rule)] \
            if process.trait == "colors" and process.common <= process.count and not extra and len(traits) == len(self.definitions[q]) else []
        everything = tokens(library)
        named = [p for p in sorted(self.net.places) if p.startswith(f"{library}:")]
        for owner, source in dict.fromkeys(whole):
            self.net.add(Transition(
                f"{base}:all:{owner}:{source}", "clear", side, name, f"{name} mills the whole library of {q}: every card shares a colour",
                urgent=True, inputs=[(request, const(1)), (library, everything), *((p, tokens(p)) for p in named)],
                guards=[some, self._presence_guard(owner, source, True)],
                outputs=[(f"libOut:{q}", everything), (f"gy:{q}", everything),
                         *((self.net.place(f"gy:{p[4:]}", "card", q), tokens(p)) for p in named)],
                provenance={"card": name, "path": f"rules[{index}]"}))
        free = [self._presence_guard(owner, source, False) for owner, source in dict.fromkeys(whole)]
        milled = Least(const(float(process.count)), tokens(library))
        prov = {"card": name, "path": f"rules[{index}]", "again": again}
        self.net.add(Transition(
            f"{base}:no", "draw", side, name, f"{name}: the process stops", inputs=[(request, const(1))], guards=list(free),
            provenance={**prov, "passes": False}))
        self.net.add(Transition(
            f"{base}:yes", "draw", side, name, f"{name}: the process starts over", inputs=[(library, milled)],
            reads=[(request, const(1)), (library, const(1))], guards=list(free),
            outputs=[(f"libOut:{q}", milled), (f"gy:{q}", milled), *extra], provenance={**prov, "passes": True}))
