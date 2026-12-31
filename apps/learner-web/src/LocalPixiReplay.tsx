import { lazyWithReload } from "./stale-build";
import {
  Component,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ErrorInfo,
  type ReactNode,
} from "react";

import { decisionKindLabel, stepLabel } from "./engineLabels";
import type { EngineView } from "./LocalPixiTable";
import type { DeckPresentation, SavedReplay } from "./api";
import { replaySeats, useMatchContext } from "./matchContext";
import { playerFlags } from "./liveTable";
import type { SavedReplaySummary } from "./api";
import ReplayRecorder from "./ReplayRecorder";

const LocalPixiRenderer = lazyWithReload(() => import("./LocalPixiRenderer"));

class ReplayPixiBoundary extends Component<
  { children: ReactNode },
  { error: string }
> {
  state = { error: "" };

  static getDerivedStateFromError(reason: unknown) {
    return {
      error: reason instanceof Error ? reason.message : "Pixi could not render this replay.",
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.warn("The Pixi replay could not be rendered.", error, info);
  }

  render() {
    if (this.state.error) {
      return <div className="pixi-replay-error" role="alert">Pixi replay error: {this.state.error}</div>;
    }
    return this.props.children;
  }
}

// Saved self-play frames are Engine session views without a sessionId because
// they are immutable and no longer attached to a live Engine process.
// eslint-disable-next-line react-refresh/only-export-components -- exercised directly by regression tests.
export function replayFrameView(replay: SavedReplay, frameIndex: number): EngineView | null {
  const frame = replay.frames[frameIndex];
  if (!frame) return null;
  const rawState = frame.state as Record<string, unknown> | undefined;
  const players = Array.isArray(rawState?.players) ? rawState.players : [];
  const restoreCard = (candidate: unknown) => {
    if (!candidate || typeof candidate !== "object") return candidate;
    const card = candidate as Record<string, unknown>;
    if (card.definition && typeof card.definition === "object") return card;
    return {
      ...card,
      controller: card.controller ?? card.controllerId,
      owner: card.owner ?? card.ownerId,
      definition: {
        id: card.cardId ?? card.id ?? card.instanceId,
        isToken: Boolean(card.isToken || /^token:/i.test(String(card.cardId ?? '')) || /^\s*token\b/i.test(String(card.typeLine ?? ''))),
        isGamePiece: card.isGamePiece,
        name: card.name ?? "Unknown card",
        manaCost: card.manaCost,
        typeLine: card.typeLine,
        power: card.power ?? null,
        toughness: card.toughness ?? null,
        imageUrl: card.imageUrl ?? card.imageUri,
        rules: card.rules ?? [],
      },
    };
  };
  const restoredPlayers = players.map((candidate) => {
    if (!candidate || typeof candidate !== "object") return candidate;
    const player = candidate as Record<string, unknown>;
    return Object.fromEntries(Object.entries(player).map(([key, value]) => [
      key,
      ["battlefield", "commandZone", "exile", "graveyard", "hand", "library", "sideboard"].includes(key) && Array.isArray(value)
        ? value.map(restoreCard)
        : value,
    ]));
  });
  const playerIndex = (playerId: unknown) => players.findIndex((candidate) => (
    candidate && typeof candidate === "object" && (candidate as Record<string, unknown>).id === playerId
  ));
  const rawStack = Array.isArray(rawState?.stack) ? rawState.stack : [];
  const restoredStack = rawStack.flatMap((candidate, index) => {
    if (!candidate || typeof candidate !== "object") return [];
    const item = candidate as Record<string, unknown>;
    if (item.card && typeof item.card === "object") return [{ ...item, card: restoreCard(item.card) }];
    if (!item.instanceId && !item.cardId && !item.name) return [];
    return [{
      id: item.id ?? `replay-stack:${index}`,
      controller: item.controller ?? item.controllerId,
      card: restoreCard(item),
    }];
  });
  const restoredState = rawState ? {
    ...rawState,
    activePlayer: typeof rawState.activePlayer === "number"
      ? rawState.activePlayer
      : Math.max(0, playerIndex(rawState.activePlayerId)),
    priorityPlayer: typeof rawState.priorityPlayer === "number"
      ? rawState.priorityPlayer
      : Math.max(0, playerIndex(rawState.priorityPlayerId)),
    players: restoredPlayers,
    stack: restoredStack,
  } : rawState;
  return {
    ...(frame as unknown as EngineView),
    schemaVersion: "mtg-game-session/v1",
    sessionId: `replay:${replay.id}`,
    // Session revisions reset between rounds; playback has one timeline.
    revision: frameIndex + 1,
    state: restoredState as EngineView["state"],
  };
}

// eslint-disable-next-line react-refresh/only-export-components -- also the source of a match sent to the site.
export async function loadDeckPresentation(versionId: string) {
  const response = await fetch(
    `/api/v1/catalog/decks/${encodeURIComponent(versionId)}/presentation`,
  );
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(detail || `Card artwork request failed (${response.status}).`);
  }
  return response.json() as Promise<DeckPresentation>;
}

