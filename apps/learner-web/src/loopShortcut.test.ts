import { describe, expect, it } from "vitest";
import { gameLogEntries } from "./gameLog";
import { stackEventPlaybackEntries } from "./LocalPixiRenderer";
import {
  LOOP_BREAKPOINT_KINDS,
  loopBreakpointChoice,
  loopNumberPrompt,
  loopShortcutProposal,
  loopShortcutSummary,
} from "./loopShortcut";

const priority = {
  id: "decision-12",
  kind: "priority",
  playerId: "player-0",
  options: [
    { id: "pass", kind: "passPriority", label: "Pass priority" },
    {
      id: "loop-shortcut:propose:4:player-0:1",
      kind: "proposeLoopShortcut",
      playerId: "player-0",
      label: "Shortcut the loop: Cast Whitemane Lion",
      decisions: { loopBody: ["Cast Whitemane Lion", "Return Whitemane Lion"], loopBodyDecisionCount: 2, maximumIterations: 1000 },
    },
  ],
};

function subsets(): string[][] {
  // The Engine lists all four first and none last.
  const result: string[][] = [];
  for (let mask = 15; mask >= 0; mask -= 1) {
    result.push(LOOP_BREAKPOINT_KINDS.filter((_, index) => mask & (1 << (3 - index))));
  }
  return result;
}

const breakpoints = {
  id: "decision-14",
  kind: "resolutionChoice",
  playerId: "player-1",
  choice: {
    kind: "optionSelection",
    decisionId: "loopShortcutBreakpoints",
    options: [...LOOP_BREAKPOINT_KINDS],
  },
  options: subsets().map((subset, index) => ({
    id: `loop-shortcut:breakpoints:player-1:${15 - index}`,
    kind: "chooseResolution",
    label: `Stop on: ${subset.join(", ")}`,
    decisions: { loopShortcutBreakpoints: subset },
  })),
};

describe("loop shortcut presentation", () => {
  it("finds the proposal and its loop body", () => {
    expect(loopShortcutProposal(priority)).toEqual({
      actionId: "loop-shortcut:propose:4:player-0:1",
      body: ["Cast Whitemane Lion", "Return Whitemane Lion"],
      maximum: 1000,
    });
    expect(loopShortcutProposal({ ...priority, options: priority.options.slice(0, 1) })).toBeNull();
  });

  it("labels the loop number prompts and defaults them to the maximum", () => {
    expect(loopNumberPrompt({ kind: "numberSelection", decisionId: "loopShortcutIterations", minimum: 1, maximum: 1000 }))
      .toEqual({ label: "Nombre d'itérations", defaultValue: 1000 });
    expect(loopNumberPrompt({ kind: "numberSelection", decisionId: "loopShortcutAcceptedIterations", minimum: 0, maximum: 6 }))
      .toEqual({ label: "Itérations acceptées (0 = refuser)", defaultValue: 6 });
    expect(loopNumberPrompt({ kind: "numberSelection", decisionId: "xValue", minimum: 0, maximum: 5 })).toBeNull();
  });

  it("maps four checkboxes to the matching subset option", () => {
    const choice = loopBreakpointChoice(breakpoints);
    expect(choice?.kinds).toEqual([...LOOP_BREAKPOINT_KINDS]);
    expect(choice?.actionFor(LOOP_BREAKPOINT_KINDS)).toBe("loop-shortcut:breakpoints:player-1:15");
    expect(choice?.actionFor([])).toBe("loop-shortcut:breakpoints:player-1:0");
    expect(choice?.actionFor(["lifeChange", "draw"]))
      .toBe(breakpoints.options.find((option) =>
        option.decisions.loopShortcutBreakpoints.join(",") === "draw,lifeChange")?.id);
    expect(loopBreakpointChoice(priority)).toBeNull();
  });

  it("summarizes the stop reason in one line", () => {
    expect(loopShortcutSummary({ performedIterations: 6, stopReason: "completed" }))
      .toBe("Boucle raccourcie : 6 itérations (arrêt : itérations terminées)");
    expect(loopShortcutSummary({ performedIterations: 1, stopReason: "breakpoint", breakpoint: { playerId: "player-1", kind: "lifeChange" } }))
      .toBe("Boucle raccourcie : 1 itération (arrêt : point d'arrêt · changement de points de vie)");
  });
});

describe("collapsed loop events", () => {
  const events = [
    { sequence: 10, turnNumber: 4, kind: "spellCast", playerId: "player-0", detail: { cardName: "Whitemane Lion" } },
    ...Array.from({ length: 6 }, (_, index) => ({
      sequence: 11 + index, turnNumber: 4, kind: "spellCast", playerId: "player-0", detail: { cardName: "Whitemane Lion" },
    })),
    {
      sequence: 17,
      turnNumber: 4,
      kind: "loopShortcutCompleted",
      playerId: "player-0",
      detail: { performedIterations: 6, requestedIterations: 6, stopReason: "completed", firstEventSequence: 11, lastEventSequence: 16 },
    },
  ];

  it("writes one log line for the replayed range", () => {
    const view = { state: { players: [{ id: "player-0", name: "Aluren" }], stack: [], events } };
    expect(gameLogEntries(view, "player-1").map((entry) => entry.text)).toEqual([
      "Aluren casts Whitemane Lion.",
      "Boucle raccourcie : 6 itérations (arrêt : itérations terminées)",
    ]);
  });

  it("does not animate each replayed spell", () => {
    expect(stackEventPlaybackEntries(events, 0).map((entry) => entry.firstSequence)).toEqual([10]);
  });
});
