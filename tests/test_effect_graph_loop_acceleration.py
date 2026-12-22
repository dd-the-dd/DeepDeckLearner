"""Loop acceleration in the proof search (`AndOrSearch.accelerate`): a pumping cycle of my moves
is played K times for real as one loop step, the opponent's only reply at each window being the
pass. Hand-built nets: `crank` adds one to a counter, `finish` wins once the counter reaches the
goal."""

from __future__ import annotations

from deepdeck_examples.effect_graph.adversarial import (
    LOOP,
    LOOP_K_MAX,
    AndOrSearch,
    Node,
    loop_body,
    loop_id,
)
from deepdeck_examples.effect_graph.petri import (
    Guard,
    PetriNet,
    Transition,
    add_control_net,
    const,
    initial_marking,
    instant_window,
    rules_net,
)
from deepdeck_examples.effect_graph.relaxed import Relaxation
from deepdeck_examples.effect_graph.search import Step, marking_key

BODY = ((Step("crank"),),)


def _net(goal: float = 50, *, cap: float | None = None, reply: bool = False, setup: bool = False,
         spinner: bool = False) -> PetriNet:
    """`crank` (no cost, at instant speed) adds one to `count:me` and `used:me`; `finish` deals the opponent's 20
    life once `count:me` reaches `goal`. `cap`: `crank` only while `used:me` is at most it.
    `reply`: the opponent has an instant ability they may use at every window. `setup`: `finish`
    also needs two permanents, each put out by a move of its own. `spinner`: `spin` adds one to
    `count:me` too, while I have a Spinner."""
    net = rules_net(("me", "you"))
    guards = [] if cap is None else [Guard("used:me", "<=", const(cap))]
    # at instant speed: never in a step where nobody gets priority (there they could not answer)
    net.add(Transition("crank", "activate", "me", card="Crank", label="crank", guards=guards,
                       reads=[(instant_window("me"), const(1))], outputs=[("count:me", const(1)), ("used:me", const(1))]))
    reads = [("bf:me:A", const(1)), ("bf:me:B", const(1))] if setup else []
    net.add(Transition("finish", "activate", "me", card="Finish", label="finish", reads=reads,
                       guards=[Guard("count:me", ">=", const(goal))], outputs=[("lifeLost:you", const(20))]))
    if spinner:
        net.add(Transition("spin", "activate", "me", card="Spinner", label="spin",
                           reads=[(instant_window("me"), const(1)), ("bf:me:Spinner", const(1))],
                           outputs=[("count:me", const(1))]))
    if setup:
        for name in ("A", "B"):
            net.add(Transition(f"ready:{name}", "activate", "me", card=name, label=f"ready {name}",
                               inputs=[(f"hand:me:{name}", const(1))], outputs=[(f"bf:me:{name}", const(1))]))
    if reply:
        net.add(Transition("zap", "activate", "you", card="Zap", label="zap",
                           reads=[(instant_window("you"), const(1)), ("bf:you:Zapper", const(1))],
                           outputs=[("charge:you", const(1))]))
    add_control_net(net)
    return net


def _drain_net(*, watched: bool = False) -> PetriNet:
    """`drain` (no cost, at instant speed) makes the opponent lose one life. `watched`: a move of
    theirs reads the life they lost (a guard on it)."""
    net = rules_net(("me", "you"))
    net.add(Transition("drain", "activate", "me", card="Drain", label="drain",
                       reads=[(instant_window("me"), const(1))], outputs=[("lifeLost:you", const(1))]))
    if watched:
        net.add(Transition("rally", "activate", "you", card="Rally", label="rally",
                           reads=[(instant_window("you"), const(1)), ("bf:you:Rally", const(1))],
                           guards=[Guard("lifeLost:you", ">=", const(100))], outputs=[("charge:you", const(1))]))
    add_control_net(net)
    return net


def _start(net: PetriNet) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    if "zap" in net.transitions:
        marking["bf:you:Zapper"] = 1
    if "ready:A" in net.transitions:
        marking.update({"hand:me:A": 1, "hand:me:B": 1})
    return marking


def _search(net: PetriNet) -> AndOrSearch:
    search = AndOrSearch(net, "me")
    search.accelerate = True
    return search


def _play(net: PetriNet, marking: dict[str, float], *moves: str) -> dict[str, float]:
    for move in moves:
        marking = net.settle(net.fire(marking, move))
    return marking


