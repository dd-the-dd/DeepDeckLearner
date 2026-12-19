import { useCallback, useEffect, useState } from 'react';
import type { Job, PositionFolder, PositionSummary, ProgrammaticAgent } from './api';
import { loadPositions, setPositionsFolder, startPosition } from './api';
import AgentPicker from './AgentPicker';
import { defaultAgentChoice } from './agent-choices';
import AsyncActionButton from './AsyncActionButton';
import EmptyState from './EmptyState';
import Notice from './Notice';
import { ParticipantKindPicker } from './ParticipantPicker';

type PositionSeat = { kind: 'human' | 'agent'; agentId: string };

/** "Turn limit: this turn" or "Turn limit: 3 turns" (both players' turns, this one included). */
export function turnLimitLabel(turnLimit?: number): string {
  return !turnLimit || turnLimit <= 1 ? 'This turn' : `${turnLimit} turns`;
}

/** The goal and turn limit of a position table, shown above the board. */
export function PositionBanner({ position }: { position: PositionSummary }) {
  return <div className="position-banner" role="note" aria-label="Position goal">
    <strong>{position.name}</strong>
    <span>{position.goal || 'No goal given'}</span>
    <small>Turn limit: {turnLimitLabel(position.turnLimit)}</small>
  </div>;
}

/** Play tab › Load a position: list the positions folder's files (docs/game-positions.md),
 * choose who plays each seat, and start a local table from the chosen position. */
export default function PositionLoader({ agents, engineUrl, ready, onStarted, onBack }: {
  agents: ProgrammaticAgent[];
  engineUrl: string;
  ready: boolean;
  onStarted: (job: Job) => void;
  onBack: () => void;
}) {
  const [folder, setFolder] = useState<PositionFolder | null>(null);
  const [path, setPath] = useState('');
  const [editing, setEditing] = useState(false);
  const [chosen, setChosen] = useState('');
  const fallbackAgent = defaultAgentChoice(agents)?.agent.id ?? agents[0]?.id ?? '';
  const [seats, setSeats] = useState<PositionSeat[]>([{ kind: 'human', agentId: '' }, { kind: 'agent', agentId: fallbackAgent }]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const next = await loadPositions();
      setFolder(next);
      setPath(next.folder ?? '');
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The positions could not be listed.');
    }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    // Agents arrive after the first render: give the agent seats the default agent once they do.
    setSeats(current => current.map(seat => seat.kind === 'agent' && !seat.agentId ? { ...seat, agentId: fallbackAgent } : seat));
  }, [fallbackAgent]);

  async function saveFolder() {
    setBusy(true);
    setError('');
    try {
      setFolder(await setPositionsFolder(path.trim()));
      setEditing(false);
      setChosen('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'This folder could not be used.');
    } finally {
      setBusy(false);
    }
  }

  async function start() {
    if (seats.some(seat => seat.kind === 'agent' && !seat.agentId)) { setError('Choose an agent for every AI seat.'); return; }
    setBusy(true);
    setError('');
    try {
      onStarted(await startPosition(chosen, seats.map(seat => seat.kind === 'agent' ? { kind: 'agent', agent_id: seat.agentId } : { kind: 'human' }), engineUrl));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The position could not be started.');
    } finally {
      setBusy(false);
    }
  }

  const positions = folder?.positions ?? [];
  const selected = positions.find(item => item.file === chosen && !item.error);
  const showForm = folder !== null && (editing || !folder.folder);
  return <div className="play-hub position-loader">
    <section className="setup-card competition-mode-bar"><div className="competition-actions"><button type="button" onClick={onBack}>← Play a game</button><strong>Load a position</strong></div></section>
    <section className="setup-card">
      <header className="feature-heading"><div><span className="section-kicker">Positions folder</span><h2>Start from a set position</h2><p>A position file sets the cards in each zone, life, the turn and the step (see the Learner's docs/game-positions.md). DeepDeck lists the .json files of a folder on this computer.</p></div></header>
      {folder === null && !error && <p role="status">Reading the positions folder…</p>}
      {showForm ? <form className="position-folder" onSubmit={event => { event.preventDefault(); void saveFolder(); }}>
        <label>Folder path<input value={path} placeholder="D:\My positions" onChange={event => setPath(event.target.value)} /></label>
        <AsyncActionButton type="submit" loading={busy} loadingLabel="Checking…" disabled={!path.trim()}>Use this folder</AsyncActionButton>
        {folder?.folder && <button type="button" onClick={() => { setEditing(false); setPath(folder.folder ?? ''); }}>Cancel</button>}
      </form> : folder?.folder && <p className="position-folder">Folder: <code>{folder.folder}</code> <button type="button" onClick={() => setEditing(true)}>Change folder</button> <button type="button" onClick={() => void refresh()}>Refresh</button></p>}
      {folder?.error && <Notice tone="warn">{folder.error}</Notice>}
    </section>
    {folder?.folder && !folder.error && <section className="seat-section">
      <header className="feature-heading"><div><span className="section-kicker">Positions</span><h2>Choose a position</h2></div></header>
      {!positions.length ? <EmptyState title="No position in this folder">Add .json position files to the folder, then refresh.</EmptyState>
        : <ul className="position-list" aria-label="Positions">{positions.map(item => <li key={item.file}>
          <label className={item.error ? 'invalid' : ''}>
            <input type="radio" name="position" value={item.file} checked={chosen === item.file} disabled={Boolean(item.error)} onChange={() => setChosen(item.file)} />
            <span><strong>{item.name}</strong>{item.error ? <Notice tone="error" as="small" role={false}>{item.error}</Notice> : <small>{item.goal || 'No goal given'} · Turn limit: {turnLimitLabel(item.turnLimit)}</small>}{item.description && !item.error && <small>{item.description}</small>}</span>
          </label>
        </li>)}</ul>}
      <div className="seat-grid seats-2">{seats.map((seat, index) => <article className={`seat-card ${seat.kind}`} key={index}>
        <header><span>Seat {index + 1}{index === 0 ? ' · plays the goal' : ''}</span><ParticipantKindPicker kind={seat.kind} onChange={kind => setSeats(current => current.map((item, at) => at === index ? { kind, agentId: kind === 'agent' ? item.agentId || fallbackAgent : '' } : item))} /></header>
        {seat.kind === 'agent' ? <AgentPicker ariaLabel={`Seat ${index + 1} agent`} agents={agents} agentId={seat.agentId} variants={false} onChange={choice => setSeats(current => current.map((item, at) => at === index ? { ...item, agentId: choice.agentId } : item))} />
          : <p className="muted">You play this seat.</p>}
      </article>)}</div>
      {error && <Notice tone="error">{error}</Notice>}
      <div className="launch-bar"><div><strong>{selected ? selected.name : 'Choose a position'}</strong><small>{selected ? `${selected.goal || 'No goal given'} · Turn limit: ${turnLimitLabel(selected.turnLimit)}` : 'Single game · not counted in statistics'}</small></div>
        <AsyncActionButton className="launch-button" loading={busy} loadingLabel="Preparing the position…" disabled={!ready || !selected} onClick={() => void start()}>Start position</AsyncActionButton></div>
    </section>}
    {error && !folder?.folder && <Notice tone="error">{error}</Notice>}
  </div>;
}
