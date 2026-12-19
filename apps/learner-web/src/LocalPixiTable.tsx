import { lazyWithReload } from "./stale-build";
import {
  Component,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ErrorInfo,
  type ReactNode,
} from "react";

import type { DeckPresentation } from "./api";
import { submitActionSequence } from "./actionSequence";
import { useConfirm } from "./ConfirmPanel";
import { viewForLocalSeat } from './local-seat-privacy';
import { PositionBanner } from './PositionLoader';
import type { Job, PositionSeat, PositionSummary } from './api';
import './local-seat-privacy.css';

type EngineAction = {
  id: string;
  kind?: string;
  label?: string;
  playerId?: string;
};

export type EngineView = {
  schemaVersion?: string;
  sessionId: string;
  revision: number;
  state?: {
    status?: string;
    turnNumber?: number;
    step?: string;
    phase?: string;
    events?: Array<{sequence?: number; kind?: string; [key: string]: unknown}>;
    ruleModifiers?: Array<{kind?: string; [key: string]: unknown}>;
    activePlayer?: number;
    players?: Array<{
      id: string;
      name?: string;
      life?: number;
      hand?: unknown[];
      library?: unknown[];
      graveyard?: unknown[];
      sideboard?: unknown[];
      battlefield?: unknown[];
    }>;
    outcome?: { winner?: string | null; reason?: string } | null;
  };
  matchState?: { phase?: string; winnerPlayerId?: string | null } | null;
  /** Engine: total cost (taxes and reductions applied) of each offered cast, by action id. */
  castCosts?: Record<string, string>;
  decision?: {
    id: string;
    kind?: string;
    playerId?: string;
    prompt?: string;
    options?: EngineAction[];
    choice?: Record<string, unknown>;
  } | null;
};

const FINISHED_STATUSES = new Set(["complete", "completed", "gameOver", "turnLimitReached"]);

/** Mirrors the controller's terminal check: the whole match, not one Legacy round, is over. */
export function matchFinished(view: EngineView | null): boolean {
  if (!view?.state) return false;
  const match = view.matchState;
  if (match?.winnerPlayerId) return true;
  if (match) {
    if (match.phase === "sideboarding") return false;
    if (view.state.outcome?.winner) return match.phase === "complete";
  }
  return !view.decision && (Boolean(view.state.outcome) || FINISHED_STATUSES.has(String(view.state.status ?? "")));
}

const LocalPixiRenderer = lazyWithReload(() => import("./LocalPixiRenderer"));

class OptionalPixiBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.warn("The optional Pixi table could not be rendered.", error, info);
  }

  render() {
    if (this.state.failed) {
      return (
        <div className="pixi-renderer-fallback" role="status">
          Visual table unavailable. Reload the page to reconnect to this game.
        </div>
      );
    }
    return this.props.children;
  }
}

function engineEndpoint(engineUrl: string, sessionId: string) {
  // Engine session IDs contain a colon and the current Engine router matches it
  // literally instead of decoding an escaped path segment.
  return `${engineUrl.replace(/\/$/, "")}/game/sessions/${sessionId}`;
}

async function responseError(response: Response) {
  const message = await response.text();
  return message || `Engine request failed (${response.status}).`;
}

async function readSession(engineUrl: string, sessionId: string) {
  const response = await fetch(engineEndpoint(engineUrl, sessionId));
  if (!response.ok) throw new Error(await responseError(response));
  return response.json() as Promise<EngineView>;
}