def _loop_steps(search: AndOrSearch) -> list[tuple[Step, Node]]:
    """Every loop step of the tree, with the node it leads to."""
    return [(steps[0], child) for node in search._table.values() for steps, child in node.children or []
            if steps and steps[0].transition.startswith(LOOP)]


def _proof_moves(search: AndOrSearch, root: Node) -> list[tuple[tuple[Step, ...], Node]]:
    """My proven moves along the line where the opponent passes."""
    out: list[tuple[tuple[Step, ...], Node]] = []
    node = root
    for _ in range(50):
        if node.children is None or node.terminal is not None:
            break
        if node.mine:
            pick = search.proven_move(node)
            assert pick is not None
            out.append(pick)
            node = pick[1]
        else:
            node = node.children[0][1]
    return out


def test_a_loop_id_spells_its_body() -> None:
    body = ((Step("tap:me:L"), Step("put:me:L")), (Step("hit", 3),))
    assert loop_id(body).startswith(LOOP) and loop_body(loop_id(body)) == body
    assert loop_body(loop_id(BODY)) == BODY


def test_a_pump_is_played_as_one_loop_step_into_a_proof() -> None:
    net = _net(goal=50)
    marking = _start(net)
    off = AndOrSearch(net, "me")
    assert not off.accelerate and off.loop_k_max == LOOP_K_MAX
    assert off.prove(marking, max_nodes=60, max_seconds=60).status == "budget"  # 50 cranks: too deep

    search = _search(net)
    result = search.prove(marking, max_nodes=60, max_seconds=60)
    assert result.status == "proven" and result.verified is True
    assert loop_id(BODY) in search._pumps
    loops = [(steps, child) for steps, child in _proof_moves(search, result.root)
             if steps[0].transition.startswith(LOOP)]
    assert len(loops) == 1
    steps, child = loops[0]
    assert loop_body(steps[0].transition) == BODY
    assert child.marking.get("count:me") == 50  # the smallest K that wins: no iteration more
    assert len(result.line) < 10 and "crank" in search._label(steps)


def test_no_loop_step_comes_before_a_draw_that_waits() -> None:
    net = _net(goal=50)
    net.add(Transition("draw", "draw", "me", inputs=[("drawReq:me", const(1)), ("lib:me", const(1))],
                       outputs=[("hand:me", const(1))]))
    marking = {**_start(net), "lib:me": 9.0}
    assert _search(net)._macro(marking, loop_id(BODY), BODY, True, 2) is not None
    waiting = {**marking, "drawReq:me": 1.0}
    assert _search(net)._macro(waiting, loop_id(BODY), BODY, True, 2) is None
    assert _search(net)._macro(net.fire(waiting, "draw"), loop_id(BODY), BODY, True, 2) is not None


def test_no_loop_while_the_opponent_has_a_reply_at_a_window() -> None:
    net = _net(goal=50, reply=True)
    marking = _start(net)
    search = _search(net)
    after = _play(net, marking, "crank")
    end, done, _ = search._unroll(after, BODY, 5, True)
    assert done == 0 and marking_key(end) == marking_key(after)
    assert search._macro(after, loop_id(BODY), BODY, True) is None
    search.prove(marking, max_nodes=200, max_seconds=60)
    assert search._pumps  # the cycle was seen on the path where they passed ...
    assert not _loop_steps(search)  # ... but never played while they may answer


def test_an_upper_bound_guard_caps_the_iterations() -> None:
    net = _net(goal=50, cap=6)
    search = _search(net)
    after = _play(net, _start(net), "crank")  # used once: five more uses, then the sixth at 6
    once = _play(net, after, "crank")
    assert search._ray_cap(after, once, BODY) == 6
    end, done, _ = search._unroll(after, BODY, 50, True)
    assert done == 6 and end["used:me"] == 7 and end["count:me"] == 7
    made = search._macro(after, loop_id(BODY), BODY, True, 50)
    assert made is not None and made[0][0].times == 6

    reachable = _net(goal=5, cap=6)
    search = _search(reachable)
    assert search.prove(_start(reachable), max_nodes=200, max_seconds=60).status == "proven"

    beyond = _net(goal=9, cap=6)  # the guard stops the counter at 7
    search = _search(beyond)
    assert search.prove(_start(beyond), max_nodes=400, max_seconds=60).status != "proven"
    assert all(child.marking.get("count:me", 0.0) <= 7 for _, child in _loop_steps(search))


