import { lazyWithReload } from "./stale-build";
import {
  Component,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ErrorInfo,
  type ReactNode,
} from "react";

import type { DeckPresentation } from "./api";
import { submitActionSequence } from "./actionSequence";
import { useConfirm } from "./ConfirmPanel";
import { viewForLocalSeat } from './local-seat-privacy';
import type { TargetPrompts } from './pixiInteraction';
import { PositionBanner } from './PositionLoader';
import type { PositionSummary } from './api';
import { decidingPlayerId } from './playerControl';
import { useLiveProgress, useWaitingSeconds } from './liveTable';
import Pregame, { quizCards } from './Pregame';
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
      hasLost?: boolean;
      hand?: unknown[];
      library?: unknown[];
      graveyard?: unknown[];
      sideboard?: unknown[];
      battlefield?: unknown[];
    }>;
    outcome?: { winner?: string | null; reason?: string } | null;
  };
  matchState?: { phase?: string; winnerPlayerId?: string | null } | null;
  /** Engine: the players whose library shows its top card, and who sees it. */
  libraryTops?: Record<string, "owner" | "everyone">;
  /** Engine: total cost (taxes and reductions applied) of each offered cast, by action id. */
  castCosts?: Record<string, string>;
  /** Engine: the cards this seat can use, and the one it opened, when it is told no more than that. */
  playableCards?: {
    cards: Array<{ cardInstanceId: string; manaOnly?: boolean; castCost?: string }>;
    opened?: Record<string, unknown>;
    refusal?: string;
  };
  /** Engine: what each offered action's targets are chosen for, by action id then target key. */
  targetPrompts?: TargetPrompts;
  decision?: {
    id: string;
    kind?: string;
    /** The player it is made for. */
    playerId?: string;
    /** The one who answers it, present only while they control that player. */
    decidedByPlayerId?: string;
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
  if (incoming.revision !== current.revision) return incoming.revision > current.revision ? incoming : current;
  // Read again, unchanged: keep the same object, so the table is not rebuilt several times a second.
  return JSON.stringify(incoming.matchState ?? null) === JSON.stringify(current.matchState ?? null) ? current : incoming;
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

export default function LocalPixiTable({ flags, deckVersionIds = [], humanPlayerIds, engineUrl, sessionId, matchup, onClose, leaveRequest = 0, position, preparation = null, ownDeckId }: {
  /** Each player's flag, by Engine player id. */
  flags?: Record<string, { name: string; url: string }>;
  deckVersionIds?: string[];
  /** The agents studying their decks before the first card, if any still is. */
  preparation?: { ready: number; total: number; startedAt: number } | null;
  /** The deck of the person at the table: the only one the wait may show cards from. */
  ownDeckId?: string;
  /** A table started from a position file: its goal and turn limit stay shown above the board. */
  position?: PositionSummary;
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
  const pendingPlayer = decidingPlayerId(currentView?.decision);
  const nextHuman = pendingPlayer && humans.includes(pendingPlayer) ? pendingPlayer : null;
  const handover = hotSeat && (!viewerId || Boolean(error) || Boolean(nextHuman && nextHuman !== viewerId));
  // What the last click asked for, shown until the Engine answers it.
  const [sent, setSent] = useState("");
  const [nudge, setNudge] = useState(0);
  const waiting = busy && !hotSeat;
  const progress = useLiveProgress(engineEndpoint(engineUrl, sessionId), currentView, waiting);
  const waited = useWaitingSeconds(waiting);
  const ownCards = useMemo(() => quizCards(deckSelections.filter(deck => deck.versionId === ownDeckId)), [deckSelections, ownDeckId]);
  // Never over a choice this player has to make, and never again once the table was on screen:
  // an agent asked after this player's opening hand prepares while the table says so.
  const [tableShown, setTableShown] = useState("");
  const pregame = tableShown !== sessionId && Boolean(preparation) && !hotSeat && !nextHuman && Number((currentView?.state as { turnNumber?: number } | undefined)?.turnNumber ?? 1) <= 1;
  useEffect(() => { if (currentView && !pregame) setTableShown(sessionId); }, [currentView, pregame, sessionId]);
  const computer = currentView?.state?.players?.filter(player => !humans.includes(player.id)) ?? [];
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
    if (busy) setNudge(count => count + 1);
    if (!view || busy || handover || hotSeat && decidingPlayerId(view.decision) !== viewerId) return;
    setBusy(true);
    setSent(view.decision?.options?.find(option => option.id === actionId)?.label ?? "");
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
    setSent("Conceding…");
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
    if (!view || busy || handover || hotSeat && decidingPlayerId(view.decision) !== viewerId) return;
    setBusy(true);
    setSent("Declaring attackers…");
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
    let timer = 0;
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
      // The AI leaves each step of its turn up for 1.2 s: read often enough to show them all.
      if (active) timer = window.setTimeout(() => void poll(), 300);
    };
    void poll();
    return () => {
      active = false;
      window.clearTimeout(timer);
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
    <section className={`local-pixi-table${waiting ? " is-waiting" : ""}`} aria-label="Local playable table">
      {/* Pixi draws its own "Back to lab" in the top bar; this one only covers the screens without it. */}
      {(!currentView || handover || pregame) && <button className="local-table-exit" type="button" disabled={closing} onClick={() => void leave()}>{closing ? 'Saving replay & closing…' : 'Back to lab'}</button>}
      {canConcede && !closing && <button className="local-table-concede" type="button" disabled={busy} onClick={() => void concede()}>Concede</button>}
      {confirmConcede.panel && <div className="local-table-concede-confirm">{confirmConcede.panel}</div>}
      {closing && currentView && !handover && <p className="local-table-closing" role="status">Saving replay & closing…</p>}
      {waiting && !pregame && <p key={nudge} className={`table-waiting${nudge ? " nudged" : ""}`} role="status">
        <i aria-hidden="true" />
        <span>{waited < 0.5 || !computer.length
          ? sent || "Sending your choice…"
          : `${computer.length === 1 ? computer[0].name : "The other players"} ${computer.length === 1 ? "is" : "are"} ${preparation ? "preparing" : "thinking"}… ${Math.floor(waited)} s`}</span>
      </p>}
      <main className="local-game-stage">
        {position && <PositionBanner position={position} />}
        {(closeError || error) && <p className="form-error" role="alert">{closeError || (hotSeat ? 'The local table could not refresh or accept the action. Private hands are hidden while reconnecting; no action is automatically retried.' : error)}</p>}
        {pregame ? (
          <Pregame players={[]} cards={ownCards} preparation={preparation} />
        ) : !currentView ? (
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
                  flags={flags}
                  view={hotSeat && viewerId ? viewForLocalSeat(currentView, viewerId) : progress ?? currentView}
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
