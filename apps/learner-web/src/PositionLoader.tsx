import { useCallback, useEffect, useState } from 'react';
import type { Job, PositionFolder, PositionSeat, PositionSummary, ProgrammaticAgent } from './api';
import { browsePositionFolders, loadPositions, setPositionsFolder, startPosition } from './api';
import AgentPicker from './AgentPicker';
import { defaultAgentChoice } from './agent-choices';
import AsyncActionButton from './AsyncActionButton';
import EmptyState from './EmptyState';
import FolderPicker from './FolderPicker';
import Notice from './Notice';
import { ParticipantKindPicker } from './ParticipantPicker';
import { Icon, Pill } from './PlayIcons';

/** "This turn" or "3 turns" (both players' turns, this one included). */
export function turnLimitLabel(turnLimit?: number): string {
  return !turnLimit || turnLimit <= 1 ? 'This turn' : `${turnLimit} turns`;
}

const positionCount = (count: number) => count === 1 ? '1 position file' : `${count} position files`;

/** The star of a solved position, with who solved it in its label. */
export function SolvedStar({ solved }: { solved?: PositionSummary['solved'] }) {
  if (!solved || solved.player + solved.agent === 0) return <span className="position-star unsolved" aria-label="Not solved yet" />;
  const by = [solved.player ? `by you ${solved.player}×` : '', solved.agent ? `by an agent ${solved.agent}×` : ''].filter(Boolean).join(', ');
  return <span className={`position-star ${solved.player ? 'player' : 'agent'}`} role="img" aria-label={`Solved ${by}`} title={`Solved ${by}`}><Icon name="star" /></span>;
}

/** The next valid position after `file` in the folder's list order, if any. */
export function nextPosition(positions: PositionSummary[], file: string): PositionSummary | undefined {
  const index = positions.findIndex(item => item.file === file);
  return positions.slice(index + 1).find(item => !item.error);
}

/** At a position table: the goal and turn limit in one compact line, then Replay (the same
 * position and seats again) and Next (the folder's next position). When the game ends it
 * also says whether seat 1 solved it. */
