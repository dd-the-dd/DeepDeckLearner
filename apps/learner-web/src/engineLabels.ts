// Player-facing names for the Engine's step and decision codes.

const STEP_LABELS: Record<string, string> = {
  untap: "Untap",
  upkeep: "Upkeep",
  draw: "Draw",
  precombatMain: "First main phase",
  main1: "First main phase",
  beginCombat: "Beginning of combat",
  beginningOfCombat: "Beginning of combat",
  declareAttackers: "Declare attackers",
  declareBlockers: "Declare blockers",
  firstStrikeDamage: "First-strike damage",
  combatDamage: "Combat damage",
  endCombat: "End of combat",
  endOfCombat: "End of combat",
  postcombatMain: "Second main phase",
  main2: "Second main phase",
  end: "End step",
  endStep: "End step",
  cleanup: "Cleanup",
};

const DECISION_LABELS: Record<string, string> = {
  priority: "Priority",
  attackers: "Choose attackers",
  blockers: "Choose blockers",
  discard: "Discard",
  mulligan: "Keep or mulligan",
  mulliganBottom: "Put cards on the bottom",
  resolutionChoice: "Choice while resolving",
  replacementChoice: "Choose a replacement effect",
  terminal: "Game over",
};

/** "declareAttackers", "DECLARE_ATTACKERS" or "declare-attackers" → "Declare attackers". */
export function humanizeCode(code: string): string {
  const words = code
    .replace(/([a-z0-9])([A-Z])/gu, "$1 $2")
    .split(/[\s_-]+/u)
    .filter(Boolean)
    .map((word) => word.toLowerCase());
  if (!words.length) return code;
  const sentence = words.join(" ");
  return sentence[0].toUpperCase() + sentence.slice(1);
}

function lookup(table: Record<string, string>, code: unknown): string | undefined {
  if (typeof code !== "string" || !code) return undefined;
  const exact = table[code];
  if (exact) return exact;
  const folded = code.replace(/[\s_-]+/gu, "").toLowerCase();
  const key = Object.keys(table).find((candidate) => candidate.toLowerCase() === folded);
  return key ? table[key] : humanizeCode(code);
}

export function stepLabel(step: unknown): string {
  return lookup(STEP_LABELS, step) ?? "—";
}

export function decisionKindLabel(kind: unknown): string {
  return lookup(DECISION_LABELS, kind) ?? DECISION_LABELS.terminal;
}
