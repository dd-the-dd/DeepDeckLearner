import { Component, Suspense, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { lazyWithReload } from './stale-build';
import { loadJob, loadLocalCompetition, loadSavedReplay, type DeckPresentation, type Job, type LocalCompetition } from './api';
import { latestEngineView, type EngineView } from './LocalPixiTable';
import { replayFrameView } from './LocalPixiReplay';
import { liveSeats, useMatchContext } from './matchContext';
import { playerFlags, type LiveActivity } from './liveTable';
import Notice from './Notice';
import Pregame, { preparing, quizCards } from './Pregame';

const LocalPixiRenderer = lazyWithReload(() => import('./LocalPixiRenderer'));
const LIVE_SPEEDS = [.5, 1, 2, 4];
const terminal = (job: Job) => ['completed', 'failed', 'stopped'].includes(job.status);

class LiveTableBoundary extends Component<{children: ReactNode}, {failed: boolean}> {
  state = {failed: false};
  static getDerivedStateFromError() { return {failed: true}; }
  render() {
    if (this.state.failed) return <div role="alert" className="pixi-replay-error">
      <p>The live table could not be displayed. Viewing does not stop or restart the match. You can return to the app or retry this display.</p>
      <button type="button" onClick={() => this.setState({failed: false})}>Retry live display</button>
    </div>;
    return this.props.children;
  }
}

/** The last frame of a match: the whole match is over, not only one of its games. */
function matchFinished(view: EngineView): boolean {
  const match = (view as EngineView & { matchState?: { phase?: string } | null }).matchState;
  if (match) return match.phase === 'complete';
  const state = view.state;
  return Boolean(state?.outcome?.winner) || ['complete', 'completed', 'gameOver'].includes(String(state?.status ?? ''));
}

/** The job a tournament's viewer watches after `watched`: the next game of the same match, else
 * another match being played. A match with a human player is never followed: it has hidden hands.
 * `null` when none is live now; `sameMatch` false while the watched match still has games to play. */
export function nextTournamentJob(competition: LocalCompetition, watched: { jobId: string; matchId?: string | null }): { jobId: string | null; sameMatch: boolean } {
  const humans = new Set(competition.entrants.filter(entrant => entrant.kind === 'human').map(entrant => entrant.id));
  const live = competition.matches.filter(match => match.status === 'playing' && match.jobId && match.jobId !== watched.jobId && !match.players.some(player => player && humans.has(player)));
  const same = live.find(match => match.id === watched.matchId);
  const over = !['ready', 'playing'].includes(competition.matches.find(match => match.id === watched.matchId)?.status ?? 'done');
  return { jobId: (same ?? live[live.length - 1])?.jobId ?? null, sameMatch: Boolean(same) || over };
}

const NEXT_MATCH_DELAY_MS = 4000;
/** How long the viewer waits for the next game of the same match before it shows another match. */
const SAME_MATCH_PATIENCE_MS = 15_000;

/** `onFollow`: the viewer moved on to the tournament's next match (this job). */
export default function LiveMatchViewer({ initialJob, onClose, onFollow }: { initialJob: Job; onClose: () => void; onFollow?: (job: Job) => void }) {
  const [jobId, setJobId] = useState(initialJob.id);
  const [ended, setEnded] = useState(false);
  const [job, setJob] = useState(initialJob);
  const [view, setView] = useState<EngineView | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('Connecting to the match…');
  const [decks, setDecks] = useState<DeckPresentation[]>([]);
  const [perspective, setPerspective] = useState('global');
  const [soundEpoch, setSoundEpoch] = useState(0);
  const [paused, setPaused] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [buffered, setBuffered] = useState(0);
  const [bufferWarning, setBufferWarning] = useState('');
  // Who the Engine waits for, as of its newest frame; null while nothing is live.
  const [live, setLive] = useState<LiveActivity | null>(null);
  const lastFrameAt = useRef(0);
  const queue = useRef<EngineView[]>([]);
  const newest = useRef<EngineView | null>(null);
  const cursors = useRef(new Map<string, number>());
  const snapshotCursors = useRef(new Map<string, number>());
  const recoveryAttempts = useRef(new Map<string, number>());
  const recovered = useRef(new Set<string>());
  // Sessions whose final frame already arrived live: no saved tail to fetch.
  const streamedToEnd = useRef(new Set<string>());
  const sessions = useRef(new Map<number, string>());
  // The table waits behind the loading screen: no action plays unseen there.
  const [holding, setHolding] = useState(false);
  useEffect(() => {
    if (paused || holding) return;
    const timer = setInterval(() => {
      const next = queue.current.shift();
      if (next) {setView(next); setBuffered(queue.current.length);}
    }, 700 / speed);
    return () => clearInterval(timer);
  }, [paused, holding, speed]);
  const dialog = useRef<HTMLDialogElement>(null);
  const deckKey = JSON.stringify(job.details?.deckVersionIds ?? []);
  useEffect(() => {
    dialog.current?.showModal();
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { document.body.style.overflow = previous; };
  }, []);
  useEffect(() => {
    let active = true;
    const abort = new AbortController();
    const ids = [...new Set(JSON.parse(deckKey) as string[])];
    void Promise.all(ids.map(async (id) => {
      const response = await fetch(`/api/v1/catalog/decks/${encodeURIComponent(id)}/presentation`, { signal: abort.signal });
      if (!response.ok) return null;
      return response.json() as Promise<DeckPresentation>;
    })).then((results) => { if (active) setDecks(results.filter((item): item is DeckPresentation => Boolean(item))); }).catch(() => {});
    return () => { active = false; abort.abort(); };
  }, [deckKey]);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const abort = new AbortController();
    function receive(incoming: EngineView, streamed = true) {
      const positions = streamed ? cursors.current : snapshotCursors.current;
      const prior = positions.get(incoming.sessionId);
      if (prior !== undefined && incoming.revision <= prior) return;
      const safe = {...incoming, schemaVersion: 'mtg-game-session/v1', decision: null};
      positions.set(safe.sessionId, safe.revision);
      if (streamed && matchFinished(safe)) streamedToEnd.current.add(safe.sessionId);
      lastFrameAt.current = Date.now();
      if (!newest.current) setView(safe);
      else queue.current.push(safe);
      newest.current = safe;
      if (queue.current.length > 2000) {
        queue.current.splice(0, queue.current.length - 2000);
        setBufferWarning('The viewing buffer reached its memory limit. Older pending frames were skipped; the saved replay is the complete source.');
      }
      setBuffered(queue.current.length);
    }
    async function recoverCompleted(observed: Job) {
      const details = observed.details;
      const completed = details?.completed ?? 0;
      const models = [...(details?.agents ?? []), ...(details?.seats ?? []).map(s => s.agentId), observed.model_id ?? ''];
      const model = models.find(id => id.startsWith('programmatic-'));
      if (!details?.batchId || !model) return true;
      for (const [index, session] of sessions.current) {
        if (index > completed || recovered.current.has(session)) continue;
        if (streamedToEnd.current.has(session)) { recovered.current.add(session); continue; }
        try {
          const id = `batch-${details.batchId}-${String(index).padStart(4, '0')}`;
          const replay = await loadSavedReplay(model, id);
          if (!active) return false;
          replay.frames.forEach((frame, i) => {
            const sequence = frame.spectatorSequence;
            const restored = replayFrameView(replay, i);
            if (typeof sequence === 'number' && restored) receive({...restored, sessionId: session, revision: sequence});
          });
          recovered.current.add(session);
        } catch {
          const attempts = (recoveryAttempts.current.get(session) ?? 0) + 1;
          recoveryAttempts.current.set(session, attempts);
          if (active) setBufferWarning('The saved match tail is temporarily unavailable. Available buffered actions continue playing.');
          // Keep match order while retrying. Never append an older tail after a newer match.
          if (attempts < 3) return false;
          recovered.current.add(session);
        }
      }
      return true;
    }
    async function poll() {
      let finished = false;
      // Said again by each read of the running game; any other way out leaves nothing to wait for.
      let waitingFor: LiveActivity | null = null;
      try {
        const observed = await loadJob(jobId);
        if (!active) return;
        setJob(observed); finished = terminal(observed);
        const details = observed.details;
        // Opened after a game ended: nothing is live, so show the last finished
        // game from its saved replay instead of an empty table.
        const nothingLive = finished || !details?.sessionId || details.sessionStatus === 'finished';
        const lastFinished = details?.completed ?? 0;
        if (nothingLive && !newest.current && !sessions.current.size && lastFinished > 0) sessions.current.set(lastFinished, `saved-game-${lastFinished}`);
        const recoveredTail = await recoverCompleted(observed);
        if (!active) return;
        if (!recoveredTail) { finished = false; return; }
        if (finished) { setNotice(observed.status === 'failed' ? 'The match stopped with an error. Check its diagnostic recording in Replays.' : observed.status === 'stopped' ? 'The session was stopped. Any saved recording is in Replays.' : 'Session finished. The recording is available in Replays.'); setError(''); setEnded(true); return; }
        if (!details?.sessionId || details.sessionStatus === 'finished') { setNotice(newest.current ? 'Game finished · showing its saved replay. The next game appears here when it starts.' : 'Waiting for the next match…'); setError(''); return; }
        const base = new URL(details.engineUrl || 'http://127.0.0.1:8787');
        if (!['http:', 'https:'].includes(base.protocol) || !['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname) || base.username) throw new Error('Only your local Engine can be watched here.');
        sessions.current.set(details.currentMatchIndex ?? 1, details.sessionId);
        const sessionUrl = `${base.href.replace(/\/$/, '')}/game/sessions/${encodeURIComponent(details.sessionId).replace(/%3A/gi, ':')}`;
        for (let page = 0; page < 4; page++) {
          const cursor = cursors.current.get(details.sessionId);
          const feed = await fetch(`${sessionUrl}/spectator${cursor === undefined ? newest.current ? '/0' : '' : `/${cursor}`}`, {signal: abort.signal});
          if (!active) return;
          if (!feed.ok) break;
          const packet = await feed.json();
          if (Array.isArray(packet.frames) && packet.frames.length) {
            if (packet.truncated) setBufferWarning('Some live frames expired before they could be received. The saved replay may contain the missing actions.');
            for (const frame of packet.frames) receive({...frame, sessionId: details.sessionId, revision: frame.sequence});
            waitingFor = { activity: packet.activity, lastFrameAt: lastFrameAt.current };
            setNotice('Live · buffered, read-only spectator'); setError('');
            if (packet.hasMore && page < 3) continue;
            return;
          }
          if (Array.isArray(packet.frames) && newest.current) {
            waitingFor = { activity: packet.activity, lastFrameAt: lastFrameAt.current };
            return;
          }
          break;
        }
        const response = await fetch(sessionUrl, { signal: abort.signal });
        if (!active) return;
        if (response.status === 404) { setNotice('The match ended. Waiting for the next one…'); setError(''); return; }
        if (!response.ok) throw new Error(`The live table could not be read (${response.status}).`);
        const incoming = await response.json() as EngineView;
        if (!active) return;
        // Discard all actionable decisions before handing this state to Pixi.
        const accepted = latestEngineView(newest.current?.sessionId === incoming.sessionId ? newest.current : null, incoming);
        if (accepted) receive(accepted, false);
        waitingFor = { activity: undefined, lastFrameAt: lastFrameAt.current };
        setNotice('Live · read-only spectator · basic snapshot stream'); setError('');
      } catch (reason) { if (active) setError(reason instanceof Error ? reason.message : 'The live connection was interrupted.'); }
      finally { if (active) setLive(waitingFor); if (active && !finished) timer = setTimeout(() => void poll(), 750); }
    }
    void poll();
    return () => { active = false; clearTimeout(timer); abort.abort(); };
  }, [jobId]);
  // A tournament plays each game or match in its own job: once this one is over and its last
  // actions were shown, watch the next one with the same view settings.
  const competitionId = job.details?.competitionId;
  const matchId = job.details?.competitionMatchId;
  const pausedRef = useRef(paused);
  pausedRef.current = paused;
  const followRef = useRef(onFollow);
  followRef.current = onFollow;
  useEffect(() => {
    if (!ended || !competitionId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let shownAt = 0;
    async function follow() {
      try {
        if (queue.current.length || pausedRef.current) return;
        shownAt ||= Date.now();
        const competition = await loadLocalCompetition(competitionId!);
        const next = nextTournamentJob(competition, { jobId, matchId });
        if (!active) return;
        if (next.jobId && (next.sameMatch || Date.now() - shownAt > SAME_MATCH_PATIENCE_MS)) {
          const following = await loadJob(next.jobId);
          if (!active) return;
          for (const seen of [cursors, snapshotCursors, recoveryAttempts, recovered, streamedToEnd, sessions]) seen.current.clear();
          setEnded(false); setBufferWarning(''); setJob(following); setJobId(following.id);
          followRef.current?.(following);
          return;
        }
        setNotice(competition.status === 'completed' ? 'The tournament is over. Every recording is in Replays.' : 'Match finished. The next one appears here when it starts.');
        if (competition.status === 'completed') active = false;
      } catch { /* The next pass asks again. */ }
      finally { if (active) timer = setTimeout(() => void follow(), 1500); }
    }
    timer = setTimeout(() => void follow(), NEXT_MATCH_DELAY_MS);
    return () => { active = false; clearTimeout(timer); };
  }, [ended, competitionId, matchId, jobId]);
  const matchup = job.details?.matchup || job.details?.deckNames?.join(' vs ') || job.label;
  // Seats change only with the match: key them by the players and the job's seats, not by each frame.
  const playerIds = (view?.state?.players ?? []).map(player => player.id).join('|');
  const details = job.details;
  const seatKey = JSON.stringify([playerIds, details?.deckVersionIds ?? [], details?.participantNames ?? [], details?.humanPlayerIds ?? [], (details?.seats ?? []).map(seat => seat.name ?? '')]);
  const seats = useMemo(() => {
    const [ids, deckVersionIds, participantNames, humanPlayerIds, names] = JSON.parse(seatKey) as [string, string[], string[], string[], string[]];
    return liveSeats({ deckVersionIds, participantNames, humanPlayerIds, seats: names.map(name => ({ agentId: '', name })) }, ids.split('|').filter(Boolean));
  }, [seatKey]);
  const matchContext = useMatchContext(seats, { competition: job.details?.competitionId, match: job.details?.competitionMatchId });
  const currentView = view;
  // Before the first card: one loading screen until the last agent has studied its deck.
  const preparation = preparing(details);
  const flags = playerFlags(details);
  const watched = currentView as { state?: { turnNumber?: number }; matchState?: { gameNumber?: number } } | null;
  const beforeFirstCard = !watched || (watched.matchState?.gameNumber ?? 1) === 1 && (watched.state?.turnNumber ?? 1) <= 1;
  const pregame = !terminal(job) && beforeFirstCard && (Boolean(preparation) || !currentView && !details?.sessionId && !details?.completed);
  useEffect(() => { setHolding(pregame); }, [pregame]);
  const guessed = useMemo(() => quizCards(decks), [decks]);
  const players = (details?.deckNames ?? []).map((deck, index) => ({ name: details?.participantNames?.[index] ?? `Player ${index + 1}`, deck, flag: flags[details?.playerIds?.[index] ?? ''] }));
  // The wait is the game's own, ahead of the actions still to show; a paused view waits for no one.
  const awaited = useMemo(() => live && !paused ? { ...live, behind: buffered } : null, [live, paused, buffered]);
  const jumpToLive = () => {queue.current = []; setBuffered(0); setSoundEpoch(value => value + 1); setView(newest.current);};
  const speedKeys = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.key === 'ArrowRight' || event.key === 'ArrowUp' ? 1 : event.key === 'ArrowLeft' || event.key === 'ArrowDown' ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const index = Math.min(LIVE_SPEEDS.length - 1, Math.max(0, LIVE_SPEEDS.indexOf(speed) + step));
    setSpeed(LIVE_SPEEDS[index]);
    (event.currentTarget.children[index] as HTMLElement | undefined)?.focus();
  };
  const playbackControls = <>
    {/* Shown by the table while its watch dock is folded. */}
    <span className="pixi-dock-summary"><i className={`watch-live-dot${paused ? ' paused' : ''}`} aria-hidden="true" />{paused ? 'Paused' : 'Live'} · {speed}× · {buffered} buffered</span>
    <div className="pixi-playback-controls watch-playback" role="group" aria-label="Live playback">
      <button type="button" className="watch-icon-button" aria-label={paused ? 'Resume viewing' : 'Pause viewing'} title={paused ? 'Resume viewing' : 'Pause viewing'} onClick={() => setPaused(value => !value)}><span aria-hidden="true">{paused ? '▶' : '❚❚'}</span></button>
      <div className="watch-segmented" role="radiogroup" aria-label="Live playback speed" onKeyDown={speedKeys}>
        {LIVE_SPEEDS.map(value => <button key={value} type="button" role="radio" aria-checked={speed === value} tabIndex={speed === value ? 0 : -1} title={`Play at ${value}× speed`} onClick={() => setSpeed(value)}>{value}×</button>)}
      </div>
      <span className="watch-badge" title="Actions received from the match and not shown yet">{buffered} actions buffered</span>
      <button type="button" className="watch-live-button" disabled={!buffered} title="Skip the buffered actions and show the latest one" onClick={jumpToLive}>Jump to live</button>
    </div>
  </>;
  return <dialog className="replay-theater live-match-theater" ref={dialog} aria-labelledby="live-match-title" onCancel={(event) => { event.preventDefault(); onClose(); }}>
    {/* One slim bar, so the table gets the height: back, matchup, live status and progress. */}
    <header className="replay-theater-header live-theater-bar"><button type="button" className="secondary-action" onClick={onClose} title="Leaving this viewer does not stop the batch. New matches appear automatically.">← Back to app</button><div><small>{terminal(job) ? 'Finished' : 'Live on this computer'} · {job.details?.currentMatchIndex ? `Match ${job.details.currentMatchIndex} / ${job.details.total ?? '?'}` : 'Preparing match'}</small><h2 id="live-match-title" title={matchup}>{matchup}</h2></div><span className="live-view-notice" role="status">{notice}</span><span className="live-view-progress">{job.details?.completed ?? 0}/{job.details?.total ?? 1} completed</span></header>
    {error && <Notice tone="error">{error} Retrying without affecting play.</Notice>}
    {bufferWarning && <p className="muted" role="status">{bufferWarning}</p>}
    <div className="replay-stage"><LiveTableBoundary>{pregame ? <Pregame players={players} cards={guessed} preparation={preparation} vote /> : currentView ? <Suspense fallback={<p className="stage-loading">Loading the visual table…</p>}><LocalPixiRenderer live={awaited} flags={flags} deckSelections={decks} matchContext={matchContext} playing={!paused} matchup={matchup} mode="replay" spectatorPerspective={perspective} onSpectatorPerspectiveChange={setPerspective} soundEpoch={soundEpoch} playbackControls={playbackControls} view={currentView} onAction={() => {}} onExit={onClose} /></Suspense> : <p className="stage-loading">{notice}</p>}</LiveTableBoundary></div>
  </dialog>;
}