export function PositionBanner({ position, seats, engineUrl, finished = false, winner, onStarted }: {
  position: PositionSummary;
  seats?: PositionSeat[];
  engineUrl?: string;
  finished?: boolean;
  /** The winning player id once the game ended (null: nobody, such as at the turn limit). */
  winner?: string | null;
  onStarted?: (job: Job) => void | Promise<void>;
}) {
  const [next, setNext] = useState<PositionSummary | undefined>();
  const [busy, setBusy] = useState<'' | 'replay' | 'next'>('');
  const [error, setError] = useState('');
  const playable = Boolean(seats?.length && engineUrl && onStarted);
  useEffect(() => {
    if (!playable) return;
    let active = true;
    void loadPositions().then(folder => { if (active) setNext(nextPosition(folder.positions, position.file)); }, () => undefined);
    return () => { active = false; };
  }, [playable, position.file]);
  async function start(kind: 'replay' | 'next', file: string) {
    if (!seats || !engineUrl || !onStarted) return;
    setBusy(kind); setError('');
    try { await onStarted(await startPosition(file, seats.map(({ kind: seatKind, agent_id }) => ({ kind: seatKind, ...(agent_id ? { agent_id } : {}) })), engineUrl)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The position could not be started.'); }
    finally { setBusy(''); }
  }
  const solved = finished && Boolean(winner) && winner === seats?.[0]?.playerId;
  return <div className={`position-banner${finished ? ' finished' : ''}`} role="region" aria-label="Position goal">
    {finished && <strong className={solved ? 'solved' : 'unsolved'}>{solved ? <><Icon name="star" /> Solved</> : 'Not solved'}</strong>}
    <span className="position-banner-text" title={`${position.name} · ${position.goal || 'No goal given'} · Turn limit: ${turnLimitLabel(position.turnLimit)}`}><strong>{position.name}</strong><span> · {position.goal || 'No goal given'} · </span><small>Turn limit: {turnLimitLabel(position.turnLimit)}</small></span>
    {playable && <span className="position-banner-actions">
      <AsyncActionButton type="button" className={finished ? 'primary-action' : undefined} loading={busy === 'replay'} loadingLabel="Starting…" disabled={Boolean(busy)} onClick={() => void start('replay', position.file)}><Icon name="replay" />Replay</AsyncActionButton>
      <AsyncActionButton type="button" loading={busy === 'next'} loadingLabel="Starting…" disabled={Boolean(busy) || !next} title={next ? `Next: ${next.name}` : 'This is the last position of the folder'} onClick={() => { if (next) void start('next', next.file); }}>Next →</AsyncActionButton>
    </span>}
    {error && <Notice tone="error" as="small">{error}</Notice>}
  </div>;
}

type SeatChoice = { kind: 'human' | 'agent'; agentId: string };

/** Play tab › Load a position: choose the positions folder, a position (docs/game-positions.md)
 * and who plays each seat, then start a local table from it. */
export default function PositionLoader({ agents, engineUrl, ready, onStarted, onBack }: {
  agents: ProgrammaticAgent[];
  engineUrl: string;
  ready: boolean;
  onStarted: (job: Job) => void;
  onBack: () => void;
}) {
  const [folder, setFolder] = useState<PositionFolder | null>(null);
  const [chosen, setChosen] = useState('');
  const fallbackAgent = defaultAgentChoice(agents)?.agent.id ?? agents[0]?.id ?? '';
  const [seats, setSeats] = useState<SeatChoice[]>([{ kind: 'human', agentId: '' }, { kind: 'agent', agentId: fallbackAgent }]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try { setFolder(await loadPositions()); setError(''); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The positions could not be listed.'); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    // Agents arrive after the first render: give the agent seats the default agent once they do.
    setSeats(current => current.map(seat => seat.kind === 'agent' && !seat.agentId ? { ...seat, agentId: fallbackAgent } : seat));
  }, [fallbackAgent]);

  /** The picker's choice; the server checks it again and lists only files directly inside. */
  async function saveFolder(path: string) {
    setFolder(await setPositionsFolder(path));
    setChosen('');
    setError('');
  }

  async function start() {
    if (seats.some(seat => seat.kind === 'agent' && !seat.agentId)) { setError('Choose an agent for every AI seat.'); return; }
    setBusy(true); setError('');
    try { onStarted(await startPosition(chosen, seats.map(seat => seat.kind === 'agent' ? { kind: 'agent', agent_id: seat.agentId } : { kind: 'human' }), engineUrl)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The position could not be started.'); }
    finally { setBusy(false); }
  }

  const positions = folder?.positions ?? [];
  const valid = positions.filter(item => !item.error);
  const selected = valid.find(item => item.file === chosen);
  const solvedCount = valid.filter(item => item.solved && item.solved.player + item.solved.agent > 0).length;
  const blocked = !ready ? 'Start the game engine from Play a game first.' : !selected ? 'Choose a position above.' : '';
  const picker = folder && <FolderPicker label="Folder" value={folder.folder} title="Choose the positions folder" browse={browsePositionFolders} countLabel={positionCount} onChoose={saveFolder} />;

  return <div className="play-hub position-loader">
    <section className="setup-card competition-mode-bar"><div className="competition-actions"><button type="button" onClick={onBack}>← Play a game</button><strong>Load a position</strong></div></section>
    <section className="setup-card">
      <div className="setup-strip">
        <div><span>1</span><strong>Folder</strong></div><i />
        <div><span>2</span><strong>Position</strong></div><i />
        <div><span>3</span><strong>Seats</strong></div>
      </div>
      <div className="position-setup">
        <header className="feature-heading"><div><span className="section-kicker">Positions folder</span><h2>Start from a set position</h2><p>Each file sets the cards in every zone, life, the turn and the step. Play it yourself, or seat an agent and watch it.</p></div></header>
        {folder === null && !error && <p role="status" className="muted">Reading the positions folder…</p>}
        {folder?.folder && <div className="position-folder">{picker}<button type="button" onClick={() => void refresh()}>Refresh</button></div>}
        {folder?.error && <Notice tone="warn">{folder.error}</Notice>}
      </div>
    </section>

    <section className="seat-section">
      <header className="feature-heading"><div><span className="section-kicker">Positions</span><h2>Choose a position</h2></div>{folder?.folder && <Pill state={valid.length ? 'ready' : 'quiet'}>{valid.length} positions · {solvedCount} solved</Pill>}</header>
      {folder && !folder.folder ? <EmptyState title="Choose a folder…" icon={<Icon name="cards" />} action={picker}>Pick the folder that holds your position files. DeepDeck ships none: see docs/game-positions.md for the format.</EmptyState>
        : folder?.folder && !positions.length ? <EmptyState title="No position in this folder" icon={<Icon name="cards" />} action={<button type="button" onClick={() => void refresh()}>Refresh</button>}>Add .json position files to the folder, or choose another one.</EmptyState>
        : positions.length > 0 && <div className="competition-table-scroll"><table className="positions-table">
          <thead><tr><th scope="col"><span className="sr-only">Choose</span></th><th scope="col">Position</th><th scope="col">Turn limit</th><th scope="col">Life</th><th scope="col"><span className="sr-only">Solved</span></th></tr></thead>
          <tbody>{positions.map(item => item.error
            ? <tr key={item.file} className="invalid"><td /><td><strong>{item.name}</strong><small>Cannot be used: {item.error}</small></td><td /><td /><td><Pill state="warn">Invalid</Pill></td></tr>
            : <tr key={item.file} className={item.file === chosen ? 'selected' : undefined} onClick={() => setChosen(item.file)}>
              <td><input type="radio" name="position" value={item.file} checked={item.file === chosen} onChange={() => setChosen(item.file)} aria-label={item.name} /></td>
              <td><strong>{item.name}</strong><small>{item.goal || 'No goal given'}</small></td>
              <td>{turnLimitLabel(item.turnLimit)}</td>
              <td>{item.players?.map((player, index) => <span key={index} className="position-life">{player.name || `Seat ${index + 1}`} <b>{player.life}</b></span>)}</td>
              <td><SolvedStar solved={item.solved} /></td>
            </tr>)}</tbody>
        </table></div>}

      {folder?.folder && valid.length > 0 && <>
        <div className="seat-grid seats-2">{seats.map((seat, index) => <article className={`seat-card ${seat.kind}`} key={index}>
          <header><span>Seat {index + 1}{index === 0 ? ' · plays the goal' : ''}</span><ParticipantKindPicker kind={seat.kind} onChange={kind => setSeats(current => current.map((item, at) => at === index ? { kind, agentId: kind === 'agent' ? item.agentId || fallbackAgent : '' } : item))} /></header>
          <div className="seat-avatar">{seat.kind === 'human' ? <span>YOU</span> : <Icon name="bot" />}</div>
          {seat.kind === 'agent' ? <AgentPicker ariaLabel={`Seat ${index + 1} agent`} agents={agents} agentId={seat.agentId} variants={false} onChange={choice => setSeats(current => current.map((item, at) => at === index ? { ...item, agentId: choice.agentId } : item))} />
            : <small>You play this seat with the position's cards.</small>}
        </article>)}</div>
        {error && <Notice tone="error">{error}</Notice>}
        <div className="launch-bar"><div><strong>{selected ? selected.name : 'Choose a position'}</strong><small>{blocked || `${selected?.goal || 'No goal given'} · Turn limit: ${turnLimitLabel(selected?.turnLimit)} · not counted in statistics`}</small></div>
          <AsyncActionButton className="launch-button" loading={busy} loadingLabel="Preparing the position…" disabled={Boolean(blocked)} onClick={() => void start()}><Icon name="play" />Start position</AsyncActionButton></div>
      </>}
      {error && !(folder?.folder && valid.length > 0) && <Notice tone="error">{error}</Notice>}
    </section>
  </div>;
}
