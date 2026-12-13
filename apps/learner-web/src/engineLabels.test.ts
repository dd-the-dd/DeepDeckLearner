import { describe, expect, it } from "vitest";
import { decisionKindLabel, humanizeCode, stepLabel } from "./engineLabels";

describe("Engine labels for players", () => {
  it.each([
    ["upkeep", "Upkeep"],
    ["UPKEEP", "Upkeep"],
    ["precombatMain", "First main phase"],
    ["beginningOfCombat", "Beginning of combat"],
    ["DECLARE_BLOCKERS", "Declare blockers"],
    ["postcombatMain", "Second main phase"],
    ["cleanup", "Cleanup"],
  ])("names step %s as %s", (code, label) => {
    expect(stepLabel(code)).toBe(label);
  });

  it.each([
    ["resolutionChoice", "Choice while resolving"],
    ["RESOLUTIONCHOICE", "Choice while resolving"],
    ["mulliganBottom", "Put cards on the bottom"],
    ["replacementChoice", "Choose a replacement effect"],
    ["priority", "Priority"],
  ])("names decision %s as %s", (code, label) => {
    expect(decisionKindLabel(code)).toBe(label);
  });

  it("keeps unknown codes readable instead of showing them raw", () => {
    expect(stepLabel("secondStrikeDamage")).toBe("Second strike damage");
    expect(decisionKindLabel("CHOOSE_COLOR")).toBe("Choose color");
    expect(humanizeCode("")).toBe("");
  });

  it("names missing values", () => {
    expect(stepLabel(undefined)).toBe("—");
    expect(decisionKindLabel(undefined)).toBe("Game over");
  });
});
