import { describe, expect, it } from "vitest";

import { latestEngineView, type EngineView } from "./LocalPixiTable";
import { playerFlags, progressView } from "./liveTable";

const state = (sequence: number) => ({ events: [{ sequence }], players: [] });
const shown = { sessionId: "s", revision: 4, state: state(10), matchState: { gameNumber: 1 }, decision: { id: "d", playerId: "local-human" } } as unknown as EngineView;

describe("the table while the computer plays", () => {
  it("shows a newer step, with nothing left to answer", () => {
    const next = progressView(shown, { sequence: 9, state: state(12), matchState: { gameNumber: 1 } as never });
    expect(next?.state?.events?.[0].sequence).toBe(12);
    expect(next?.decision).toBeNull();
    expect(next?.revision).toBe(4);
  });
  it("shows the library tops of the step, not of the last answer", () => {
    const looking = { ...shown, libraryTops: { "local-human": "owner" } } as EngineView;
    const step = { sequence: 9, state: state(12), matchState: { gameNumber: 1 } as never };
    expect(progressView(looking, { ...step, libraryTops: { "local-agent": "everyone" } })?.libraryTops).toEqual({ "local-agent": "everyone" });
    expect(progressView(looking, step)?.libraryTops).toBeUndefined();
  });
  it("ignores a step the player already sees, and one of the previous game", () => {
    expect(progressView(shown, { sequence: 9, state: state(10) })).toBeNull();
    const second = { ...shown, matchState: { gameNumber: 2 } } as unknown as EngineView;
    expect(progressView(second, { sequence: 9, state: state(300), matchState: { gameNumber: 1 } as never })).toBeNull();
    expect(progressView(shown, { sequence: 9, state: state(2), matchState: { gameNumber: 2 } as never })).not.toBeNull();
  });
  it("keeps the same view when a read brings nothing new", () => {
    expect(latestEngineView(shown, { ...shown })).toBe(shown);
    expect(latestEngineView(shown, { ...shown, revision: 5 }).revision).toBe(5);
    expect(latestEngineView(shown, { ...shown, revision: 3 })).toBe(shown);
  });
  it("draws each player's flag, and none for a player without a country", () => {
    const flags = playerFlags({ playerIds: ["a", "b"], participantCountries: ["fr", null] } as never);
    expect(Object.keys(flags)).toEqual(["a"]);
    expect(flags.a.name).toBe("France");
    expect(decodeURIComponent(flags.a.url)).toContain('fill="#0055a4"');
  });
});