/**
 * The end of the director's hold after a new hold(ms) at `now`. Holds stack to the later end: the
 * opening's hold(1500) behind the brand sting is not cut short by the shot's own, shorter hold.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function extendHold(currentEnd: number, now: number, ms: number): number {
  return Math.max(currentEnd, now + Math.max(0, Number.isFinite(ms) ? ms : 0));
}

export default function LocalPixiReplay({
  deckVersionIds,
  frameIndex,
  onFrameIndexChange,
  replay,
  onExit,
}: {
  deckVersionIds: string[];
  frameIndex: number;
  onFrameIndexChange: (frame: number) => void;
  replay: SavedReplay;
  onExit?: () => void;
}) {
  const [playing, setPlaying] = useState(true);
  const [speed, setSpeed] = useState(1);
  // The broadcast director's time-lapse rate for the shown frame, and its full-screen holds.
  const [directorRate, setDirectorRate] = useState(1);
  const [holdUntil, setHoldUntil] = useState(0);
  const holdFor = useCallback((ms: number) => setHoldUntil(current => extendHold(current, Date.now(), ms)), []);
  const rateFor = useCallback((rate: number) => setDirectorRate(Number.isFinite(rate) && rate > 0 ? rate : 1), []);
  const [perspective, setPerspective] = useState('global');
  const [soundEpoch, setSoundEpoch] = useState(0);
  const [deckSelections, setDeckSelections] = useState<DeckPresentation[]>([]);
  const [artworkWarning, setArtworkWarning] = useState("");
  const deckVersionIdsKey = [...new Set(deckVersionIds.filter(Boolean))].join("|");
  const seatDeckIds = deckVersionIds.join("|");
  // The table's seats (Engine player id + deck), for the spectator match context.
  const seats = useMemo(() => replaySeats(replay, seatDeckIds.split("|").filter(Boolean)), [replay, seatDeckIds]);
  const flags = useMemo(() => {
    const players = (Array.isArray(replay.metadata.participants) ? replay.metadata.participants : []) as NonNullable<SavedReplaySummary["participants"]>;
    return playerFlags({ playerIds: players.map(player => player.playerId ?? ""), participantCountries: players.map(player => player.persona?.country ?? null) } as Parameters<typeof playerFlags>[0]);
  }, [replay]);
  const matchContext = useMatchContext(seats, {
    competition: typeof replay.metadata.competitionId === "string" ? replay.metadata.competitionId : null,
    match: typeof replay.metadata.competitionMatchId === "string" ? replay.metadata.competitionMatchId : null,
  });
  const lastFrame = Math.max(0, replay.frames.length - 1);
  const view = useMemo(
    () => replayFrameView(replay, Math.min(frameIndex, lastFrame)),
    [frameIndex, lastFrame, replay],
  );
  // Every frame for the broadcast director, once per replay.
  const directorViews = useMemo(
    () => replay.frames.flatMap((_, index) => replayFrameView(replay, index) ?? []),
    [replay],
  );
  const state = view?.state;
  const selectedAction = replay.frames[frameIndex]?.selectedAction as
    | Record<string, unknown>
    | undefined;

  useEffect(() => {
    setPlaying(true);
  }, [replay.id]);

  useEffect(() => {
    if (!playing) return;
    if (frameIndex >= lastFrame) {
      setPlaying(false);
      return;
    }
    // The director speeds dead time up (rate > 1) and holds intros and cold opens.
    const timer = window.setTimeout(
      () => onFrameIndexChange(Math.min(lastFrame, frameIndex + 1)),
      Math.max(700 / (speed * directorRate), holdUntil - Date.now()),
    );
    return () => window.clearTimeout(timer);
  }, [directorRate, frameIndex, holdUntil, lastFrame, onFrameIndexChange, playing, speed]);

  useEffect(() => {
    let active = true;
    const ids = deckVersionIdsKey.split("|").filter(Boolean);
    setDeckSelections([]);
    setArtworkWarning("");
    // Older recordings may have a partial catalog without generated tokens or
    // alternate faces. Deck snapshots complete it without changing identities.
    if (!ids.length) return;
    void Promise.all(ids.map(loadDeckPresentation))
      .then((presentations) => {
        if (active) setDeckSelections(presentations);
      })
      .catch((reason: unknown) => {
        if (active) {
          setArtworkWarning(
            reason instanceof Error ? reason.message : "Card artwork metadata is unavailable.",
          );
        }
      });
    return () => { active = false; };
  }, [deckVersionIdsKey, replay.cardCatalog]);

  if (!view) {
    return <div className="pixi-replay-error" role="alert">This replay has no playable frames.</div>;
  }

  const togglePlayback = () => {
    if (!playing && frameIndex >= lastFrame) onFrameIndexChange(0);
    setPlaying((current) => !current);
  };
  const seek = (frame: number) => {
    setPlaying(false);
    setSoundEpoch(value => value + 1);
    onFrameIndexChange(frame);
  };

  const playbackControls = <>
    {/* Shown by the table while its watch dock is folded. */}
    <span className="pixi-dock-summary"><i className={`watch-live-dot${playing ? '' : ' paused'}`} aria-hidden="true" />{playing ? 'Playing' : 'Paused'} · {frameIndex + 1} / {replay.frames.length} · {speed}×</span>
    <div className="pixi-playback-controls" role="group" aria-label="Replay playback">
    <button type="button" onClick={() => seek(0)} disabled={frameIndex === 0} aria-label="First frame">↤</button>
    <button type="button" onClick={() => seek(Math.max(0, frameIndex - 1))} disabled={frameIndex === 0} aria-label="Previous frame">Previous</button>
    <button type="button" className="primary" onClick={togglePlayback}>{playing ? "Pause" : "Play"}</button>
    <button type="button" onClick={() => seek(Math.min(lastFrame, frameIndex + 1))} disabled={frameIndex >= lastFrame} aria-label="Next frame">Next</button>
    <button type="button" onClick={() => seek(lastFrame)} disabled={frameIndex >= lastFrame} aria-label="Last frame">⇥</button>
    <label>Speed<select aria-label="Replay speed" value={speed} onChange={event => setSpeed(Number(event.target.value))}><option value="0.5">0.5×</option><option value="1">1×</option><option value="2">2×</option><option value="4">4×</option></select></label>
    <input aria-label="Replay frame" type="range" min="0" max={lastFrame} value={Math.min(frameIndex, lastFrame)} onChange={event => seek(Number(event.target.value))} />
    <span className="pixi-frame-count">{frameIndex + 1} / {replay.frames.length}</span>
  </div>
  </>;

  return (
    <section className="pixi-replay" aria-label="Pixi replay player">
      <div className="pixi-replay-stage">
        <ReplayPixiBoundary>
          <Suspense fallback={<div className="pixi-replay-loading" role="status">Loading Pixi replay…</div>}>
            <LocalPixiRenderer
              flags={flags}
              deckSelections={deckSelections}
              cardCatalog={replay.cardCatalog}
              matchContext={matchContext}
              matchup={String(replay.metadata.matchupId ?? replay.id)}
              mode="replay"
              spectatorPerspective={perspective}
              onSpectatorPerspectiveChange={setPerspective}
              soundEpoch={soundEpoch}
              playbackControls={playbackControls}
              directorViews={directorViews}
              frameIndex={Math.min(frameIndex, lastFrame)}
              onPlaybackRate={rateFor}
              onHold={holdFor}
              view={view}
              onAction={() => undefined}
              onExit={onExit ?? (() => undefined)}
            />
          </Suspense>
        </ReplayPixiBoundary>
        {artworkWarning && <div className="pixi-replay-warning" role="status">Artwork unavailable; replay continues with card names.</div>}
      </div>
      <ReplayCaption
        turn={state?.turnNumber}
        step={state?.step}
        decision={view.decision?.kind}
        action={selectedAction?.label ?? selectedAction?.id}
      />
      <ReplayRecorder replay={replay} frameIndex={frameIndex} lastFrame={lastFrame} playback={{ seek, play: rate => { setSpeed(rate); setPlaying(true); } }} />
    </section>
  );
}

export function ReplayCaption({ turn, step, decision, action }: {
  turn: unknown;
  step: unknown;
  decision: unknown;
  action: unknown;
}) {
  return (
    <div className="pixi-replay-caption">
      <span>Turn <b>{String(turn ?? "—")}</b></span>
      <span>Step <b>{stepLabel(step)}</b></span>
      <span>Decision <b>{decisionKindLabel(decision)}</b></span>
      <span>Action <b>{String(action ?? "—")}</b></span>
    </div>
  );
}
