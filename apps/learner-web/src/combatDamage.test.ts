import { describe, expect, it } from "vitest";
import {
  adjustBlocker,
  combatDamageChoice,
  confirmDamagePlan,
  emptyDamagePlan,
  leftoverRecipient,
  planActionId,
  toggleBlocker,
} from "./combatDamage";

const creature = (id: string, name: string, toughness: number, extra: Record<string, unknown> = {}) => ({
  id,
  name,
  currentToughness: toughness,
  toughness: String(toughness),
  state: { damageMarked: 0 },
  ...extra,
});

function prompt(recipient: string, total: number, keywords: string[] = []) {
  return {
    actions: Array.from({ length: total + 1 }, (_, amount) => ({
      id: `combatDamage:atk:${recipient}:${amount}`,
      kind: "assignCombatDamage",
      cardInstanceId: "atk",
      playerId: "me",
      decisions: { combatDamageRecipient: recipient, combatDamageAmount: amount },
    })),
    combat: { blockers: [{ attackerId: "atk", blockerId: "b1" }, { attackerId: "atk", blockerId: "b2" }, { attackerId: "atk", blockerId: "b3" }] },
    players: [
      { key: "me", battlefield: { creatures: [creature("atk", "Tarmogoyf", 5, { keywords })] } },
      { key: "ai", battlefield: { creatures: [creature("b1", "Elf", 1), creature("b2", "Bear", 2), creature("b3", "Wall", 4)] } },
    ],
  };
}

describe("combat damage among blockers", () => {
  it("reads the attacker, its blockers in engine order, and the damage to place", () => {
    const choice = combatDamageChoice(prompt("b1", 5))!;
    expect(choice.attackerName).toBe("Tarmogoyf");
    expect(choice.total).toBe(5);
    expect(choice.blockers.map((blocker) => [blocker.id, blocker.lethal])).toEqual([["b1", 1], ["b2", 2], ["b3", 4]]);
  });

  it("ignores decisions that are not damage assignments", () => {
    expect(combatDamageChoice({ actions: [{ kind: "castSpell", id: "x" }] })).toBeNull();
  });

  it("gives lethal damage on a click, capped by what is left, and clears on a second click", () => {
    const choice = combatDamageChoice(prompt("b1", 5))!;
    let plan = toggleBlocker(emptyDamagePlan(choice), choice, "b3");
    expect(plan.amounts).toEqual({ b3: 4 });
    plan = toggleBlocker(plan, choice, "b2");
    expect(plan.amounts).toEqual({ b3: 4, b2: 1 });
    plan = toggleBlocker(plan, choice, "b3");
    expect(plan.amounts).toEqual({ b2: 1 });
  });

  it("counts 1 as lethal against deathtouch", () => {
    const choice = combatDamageChoice(prompt("b1", 5, ["deathtouch"]))!;
    expect(choice.blockers.map((blocker) => blocker.lethal)).toEqual([1, 1, 1]);
  });

  it("adjusts with + and - without going past the damage left or below zero", () => {
    const choice = combatDamageChoice(prompt("b1", 5))!;
    let plan = toggleBlocker(emptyDamagePlan(choice), choice, "b3");
    plan = adjustBlocker(plan, "b3", 1);
    expect(plan.amounts.b3).toBe(5);
    expect(adjustBlocker(plan, "b3", 1)).toBe(plan);
    plan = adjustBlocker(adjustBlocker(plan, "b1", -1), "b3", -5);
    expect(plan.amounts).toEqual({});
  });

  it("puts the leftover on the last blocker clicked, then answers each engine prompt", () => {
    const choice = combatDamageChoice(prompt("b1", 5))!;
    let plan = toggleBlocker(toggleBlocker(emptyDamagePlan(choice), choice, "b2"), choice, "b1");
    expect(leftoverRecipient(plan)).toBe("b1");
    plan = confirmDamagePlan(plan);
    expect(plan.amounts).toEqual({ b2: 2, b1: 3 });
    expect(planActionId(plan, prompt("b1", 5))).toBe("combatDamage:atk:b1:3");
    expect(planActionId(plan, prompt("b2", 2))).toBe("combatDamage:atk:b2:2");
  });

  it("never answers before the plan is confirmed", () => {
    const choice = combatDamageChoice(prompt("b1", 5))!;
    expect(planActionId(toggleBlocker(emptyDamagePlan(choice), choice, "b1"), prompt("b1", 5))).toBeNull();
  });
});