async function submitSessionAction(
  engineUrl: string,
  view: EngineView,
  actionId: string,
  extra: Record<string, unknown> = {},
) {
  if (!view.decision) throw new Error("This decision is no longer active.");
  const response = await fetch(`${engineEndpoint(engineUrl, view.sessionId)}/actions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      actionId,
      decisionId: view.decision.id,
      revision: view.revision,
      ...extra,
    }),
  });
  if (!response.ok) throw new Error(await responseError(response));
  return response.json() as Promise<EngineView>;
}

/** Concedes the current game only (CR 104.3a); a Bo3 match continues. */
async function concedeSession(engineUrl: string, sessionId: string, playerId: string) {
  const response = await fetch(`${engineEndpoint(engineUrl, sessionId)}/concede`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ playerId }),
  });
  if (!response.ok) throw new Error(await responseError(response));
  return response.json() as Promise<EngineView>;
}

// Polling and action requests can overlap. Never let a slower GET response
// replace the newer state returned by an action that just completed.
// eslint-disable-next-line react-refresh/only-export-components -- exported for race-condition coverage.
export function latestEngineView(current: EngineView | null, incoming: EngineView) {
  if (!current || current.sessionId !== incoming.sessionId) return incoming;
  return incoming.revision >= current.revision ? incoming : current;
}

function LoadingTable({ label }: { label: string }) {
  return (
    <div className="game-loading-visual" role="status" aria-live="polite">
      <div className="game-loading-cards" aria-hidden="true">
        <i />
        <i />
        <i />
      </div>
      <strong>{label}</strong>
      <span>Connecting the player, the agent, and their decks</span>
    </div>
  );
}

export default function LocalPixiTable({ deckVersionIds = [], humanPlayerIds, engineUrl, sessionId, matchup, onClose, leaveRequest = 0, position, positionSeats, onPositionStarted }: {
  deckVersionIds?: string[];
  /** A table started from a position file: its goal and turn limit stay shown above the board. */
  position?: PositionSummary;
  /** Who sat where at that position table: Replay and Next start the same seats again. */
  positionSeats?: PositionSeat[];
  /** A Replay or Next table started from the banner; `finished` as for onClose. */
  onPositionStarted?: (job: Job, finished: boolean) => void | Promise<void>;
  humanPlayerIds?: string[];
  engineUrl: string;
  sessionId: string;
  matchup: string;
  /** `finished` is true once the match ended: leaving must then not stop its job. */
  onClose: (finished: boolean) => void | Promise<void>;
  /** Incremented when the browser's back button leaves the table: same path as "Back to lab". */
  leaveRequest?: number;
}) {
  const [view, setView] = useState<EngineView | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [deckSelections, setDeckSelections] = useState<DeckPresentation[]>([]);
  const [closing, setClosing] = useState(false);
  const [closeError, setCloseError] = useState('');
  const [acknowledgedSeat, setAcknowledgedSeat] = useState<{sessionId:string;playerId:string}|null>(null);
  const currentView = view?.sessionId === sessionId ? view : null;
  const humans = humanPlayerIds ?? currentView?.state?.players?.filter(player => /^local-human(?:-\d+)?$/.test(player.id)).map(player => player.id) ?? [];
  const hotSeat = humans.length > 1;
  const viewerId = acknowledgedSeat?.sessionId === sessionId ? acknowledgedSeat.playerId : null;
  const pendingPlayer = currentView?.decision?.playerId;
  const nextHuman = pendingPlayer && humans.includes(pendingPlayer) ? pendingPlayer : null;
  const handover = hotSeat && (!viewerId || Boolean(error) || Boolean(nextHuman && nextHuman !== viewerId));
  const closeRequested = useRef(false);
  const deckVersionIdsKey = deckVersionIds.join("|");

  const acceptView = useCallback((incoming: EngineView) => {
    setView((current) => latestEngineView(current, incoming));
  }, []);

  const refresh = useCallback(async () => {
    const next = await readSession(engineUrl, sessionId);
    acceptView(next);
    setError("");
  }, [acceptView, engineUrl, sessionId]);

  const leave = useCallback(async () => {
    if (closeRequested.current) return;
    closeRequested.current = true;
    setClosing(true); setCloseError('');
    try {
      // The controller signals the recorder before closing its owned session.
      // Deleting Engine first races replay finalization and mislabels the trace.
      await onClose(matchFinished(currentView));
    } catch (reason) {
      setCloseError(reason instanceof Error ? reason.message : 'The table could not be closed. Please retry.');
    } finally {
      closeRequested.current = false;
      setClosing(false);
    }
  }, [onClose, currentView]);

  const handledLeave = useRef(leaveRequest);
  useEffect(() => {
    if (leaveRequest === handledLeave.current) return;
    handledLeave.current = leaveRequest;
    void leave();
  }, [leaveRequest, leave]);

  const submit = useCallback(async (
    actionId: string,
    extra: Record<string, unknown> = {},
  ) => {
    if (!view || busy || handover || hotSeat && view.decision?.playerId !== viewerId) return;
    setBusy(true);
    setError("");
    try {
      acceptView(await submitSessionAction(engineUrl, view, actionId, extra));
    } catch (reason) {
      setAcknowledgedSeat(null);
      setError(reason instanceof Error ? reason.message : "The action was rejected.");
      try {
        await refresh();
      } catch {
        // Preserve the original action error.
      }
    } finally {
      setBusy(false);
    }
  }, [acceptView, busy, engineUrl, refresh, view, handover, hotSeat, viewerId]);

  // In shared-screen play only the seat looking at the screen concedes.
  const concedingPlayer = hotSeat ? viewerId : humans[0] ?? null;
  const concedingLost = Boolean(concedingPlayer && currentView?.state?.outcome && currentView.state.outcome.winner !== concedingPlayer);
  const confirmConcede = useConfirm();
  const canConcede = Boolean(currentView && !handover && concedingPlayer && !concedingLost && !matchFinished(currentView));
  const concede = useCallback(async () => {
    if (!concedingPlayer || busy) return;
    const confirmed = await confirmConcede.ask({
      title: "Concede this game?",
      children: "You lose this game immediately. In a best-of-three, the match goes on with the next game.",
      confirmLabel: "Concede game",
    });
    if (!confirmed) return;
    setBusy(true);
    setError("");
    try {
      acceptView(await concedeSession(engineUrl, sessionId, concedingPlayer));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The concession was refused.");
    } finally {
      setBusy(false);
    }
  }, [acceptView, busy, concedingPlayer, confirmConcede, engineUrl, sessionId]);

  // "Attack all" / "Clear attackers": one Engine step per id, busy throughout.
  const submitSequence = useCallback(async (actionIds: string[]) => {
    if (!view || busy || handover || hotSeat && view.decision?.playerId !== viewerId) return;
    setBusy(true);
    setError("");
    try {
      await submitActionSequence(
        view,
        actionIds,
        (current, actionId) => submitSessionAction(engineUrl, current, actionId, {}),
        acceptView,
      );
    } catch (reason) {
      setAcknowledgedSeat(null);
      setError(reason instanceof Error ? reason.message : "The action was rejected.");
      try {
        await refresh();
      } catch {
        // Preserve the original action error.
      }
    } finally {
      setBusy(false);
    }
  }, [acceptView, busy, engineUrl, refresh, view, handover, hotSeat, viewerId]);

  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const next = await readSession(engineUrl, sessionId);
        if (active) {
          acceptView(next);
          setError("");
        }
      } catch (reason) {
        if (active) {
          setAcknowledgedSeat(null);
          setError(reason instanceof Error ? reason.message : "Unable to read the game session.");
        }
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 1_000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [acceptView, engineUrl, sessionId]);

  useEffect(() => {
    let active = true;
    const uniqueIds = [...new Set(deckVersionIdsKey.split("|").filter(Boolean))];
    if (!uniqueIds.length) return;
    void Promise.all(uniqueIds.map(async (versionId) => {
      const response = await fetch(
        `/api/v1/catalog/decks/${encodeURIComponent(versionId)}/presentation`,
      );
      if (!response.ok) throw new Error(await responseError(response));
      return response.json() as Promise<DeckPresentation>;
    })).then((selections) => {
      if (active) setDeckSelections(selections);
    }).catch((reason) => {
      console.warn("Card artwork metadata could not be loaded.", reason);
    });
    return () => { active = false; };
  }, [deckVersionIdsKey]);

  return (
    <section className="local-pixi-table" aria-label="Local playable table">
      {/* Pixi draws its own "Back to lab" in the top bar; this one only covers the screens without it. */}
      {(!currentView || handover) && <button className="local-table-exit" type="button" disabled={closing} onClick={() => void leave()}>{closing ? 'Saving replay & closing…' : 'Back to lab'}</button>}
      {canConcede && !closing && <button className="local-table-concede" type="button" disabled={busy} onClick={() => void concede()}>Concede</button>}
      {confirmConcede.panel && <div className="local-table-concede-confirm">{confirmConcede.panel}</div>}
      {closing && currentView && !handover && <p className="local-table-closing" role="status">Saving replay & closing…</p>}
      <main className="local-game-stage">
        {position && <PositionBanner position={position} seats={positionSeats} engineUrl={engineUrl} finished={matchFinished(currentView)} winner={currentView?.matchState?.winnerPlayerId ?? currentView?.state?.outcome?.winner ?? null} onStarted={onPositionStarted && (job => onPositionStarted(job, matchFinished(currentView)))} />}
        {(closeError || error) && <p className="form-error" role="alert">{closeError || (hotSeat ? 'The local table could not refresh or accept the action. Private hands are hidden while reconnecting; no action is automatically retried.' : error)}</p>}
        {!currentView ? (
          <LoadingTable label="The Rust engine is preparing your game…" />
        ) : handover ? (
          <div className="local-seat-handover" role="region" aria-label="Pass the screen">
            <span className="section-kicker">Local shared-screen play</span>
            <h1>{nextHuman ? `Pass the screen to ${currentView.state?.players?.find(player=>player.id===nextHuman)?.name ?? 'the next player'}` : 'Hands hidden'}</h1>
            <p>Private cards are hidden. Other players should look away before the next player reveals their hand.</p>
            {nextHuman ? <button type="button" className="primary-action" disabled={Boolean(error)} onClick={()=>{setAcknowledgedSeat({sessionId,playerId:nextHuman});}}>I’m ready — show my hand</button> : <p role="status">Waiting for the next human decision…</p>}
            <small>This is local pass-and-play, not an online multiplayer connection. Any inactivity timer you configured keeps running.</small>
          </div>
        ) : (
          <>
            <OptionalPixiBoundary>
              <Suspense fallback={<LoadingTable label="Loading the visual table…" />}>
                <LocalPixiRenderer
                  key={hotSeat ? `${sessionId}:${viewerId}` : sessionId}
                  deckSelections={deckSelections}
                  matchup={matchup}
                  view={hotSeat && viewerId ? viewForLocalSeat(currentView, viewerId) : currentView}
                  controlledPlayerId={hotSeat ? viewerId ?? undefined : undefined}
                  onHideHand={hotSeat ? ()=>setAcknowledgedSeat(null) : undefined}
                  onAction={(actionId, extra) => void submit(actionId, extra)}
                  onActionSequence={submitSequence}
                  actionsBusy={busy}
                  onExit={() => void leave()}
                />
              </Suspense>
            </OptionalPixiBoundary>
          </>
        )}
      </main>
    </section>
  );
}