def test_one_position_reached_by_two_move_orders_gets_the_same_loop_child() -> None:
    net = _net(goal=50, setup=True)
    search = _search(net)
    search._pumps[loop_id(BODY)] = BODY
    start = _start(net)
    one = _play(net, start, "ready:A", "ready:B")
    two = _play(net, start, "ready:B", "ready:A")
    assert marking_key(one) == marking_key(two)
    first = search._loop_children(Node(one, mine=True), (), True)
    second = search._loop_children(Node(two, mine=True), (), True)
    assert len(first) == len(second) == 1
    assert first[0][0] == second[0][0] and first[0][0][0].times == 50
    assert search._key(first[0][1]) == search._key(second[0][1])


def test_no_loop_step_goes_past_the_cap() -> None:
    net = _net(goal=50)
    marking = _start(net)
    search = _search(net)
    search.loop_k_max = 16
    result = search.prove(marking, max_nodes=200, max_seconds=60)
    ks = [step.times for step, _ in _loop_steps(search)]
    assert ks and max(ks) == 16  # the first loop wanted 49: capped
    assert result.status == "proven"  # several loop steps in a row, none past the cap
    after = _play(net, marking, "crank")
    made = search._macro(after, loop_id(BODY), BODY, True, 100)
    assert made is not None and made[0][0].times == 16


def test_a_learned_pump_costs_the_relaxed_plan_one_action() -> None:
    net = _net(goal=50)
    marking = _start(net)
    relaxed = Relaxation(net, "me")
    before = relaxed.evaluate(marking)
    assert before.plan.get("crank") == 50  # each iteration an action
    relaxed.set_pumps([(loop_id(BODY), ["crank"], ["count:me", "used:me"])])
    after = relaxed.evaluate(marking)
    assert after.plan.get(loop_id(BODY)) == 1 and "crank" not in after.plan
    assert after.h == before.h - 50 + 1  # the pump is one action, the rest of the plan is kept
    assert relaxed.pump_bodies == {loop_id(BODY): ("crank",)}
    plain = relaxed.evaluate(marking, omega=False)  # without the pumps: the old value
    assert plain.h == before.h and plain.plan == before.plan
    # a pump whose body cannot run from here (no Spinner) changes nothing
    spun = _net(goal=50, spinner=True)
    relaxed = Relaxation(spun, "me")
    relaxed.set_pumps([("loop:spin", ["spin"], ["count:me"])])
    assert relaxed.evaluate(marking).h == relaxed.evaluate(marking, omega=False).h == before.h
    assert relaxed.evaluate({**marking, "bf:me:Spinner": 1}).h == after.h

    search = _search(net)
    old = search.h(marking).h
    assert old == before.h
    search._pumps[loop_id(BODY)] = BODY
    search._growth[loop_id(BODY)] = ("count:me", "used:me")
    search._teach()  # the cached h is dropped
    assert search.h(marking).h == after.h and search.h(marking, plain=True).h == old


def test_a_drain_loop_on_their_life_lost_is_accelerated() -> None:
    net = _drain_net()
    marking = initial_marking(net, active="me", step="main1", life=60)
    once = _play(net, marking, "drain")
    search = _search(net)
    assert search._pump_delta(marking, once) == {"lifeLost:you": 1.0}  # their counter, read by no move of theirs
    assert AndOrSearch(net, "me").prove(marking, max_nodes=60, max_seconds=60).status == "budget"

    result = search.prove(marking, max_nodes=60, max_seconds=60)
    assert result.status == "proven" and result.verified is True
    assert search._growth[loop_id(((Step("drain"),),))] == ("lifeLost:you",)
    loops = [(steps[0], child) for steps, child in _proof_moves(search, result.root)
             if steps[0].transition.startswith(LOOP)]
    assert len(loops) == 1 and loops[0][1].marking.get("lifeLost:you") == 59  # the last drain wins
    assert len(result.line) < 10

    watched = _drain_net(watched=True)  # a move of theirs reads it: no pump
    start = initial_marking(watched, active="me", step="main1", life=60)
    assert _search(watched)._pump_delta(start, _play(watched, start, "drain")) is None


def test_a_loop_budget_survives_pickling() -> None:
    """The portfolio workers receive the budget through a pipe (compiled, it is a frozen native class)."""
    import pickle

    from deepdeck_examples.effect_graph.adversarial import LoopBudget

    budget = LoopBudget(window=7, decisions=40, shortcut=1000, unoffered=frozenset({"loop:x"}))
    assert pickle.loads(pickle.dumps(budget)) == budget
