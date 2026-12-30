import { describe, expect, test } from "vitest";
import {
  candidateTargetIds,
  castingPaymentPresentations,
  confirmPlanStep,
  selectPlanTarget,
  tableChoiceCardIds,
  targetPlanFromAction,
  targetPlanStep,
  type TargetPlan,
  type TargetPrompts,
} from "./pixiInteraction";

/** Actions as the Engine sends them: each object is a target `cost:n`, and the whole set is mirrored under `cost`. */
const paying = (cost: string, kind: "permanent" | "card", sets: string[][]) => sets.map((ids, index) => ({
  id: `action:${index}`,
  kind: "activateAbility",
  cardInstanceId: "source",
  label: "Activate Heritage Druid (tap 3 Elves): Add {G}{G}{G}",
  decisions: { abilityRuleIndex: 0, [cost]: ids.map((instanceId) => ({ [kind]: { instanceId } })) },
  targets: Object.fromEntries(ids.map((instanceId, slot) => [`${cost}:${slot}`, { [kind]: { instanceId } }])),
}));
const click = (plan: TargetPlan, id: string) => selectPlanTarget(plan, [id])!.plan!;
const planOf = (actions: object[], isObject?: (id: string) => boolean, prompts?: TargetPrompts) => {
  const presentations = castingPaymentPresentations(actions, isObject);
  expect(presentations).toHaveLength(1);
  return targetPlanFromAction(presentations[0], undefined, prompts)!;
};

describe("objects chosen on the table", () => {
  const elves = paying("activationCostTap0", "permanent", [["a", "b", "c"], ["a", "b", "d"], ["a", "c", "d"], ["b", "c", "d"]]);

  test("Heritage Druid: three Elves clicked in any order, one put back, then confirmed", () => {
    const start = planOf(elves, undefined, { "action:0": { "activationCostTap0:0": "To pay the cost: tap 3 Elves you control" } });
    expect(start.prompt).toContain("tap 3 Elves you control");
    expect([...candidateTargetIds(start)].sort()).toEqual(["a", "b", "c", "d"]);
    let plan = click(click(start, "d"), "c");
    expect(targetPlanStep(plan)).toMatchObject({ complete: false, minimum: 3, maximum: 3 });
    expect(confirmPlanStep(plan)).toBeNull();
    plan = click(plan, "c");
    expect(plan.chosen).toEqual(["d"]);
    plan = click(click(plan, "b"), "a");
    expect(targetPlanStep(plan)).toMatchObject({ complete: true, legal: [] });
    // The set is whole: another Elf no longer fits.
    expect(selectPlanTarget(plan, ["c"])).toBeNull();
    expect(confirmPlanStep(plan)).toEqual({ actionId: "action:1" });
  });

  test("discarding two cards of the hand works the same", () => {
    const plan = planOf(paying("additionalCostCard", "card", [["x", "y"], ["x", "z"], ["y", "z"]]));
    expect(confirmPlanStep(click(click(plan, "z"), "x"))).toEqual({ actionId: "action:1" });
  });

  test("crew: any number of creatures the Engine accepts, held as plain ids", () => {
    const crew = [["a"], ["b"], ["a", "b"]].map((ids, index) => ({
      id: `crew:${index}`, kind: "activateAbility", cardInstanceId: "copter", label: "Activate Smuggler's Copter",
      decisions: { abilityRuleIndex: 2, activationCostTapPower0: ids },
    }));
    const plan = click(planOf(crew, (id) => ["a", "b"].includes(id)), "b");
    expect(targetPlanStep(plan)).toMatchObject({ complete: true, legal: ["a"], minimum: 1, maximum: 2 });
    expect(confirmPlanStep(plan)).toEqual({ actionId: "crew:1" });
    // Strings that are not objects on the table (modes) stay separate buttons.
    const modes = [["mode1"], ["mode2"]].map((chosenModes, index) => ({ id: `m:${index}`, kind: "castSpell", cardInstanceId: "charm", decisions: { chosenModes } }));
    expect(castingPaymentPresentations(modes, () => false)).toEqual(modes);
  });

  test("up to two targets: none, one or two", () => {
    const cast = (ids: string[], index: number) => ({
      id: `cast:${index}`, kind: "castSpell", cardInstanceId: "twist", label: "Cast Twist from hand",
      decisions: { castSourceZone: "hand", targetPermanent: ids.map((instanceId) => ({ permanent: { instanceId } })) },
      ...(ids.length === 1 ? { targetOrder: ["targetPermanent"], targets: { targetPermanent: { permanent: { instanceId: ids[0] } } } } : {}),
      ...(ids.length === 2 ? { targetOrder: ["targetPermanent:0", "targetPermanent:1"], targets: Object.fromEntries(ids.map((instanceId, slot) => [`targetPermanent:${slot}`, { permanent: { instanceId } }])) } : {}),
    });
    const plan = planOf([[], ["a"], ["b"], ["a", "b"]].map(cast));
    expect(confirmPlanStep(plan)).toEqual({ actionId: "cast:0" });
    expect(confirmPlanStep(click(plan, "b"))).toEqual({ actionId: "cast:2" });
    expect(confirmPlanStep(click(click(plan, "b"), "a"))).toEqual({ actionId: "cast:3" });
  });

  test("a cost of two objects, then a target", () => {
    const actions = [["a", "b"], ["a", "c"], ["b", "c"]].flatMap((ids, set) => ["bear", "wolf"].map((target) => ({
      id: `${set}:${target}`, kind: "castSpell", cardInstanceId: "spell", label: "Cast",
      decisions: { cost: ids.map((instanceId) => ({ permanent: { instanceId } })), targetPermanent: [{ permanent: { instanceId: target } }] },
      targetOrder: ["cost:0", "cost:1", "targetPermanent"],
      targets: { ...Object.fromEntries(ids.map((instanceId, slot) => [`cost:${slot}`, { permanent: { instanceId } }])), targetPermanent: { permanent: { instanceId: target } } },
    })));
    const plan = planOf(actions);
    expect(plan.keys).toEqual(["cost", "targetPermanent"]);
    const target = confirmPlanStep(click(click(plan, "c"), "a"))!.plan!;
    expect([...candidateTargetIds(target)]).toEqual(["bear", "wolf"]);
    expect(selectPlanTarget(target, ["wolf"])).toEqual({ actionId: "1:wolf" });
  });

  test("graveyard and exile cards are chosen in their own pile, a hidden library is not", () => {
    const projection = { players: [{ zones: { exile: { cards: [{ id: "exiled" }] }, graveyard: { cards: [{ id: "dead" }] }, library: { cards: [{ id: "secret" }] } } }] };
    expect(tableChoiceCardIds(projection, true)).toEqual(new Set(["dead", "exiled"]));
    expect(tableChoiceCardIds(projection)).toEqual(new Set());
  });
});
