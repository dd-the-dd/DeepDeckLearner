import { describe, expect, it } from "vitest";

import { render, screen } from "@testing-library/react";
import { ReplayCaption, extendHold, replayFrameView } from "./LocalPixiReplay";
import type { SavedReplay } from "./api";

describe("Pixi replay frame adapter", () => {
  it('restores generated-token identity and characteristics from compact recordings', () => {
    const replay = {id:'tokens',frames:[{state:{players:[{id:'a',battlefield:[{cardId:'token:eldrazi spawn token',name:'Eldrazi Spawn Token',typeLine:'Creature - Eldrazi Spawn',power:'0',toughness:'1'}]}]}}]} as unknown as SavedReplay;
    expect(replayFrameView(replay,0)?.state?.players?.[0].battlefield?.[0]).toMatchObject({definition:{id:'token:eldrazi spawn token',isToken:true,power:'0',toughness:'1'}});
  });
  it("turns an immutable saved frame into an Engine view for Pixi", () => {
    const replay: SavedReplay = {
      schemaVersion: "deepdeck-replay/v1",
      id: "episode-42",
      createdAtUnixMs: 42,
      metadata: {},
      frames: [{
        revision: 7,
        state: {
          activePlayerId: "player-2",
          priorityPlayerId: "player-1",
          status: "inProgress",
          turnNumber: 3,
          stack: [{}],
          players: [
            { id: "player-1", hand: [{ cardId: "card-1", instanceId: "instance-1", name: "Ponder" }] },
            { id: "player-2", hand: [] },
          ],
        },
        decision: { id: "decision-7", kind: "priority", playerId: "player-1" },
        selectedAction: { id: "pass", label: "Pass priority" },
      }],
    };

    expect(replayFrameView(replay, 0)).toMatchObject({
      schemaVersion: "mtg-game-session/v1",
      sessionId: "replay:episode-42",
      revision: 1,
      state: {
        activePlayer: 1,
        priorityPlayer: 0,
        turnNumber: 3,
        stack: [],
        players: [{
          hand: [{
            definition: { id: "card-1", name: "Ponder" },
            instanceId: "instance-1",
          }],
        }, { id: "player-2" }],
      },
      decision: { id: "decision-7" },
    });
    expect(replayFrameView(replay, 1)).toBeNull();
  });
});

describe("Replay caption", () => {
  it("names the step and decision in words, not Engine codes", () => {
    render(<ReplayCaption turn={17} step="postcombatMain" decision="resolutionChoice" action="Cast Brainstorm" />);
    expect(screen.getByText("Second main phase")).toBeInTheDocument();
    expect(screen.getByText("Choice while resolving")).toBeInTheDocument();
    expect(screen.queryByText(/postcombatMain|resolutionChoice/u)).toBeNull();
  });

  it("says the game is over when there is no decision left", () => {
    render(<ReplayCaption turn={undefined} step={undefined} decision={undefined} action={undefined} />);
    expect(screen.getByText("Game over")).toBeInTheDocument();
  });
});

describe("Director holds", () => {
  it("extend to the later end, so a shorter second hold does not cut the first short", () => {
    // The opening: hold(1500) behind the brand sting, then the shot's own hold(600) 100 ms later.
    const first = extendHold(0, 10_000, 1500);
    expect(first).toBe(11_500);
    expect(extendHold(first, 10_100, 600)).toBe(11_500);
    // A longer later hold still wins, and a stale end never shortens a new hold.
    expect(extendHold(first, 10_100, 3000)).toBe(13_100);
    expect(extendHold(5_000, 10_000, 200)).toBe(10_200);
    expect(extendHold(first, 10_100, -50)).toBe(11_500);
  });
});
