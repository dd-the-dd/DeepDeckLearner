import { useEffect, useState } from "react";

import type { EngineView } from "./LocalPixiTable";
import { flagImage } from "./PlayerPortrait";
import type { Job } from "./api";

type Frame = { sequence: number; state?: EngineView["state"]; matchState?: EngineView["matchState"]; calculatedStats?: unknown; libraryTops?: EngineView["libraryTops"] };

/** Who the Engine waits for, as its spectator stream last said it (`activity`, absent from an older Engine),
 * and when its newest frame arrived. The table turns it into "… is thinking" or "Engine is computing". */
export type LiveActivity = { activity: unknown; lastFrameAt: number; behind?: number };

const lastEvent = (state: unknown) => {
  const events = (state as { events?: Array<{ sequence?: number }> } | null | undefined)?.events ?? [];
  return Number(events.at(-1)?.sequence ?? 0);
};
const gameNumber = (match: unknown) => Number((match as { gameNumber?: number } | null | undefined)?.gameNumber ?? 1);

/** The table as it stands while the computer plays: the Engine's newest frame, nothing to answer.
 * A frame that is not ahead of what the player already sees is ignored. */
export function progressView(shown: EngineView, frame: Frame): EngineView | null {
  if (!frame.state) return null;
  const game = gameNumber(frame.matchState) - gameNumber(shown.matchState);
  if (game < 0 || game === 0 && lastEvent(frame.state) <= lastEvent(shown.state)) return null;
  // The frame says whose library shows its top card now: not what the last answer said.
  return { ...shown, libraryTops: frame.libraryTops, state: frame.state, matchState: frame.matchState ?? shown.matchState, decision: null, ...(frame.calculatedStats ? { calculatedStats: frame.calculatedStats } : {}) } as EngineView;
}

/**
 * The Engine answers a click only once it is this player's turn to decide again: while the computer
 * thinks and plays, its spectator frames show each step. Null when there is nothing newer to show.
 */
export function useLiveProgress(sessionUrl: string, view: EngineView | null, waiting: boolean): EngineView | null {
  const [progress, setProgress] = useState<{ base: EngineView; view: EngineView } | null>(null);
  useEffect(() => {
    if (!waiting || !view) return;
    let active = true;
    let timer = 0;
    let cursor: number | null = null;
    let shown = view;
    const poll = async () => {
      try {
        const response = await fetch(`${sessionUrl}/spectator${cursor === null ? "" : `/${cursor}`}`);
        const packet = response.ok ? await response.json() as { frames?: Frame[] } : null;
        const frame = packet?.frames?.at(-1);
        if (active && frame) {
          cursor = frame.sequence;
          const next = progressView(shown, frame);
          if (next) { shown = next; setProgress({ base: view, view: next }); }
        }
      } catch { /* The action itself reports a lost connection. */ }
      if (active) timer = window.setTimeout(() => void poll(), 200);
    };
    void poll();
    return () => { active = false; window.clearTimeout(timer); };
  }, [sessionUrl, view, waiting]);
  // The answer replaces every step shown on the way to it.
  return waiting && progress && progress.base === view ? progress.view : null;
}

/** Seconds spent waiting, counted only while it lasts. */
export function useWaitingSeconds(waiting: boolean): number {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    setElapsed(0);
    if (!waiting) return;
    const start = performance.now();
    const timer = window.setInterval(() => setElapsed((performance.now() - start) / 1000), 100);
    return () => window.clearInterval(timer);
  }, [waiting]);
  return elapsed;
}

/** Each player's flag, by Engine player id, from the characters the match gave them. */
export function playerFlags(details: Job["details"] | undefined): Record<string, { name: string; url: string }> {
  return Object.fromEntries((details?.playerIds ?? []).flatMap((id, index) => {
    const flag = flagImage(details?.participantCountries?.[index]);
    return flag ? [[id, flag]] : [];
  }));
}
