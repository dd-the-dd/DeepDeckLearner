import { describe, expect, test, vi } from "vitest";

import { offeredActionIds, singleFlight, submitActionSequence } from "./actionSequence";
import { withAttackShortcuts } from "./LocalPixiRenderer";

vi.mock("@deepdeck/pixi", () => ({}));

type View = { revision: number; decision: { options: { id: string }[] } };
const view = (revision: number, ...ids: string[]): View => ({
  decision: { options: [...ids.map((id) => ({ id })), { id: "finishAttackers:3" }] },
  revision,
});

describe("Attack all action sequence", () => {
  test("submits each id against the refreshed decision and skips ids no longer offered", async () => {
    // Declaring A makes B illegal (e.g. a shared restriction); C is still offered.
    const engine = vi.fn(async (current: View, actionId: string) => {
      if (actionId === "attack:a:p2") return view(current.revision + 1, "attack:c:p2");
      return view(current.revision + 1);
    });
    const steps: number[] = [];
    const final = await submitActionSequence(
      view(1, "attack:a:p2", "attack:b:p2", "attack:c:p2"),
      ["attack:a:p2", "attack:b:p2", "attack:c:p2", "attack:gone:p2"],
      engine,
      (next) => steps.push(next.revision),
    );
    expect(engine.mock.calls.map(([current, id]) => [current.revision, id])).toEqual([
      [1, "attack:a:p2"],
      [2, "attack:c:p2"],
    ]);
    expect(steps).toEqual([2, 3]);
    expect(offeredActionIds(final)).toEqual(new Set(["finishAttackers:3"]));
  });

  test("stops at the first rejected step and surfaces its error", async () => {
    const engine = vi.fn(async (current: View, actionId: string) => {
      if (actionId === "attack:b:p2") throw new Error("Stale decision.");
      return view(current.revision + 1, "attack:b:p2", "attack:c:p2");
    });
    await expect(submitActionSequence(
      view(1, "attack:a:p2", "attack:b:p2", "attack:c:p2"),
      ["attack:a:p2", "attack:b:p2", "attack:c:p2"],
      engine,
    )).rejects.toThrow("Stale decision.");
    expect(engine.mock.calls.map(([, id]) => id)).toEqual(["attack:a:p2", "attack:b:p2"]);
  });

  test("ignores a second click while a sequence is running", async () => {
    let release = () => undefined as void;
    const run = vi.fn<(actionIds: string[]) => Promise<void>>(
      () => new Promise<void>((resolve) => { release = resolve; }),
    );
    const running: boolean[] = [];
    const gated = singleFlight(run, (value) => running.push(value));
    const first = gated(["attack:a:p2"]);
    await expect(gated(["attack:a:p2"])).resolves.toBe(false);
    expect(run).toHaveBeenCalledTimes(1);
    release();
    await expect(first).resolves.toBe(true);
    expect(running).toEqual([true, false]);
    const second = gated(["cancelAttack:3:a"]);
    release();
    await expect(second).resolves.toBe(true);
    expect(run).toHaveBeenCalledTimes(2);
  });

  test("releases the gate after a failed sequence", async () => {
    const gated = singleFlight(vi.fn().mockRejectedValueOnce(new Error("no")).mockResolvedValue(undefined));
    await expect(gated()).rejects.toThrow("no");
    await expect(gated()).resolves.toBe(true);
  });

  test("tells Pixi whether its attack shortcuts are usable", () => {
    const scene = { controls: { canPassPriority: true }, phase: "attack" };
    expect(withAttackShortcuts(scene, false).controls).toEqual({ canAttackAll: false, canPassPriority: true });
    expect(withAttackShortcuts(scene, true).controls).toEqual({ canAttackAll: true, canPassPriority: true });
  });
});
