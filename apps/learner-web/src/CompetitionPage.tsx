import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import AsyncActionButton from './AsyncActionButton';
import { BracketStage, RoundRobinMatrix } from './CompetitionBracket';
import { Fold, PartError, ReplayIcon, Skeleton, seatScore } from './CompetitionParts';
import CompetitionRounds, { InterruptedAttempts, MatchRow, isHumanMatch, type MatchActions } from './CompetitionRounds';
import CompetitionStandings from './CompetitionStandings';
import ConfirmPanel from './ConfirmPanel';
import Notice from './Notice';
import { MATCH_LIMITS, matchLimitLabel } from './PlaySettings';
import { EntrantBadge } from './PlayerPortrait';
import { ApiError, competitionPartPath, controlLocalCompetition, deleteLocalCompetition, disqualifyCompetitionEntrant, endCompetitionMatch, loadCompetitionPart, loadJob, retryCompetitionMatch, setCompetitionMatchLimit, setCompetitionParallelMatches, watchRoute,
  type CompetitionBracketPart, type CompetitionCard, type CompetitionEntrant, type CompetitionMatch, type CompetitionOverview, type CompetitionTables, type Job, type LocalCompetition } from './api';
import { STAGE_LABEL, competitionLabel, isPlayoff, roundName } from './competition-labels';
import { useCompetitionPart, useSections } from './competition-page-state';
import { useSiteShowcase } from './SiteShowcase';
import { formatLabel } from './deck-search';
import './competition-page.css';

/** Live matches (or matches in error) on screen before "Show all". */
const LIVE_ROWS = 4;
const MATRIX_OPEN_UP_TO = 8;
type Decision = { match: string; place: string; winner?: string | null } | { entrant: string };

const seconds = (values: number[]) => values.length > 1 ? `${values[0]}–${values[values.length - 1]} s` : `${values[0]} s`;
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "Top 8, single elimination, best of 3 matches". */
function playoffsLabel(overview: CompetitionOverview): string {
  const { playoffs } = overview;
  if (!playoffs) return '';
  const field = overview.type === 'single' || overview.type === 'double' ? '' : `top ${playoffs.size}, `;
  return `${field}${playoffs.elimination} elimination${playoffs.bestOf > 1 ? `, best of ${playoffs.bestOf} matches` : ''}`;
}

function Facts({ overview }: { overview: CompetitionOverview }) {
  const limit = overview.playSettings.matchTimeoutSeconds;
  const facts: Array<[string, ReactNode]> = [
    ['Format', `${formatLabel(overview.format ?? 'legacy')} · ${overview.gamesPerMatch > 1 ? `best of ${overview.gamesPerMatch}` : 'single games'}`],
    ['Players', `${overview.entrantCount}${overview.disqualifiedCount ? ` (${overview.disqualifiedCount} disqualified)` : ''}`],
    ...(overview.playoffs ? [['Playoffs', playoffsLabel(overview)] as [string, ReactNode]] : []),
    ...(overview.thinkingSeconds.length ? [['Agents', `up to ${seconds(overview.thinkingSeconds)} per decision`] as [string, ReactNode]] : []),
    ...(overview.status !== 'completed' ? [['At once', plural(overview.parallelMatches ?? 1, 'match', 'matches')], ['Time limit', limit ? `${matchLimitLabel(String(limit)).replace('minutes', 'min').replace('minute', 'min')} per match` : 'none']] as Array<[string, ReactNode]> : []),
  ];
  return <dl className="competition-facts">{facts.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}

function Details({ overview }: { overview: CompetitionOverview }) {
  const { parameters: p, playSettings: s } = overview;
  const rows: Array<[string, ReactNode]> = [
    ['Tournament', competitionLabel(overview.type)],
    ['Created', new Date(overview.createdAt).toLocaleString()],
    ['Seed', `${s.firstSeed}${s.seedSource === 'random' ? ' (drawn at random)' : ''}`],
    ['AI rhythm', s.aiSpeed], ['Turn limit per game', s.maxTurns],
    ...(overview.playoffs ? [
      ['Playoff pairings', p.reseed ? 'Reseeded after every round: the best surviving seed plays the worst.' : 'Fixed bracket: every winner already knows its next table.'],
      ['Better seed', p.seedAdvantage ? 'Starts the first game of a playoff match.' : 'No advantage.'],
      ...((p.playoffWins ?? 1) > 1 ? [['Playoff series', `First to ${p.playoffWins} match wins. Each match is recorded separately.`]] : []),
    ] as Array<[string, ReactNode]> : []),
    ['Tiebreakers', p.officialTiebreakers ? 'Official Magic tiebreakers (33% floor).' : 'Game percentage first, real percentages (no 33% floor).'],
    ...(overview.type.startsWith('swiss') || overview.type === 'loss_limit' ? [['Pairings', 'Repeat opponents are avoided first, then score differences. This is not an EventLink-certified pairing system.'] as [string, ReactNode]] : []),
  ];
  return <dl className="competition-detail-list">{rows.map(([name, value]) => value === undefined || value === null ? null : <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}

/** The round being played and how far it is. */
function Progress({ overview }: { overview: CompetitionOverview }) {
  const current = overview.currentRound && overview.rounds.find(r => r.stage === overview.currentRound!.stage && r.round === overview.currentRound!.round);
  if (!current || overview.status === 'completed') return null;
  const planned = overview.plannedRounds[current.stage];
  const name = roundName(overview, current.stage, current.round);
  return <div className="competition-progress"><strong>{/\d$/.test(name) && planned ? `${name} of ${planned}` : name}</strong>
    <div role="progressbar" aria-label={`${name}: matches played`} aria-valuemin={0} aria-valuemax={current.total} aria-valuenow={current.done}><i style={{ width: `${current.total ? current.done / current.total * 100 : 0}%` }} /><i className="is-playing" style={{ width: `${current.total ? current.playing / current.total * 100 : 0}%` }} /></div>
    <span>{current.done} of {current.total} played · {current.playing} playing · {current.waiting + current.errors} left</span></div>;
}

/** The page of one competition: what is happening now first, everything else one click away.
 * It follows one small answer (the overview) and reads each other part when it is open. */
export default function CompetitionPage({ id, preview, english, onEnglish, onBack, onDeleted, onWatch, onReplays }: {
  id: string; preview?: CompetitionCard; english: boolean; onEnglish: (on: boolean) => void; onBack: () => void; onDeleted: (id: string) => void; onWatch: (job: Job) => void; onReplays: (id?: string) => void;
}) {
  const [overview, setOverview] = useState<CompetitionOverview | null>(null);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState(false);
  const [stream, setStream] = useState(0);
  const [panel, setPanel] = useState<'' | 'settings' | 'details'>('');
  const [allLive, setAllLive] = useState(false);
  const [allErrors, setAllErrors] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [needsForce, setNeedsForce] = useState(false);
  /** The match being ended (with the chosen outcome), or the entrant being disqualified. */
  const [decision, setDecision] = useState<Decision | null>(null);
  const [deciding, setDeciding] = useState(false);
  const [decisionError, setDecisionError] = useState('');
  const { isOpen, toggle } = useSections(id);
  const requestEpoch = useRef(0);
  const controlPending = useRef(false);
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  useEffect(() => {
    let active = true;
    const stale = new Error('stale');
    // A read started before a pause/resume must not overwrite its confirmed answer.
    const load = async () => { const epoch = requestEpoch.current; const value = await loadCompetitionPart<CompetitionOverview>(id, 'overview'); if (epoch !== requestEpoch.current) throw stale; return value; };
    // Progress is pushed over the page's live socket (short polls if it is down).
    const stop = watchRoute(competitionPartPath(id, 'overview'), 2000, load, raw => raw as CompetitionOverview,
      value => { if (active && !controlPending.current) { setOverview(value); setLoadError(''); } },
      reason => { if (active && reason !== stale) setLoadError(reason.message || 'The competition could not be loaded.'); });
    return () => { active = false; stop(); };
  }, [id, stream]);

  const entrants = useCompetitionPart<{ entrants: CompetitionEntrant[] }>(id, 'entrants', overview?.versions.entrants);
  const tables = useCompetitionPart<CompetitionTables>(id, 'standings', overview?.versions.standings);
  const people = useMemo(() => new Map([...(overview?.people ?? []), ...(entrants.value?.entrants ?? [])].map(p => [p.id, english && p.persona?.englishName ? { ...p, name: p.persona.englishName } : p])), [overview?.people, entrants.value, english]);

  /** The confirmed answer of an action, then a fresh read of everything it changed. */
  function confirmed(updated: LocalCompetition) {
    if (!mounted.current) return;
    const { status, error, parallelMatches, playSettings, activeJobId } = updated;
    setOverview(current => current && { ...current, status, error, parallelMatches, activeJobId, playSettings: { ...current.playSettings, ...playSettings } });
  }
  /** One change at a time; reads started before it are ignored. Returns what went wrong. */
  async function change(action: () => Promise<LocalCompetition>, failure: string): Promise<string> {
    if (controlPending.current) return 'Another change is still being saved.';
    controlPending.current = true;
    requestEpoch.current += 1;
    try { confirmed(await action()); return ''; }
    catch (reason) { return reason instanceof Error ? reason.message : failure; }
    finally {
      requestEpoch.current += 1;
      controlPending.current = false;
      if (mounted.current) setStream(n => n + 1);
    }
  }
  async function act(action: () => Promise<LocalCompetition>, failure: string) {
    setActionError('');
    const problem = await change(action, failure);
    if (mounted.current && problem) setActionError(problem);
  }
  async function control(action: 'pause' | 'resume') {
    if (controlPending.current) return;
    setBusy(true); setActionError('');
    const problem = await change(() => controlLocalCompetition(id, action), 'Could not update competition.');
    if (!mounted.current) return;
    if (problem) setActionError(`${problem} The change is not confirmed. Check the current status before retrying.`);
    setBusy(false);
  }
  const openDecision = (value: Decision | null) => { setDecision(value); setDecisionError(''); };
  async function decide() {
    if (!decision) return;
    if ('match' in decision && decision.winner === undefined) { setDecisionError('Choose how this match ends.'); return; }
    setDeciding(true); setDecisionError('');
    const problem = await change(() => 'match' in decision ? endCompetitionMatch(id, decision.match, decision.winner ?? null) : disqualifyCompetitionEntrant(id, decision.entrant), 'The change is not confirmed. Check the competition before retrying.');
    if (!mounted.current) return;
    if (problem) setDecisionError(problem); else setDecision(null);
    setDeciding(false);
  }
  async function remove(force: boolean) {
    setDeleting(true); setDeleteError('');
    try {
      await deleteLocalCompetition(id, force);
      if (mounted.current) onDeleted(id);
    } catch (reason) {
      if (!mounted.current) return;
      if (reason instanceof ApiError && reason.status === 409) {
        setNeedsForce(true);
        setDeleteError('A player is playing a match of this competition. Finish or leave that match, or stop it to delete anyway.');
      } else setDeleteError(`${reason instanceof Error ? reason.message : 'The competition could not be deleted.'} Nothing was deleted if the competition is still listed.`);
      setDeleting(false);
    }
  }
  async function watch(jobId: string) {
    try { const job = await loadJob(jobId); if (mounted.current) onWatch(job); }
    catch (reason) { if (mounted.current) setActionError(reason instanceof Error ? reason.message : 'Could not open the live match.'); }
  }

  const site = useSiteShowcase(overview, people);
  const over = overview?.status === 'completed' || overview?.status === 'deleting';
  /** Under a match: how should it end? Nothing changes before the confirmation. */
  const endPanel = (m: CompetitionMatch, place: string) => decision && 'match' in decision && decision.match === m.id && decision.place === place ? <ConfirmPanel className="end-match-panel" title="End this match now?" confirmLabel="End match" busyLabel="Ending…" busy={deciding} error={decisionError || undefined} onConfirm={() => void decide()} onCancel={() => openDecision(null)}>
    <p>{m.status === 'playing' ? 'The running game stops; what was played stays in Replays. ' : ''}The competition goes on.</p>
    {m.players.filter((p): p is string => !!p).map(p => <label key={p}><input type="radio" name={`end-${m.id}`} checked={decision.winner === p} onChange={() => setDecision({ ...decision, winner: p })} /> {people.get(p)?.name} wins</label>)}
    {!isPlayoff(m.stage) && <label><input type="radio" name={`end-${m.id}`} checked={decision.winner === null} onChange={() => setDecision({ ...decision, winner: null })} /> No result: no points for anybody</label>}
  </ConfirmPanel> : null;
  const actions: MatchActions = {
    people, site, canEnd: !!overview && !over, endPanel, onEnd: (m, place) => openDecision({ match: m.id, place }),
    onWatch: jobId => void watch(jobId), onReplays, onRetry: matchId => void act(() => retryCompetitionMatch(id, matchId), 'Could not retry the match.'),
  };

  const back = <button type="button" className="competition-back" onClick={onBack}>← All competitions</button>;
  const problems = <>
    {loadError && <Notice tone="error" onRetry={() => { setLoadError(''); setStream(n => n + 1); }} retryLabel="Retry loading" retryDisabled={busy}>{loadError} {overview ? 'Previously loaded results remain visible.' : 'The competition could not be loaded. You can retry or return to the list.'} Retrying automatically.</Notice>}
    {actionError && <Notice tone="error" onDismiss={() => setActionError('')}>{actionError}</Notice>}
  </>;
  if (!overview) return <div className="competition-page">
    <header className="competition-header">{back}<div className="competition-title"><h2>{preview?.name ?? 'Competition'}</h2>{preview && <span className={`competition-status ${preview.status}`}>{preview.status}</span>}</div>{!loadError && <Skeleton label="competition" rows={2} height={18} />}</header>
    {problems}
    {!loadError && <div className="competition-now"><section className="setup-card competition-panel"><div className="panel-heading"><h3>Now playing</h3></div><Skeleton label="live matches" rows={2} height={58} /></section>
      <section className="setup-card competition-panel"><div className="panel-heading"><h3>Standings</h3></div><Skeleton label="standings" rows={8} /></section></div>}
  </div>;

  const canDisqualify = !over && overview.format !== 'commander' && overview.entrantCount - overview.disqualifiedCount > 1;
  const live = overview.liveMatches;
  const errors = overview.errorMatches;
  const qualifying = overview.rounds.filter(r => !isPlayoff(r.stage));
  const expanded = isOpen('standings');
  const where = (m: CompetitionMatch) => roundName(overview, m.stage, m.round);
  const togglePanel = (name: 'settings' | 'details') => setPanel(current => current === name ? '' : name);
  const running = overview.status === 'running' || overview.status === 'pausing';
  const bracket = overview.playoffs && <Playoffs overview={overview} tables={tables.value} actions={actions} open={isOpen('bracket', overview.playoffs.started)} onToggle={open => toggle('bracket', open)} />;
  return <div className="competition-page">
    <header className="competition-header">
      {back}
      <div className="competition-title"><h2>{overview.name}</h2><span className={`competition-status ${overview.status}`}>{overview.status}</span></div>
      <div className="competition-controls">
        {overview.status === 'running' && <AsyncActionButton loading={busy} loadingLabel="Pausing…" title="The matches being played finish first" onClick={() => void control('pause')}>Pause</AsyncActionButton>}
        {(overview.status === 'paused' || overview.status === 'pausing') && <AsyncActionButton className={overview.status === 'paused' ? 'primary-action' : undefined} loading={busy} loadingLabel={overview.parameters.manualStart ? 'Starting…' : 'Resuming…'} onClick={() => void control('resume')}>{overview.parameters.manualStart ? 'Start next match' : 'Resume'}</AsyncActionButton>}
        <button type="button" aria-expanded={panel === 'settings'} onClick={() => togglePanel('settings')}>Settings</button>
        <button type="button" aria-expanded={panel === 'details'} onClick={() => togglePanel('details')}>Details</button>
      </div>
      {overview.champion && <p className="competition-champion">Winner · {people.get(overview.champion)?.name}</p>}
      <Progress overview={overview} />
      <Facts overview={overview} />
      {overview.status === 'pausing' && <p className="panel-note" role="status">Finishing the current match before pausing…</p>}
      {panel === 'details' && <section className="competition-drawer" aria-label="Details"><Details overview={overview} /></section>}
      {panel === 'settings' && <section className="competition-drawer competition-settings" aria-label="Settings">
        {!over && !overview.hasHumans && <label>Matches at once
          <select aria-label="Matches at once" value={overview.parallelMatches ?? 1} onChange={event => { const n = Number(event.target.value); void act(() => setCompetitionParallelMatches(id, n), 'Could not change the parallel matches.'); }}>{[1, 2, 3, 4, 5, 6, 7, 8].map(n => <option key={n} value={n}>{n}</option>)}</select>
          <small>Fewer is smoother: each match gets more of the Engine. Running matches always finish.</small></label>}
        {!over && overview.playSettings.matchTimeoutSeconds && <label>Time per match
          <select aria-label="Time per match" value={String(overview.playSettings.matchTimeoutSeconds)} onChange={event => { const limit = Number(event.target.value); void act(() => setCompetitionMatchLimit(id, limit), 'Could not change the time per match.'); }}>{[...new Set([...MATCH_LIMITS, String(overview.playSettings.matchTimeoutSeconds)])].map(value => <option key={value} value={value}>{matchLimitLabel(value)}</option>)}</select>
          <small>A match still going after this is stopped. For the matches that start from now on.</small></label>}
        <div className="competition-settings-actions">
          {overview.hasTranslations && <button type="button" aria-pressed={english} title="Each AI player is named in a language of their country" onClick={() => onEnglish(!english)}>{english ? 'Show original names' : 'Show names in English'}</button>}
          <button type="button" onClick={() => onReplays()}>Open saved replays</button>
          {!confirmDelete && overview.status !== 'deleting' && <button type="button" className="danger subtle" onClick={() => { setConfirmDelete(true); setDeleteError(''); setNeedsForce(false); }}>Delete</button>}
        </div>
        {confirmDelete && <ConfirmPanel title={`Delete “${overview.name}”?`} confirmLabel={needsForce ? 'Stop the match and delete' : 'Delete permanently'} busyLabel="Deleting…" busy={deleting} error={deleteError || undefined}
          onConfirm={() => void remove(needsForce)} onCancel={() => { setConfirmDelete(false); setDeleteError(''); setNeedsForce(false); }}>
          <p>This cannot be undone. The competition, its bracket, its standings and its match history are deleted{running ? ', and its running matches are stopped' : ''}. Replays of finished games, favourites and statistics are kept.</p>
        </ConfirmPanel>}
      </section>}
    </header>
    {problems}
    {overview.error && <Notice tone="error">Competition paused: {overview.error} Completed matches are preserved.{!(errors.length && errors.every(m => m.attempts?.at(-1)?.error?.includes('ran out of memory'))) && ' Resume retries only an unfinished match.'}</Notice>}
    <PartError what="players" error={entrants.error} stale={!!entrants.value} retry={entrants.retry} />
    {over && bracket}
    <div className={`competition-now ${expanded || over ? 'is-stacked' : ''}`}>
      {(!over || !!errors.length) && <div className="competition-now-main">
        {!over && <section className="setup-card competition-panel" aria-label="Now playing"><div className="panel-heading"><h3>Now playing</h3>{live.length > 0 && <span className="panel-count">{live.length}</span>}</div>
          {live.length ? <ul className="match-rows">{(allLive ? live : live.slice(0, LIVE_ROWS)).map(m => <MatchRow key={m.id} match={m} place="live" actions={actions} context={where(m)} lead />)}</ul>
            : <p className="panel-note">{overview.status === 'paused' ? (overview.parameters.manualStart && !overview.error ? 'Ready when you are: “Start next match” plays one match, then waits for you.' : 'Paused: no match is being played.') : 'The next match is about to start.'}</p>}
          {live.length > LIVE_ROWS && <button type="button" className="show-all" aria-expanded={allLive} onClick={() => setAllLive(!allLive)}>{allLive ? 'Show fewer' : `Show all ${live.length} live matches`}</button>}
        </section>}
        {!!errors.length && <section className="setup-card competition-panel is-attention" aria-label="Needs attention"><div className="panel-heading"><h3>Needs attention</h3><span className="panel-count">{errors.length}</span></div>
          <ul className="match-rows">{(allErrors ? errors : errors.slice(0, LIVE_ROWS)).map(m => <MatchRow key={m.id} match={m} place="attention" actions={actions} context={where(m)} />)}</ul>
          {errors.length > LIVE_ROWS && <button type="button" className="show-all" aria-expanded={allErrors} onClick={() => setAllErrors(!allErrors)}>{allErrors ? 'Show fewer' : `Show all ${errors.length}`}</button>}
        </section>}
      </div>}
      <CompetitionStandings overview={overview} part={tables} people={people} expanded={expanded} onExpand={open => toggle('standings', open)} onDisqualify={canDisqualify ? entrant => openDecision({ entrant }) : undefined}
        confirm={decision && 'entrant' in decision ? { id: decision.entrant, panel: <ConfirmPanel title={`Disqualify “${people.get(decision.entrant)?.name}”?`} confirmLabel="Disqualify" busyLabel="Disqualifying…" busy={deciding} error={decisionError || undefined} onConfirm={() => void decide()} onCancel={() => openDecision(null)}>
          <p>This cannot be undone. Their running match stops, and every match they have left goes to the opponent. Results already played stay. They rank last and cannot reach the playoffs.</p>
        </ConfirmPanel> } : undefined} />
    </div>
    {!over && bracket}
    {!!qualifying.length && <CompetitionRounds overview={overview} rounds={qualifying} actions={actions} isOpen={isOpen} onToggle={toggle} />}
    {overview.type.includes('round_robin') && <HeadToHead overview={overview} people={people} onReplays={onReplays} open={isOpen('matrix', overview.entrantCount <= MATRIX_OPEN_UP_TO)} onToggle={open => toggle('matrix', open)} />}
  </div>;
}

function HeadToHead({ overview, people, onReplays, open, onToggle }: { overview: CompetitionOverview; people: Map<string, CompetitionEntrant>; onReplays: (id?: string) => void; open: boolean; onToggle: (open: boolean) => void }) {
  const rounds = overview.rounds.filter(r => r.stage === 'round_robin');
  const { value, error, retry } = useCompetitionPart<{ matches: CompetitionMatch[] }>(overview.id, 'matches?stage=round_robin', rounds.map(r => r.version).join('.'), open);
  const live = new Map(overview.liveMatches.map(m => [m.id, m]));
  return <section className="setup-card competition-panel" aria-label="Head-to-head results"><Fold level={3} title="Head-to-head results" summary={`${overview.entrantCount} × ${overview.entrantCount} grid`} open={open} onToggle={onToggle}>
    <PartError what="grid" error={error} stale={!!value} retry={retry} />
    {!value && !error && <Skeleton label="results grid" rows={Math.min(overview.entrantCount, 8)} />}
    {value && <RoundRobinMatrix competition={{ entrants: [...people.values()].sort((a, b) => a.seed - b.seed), matches: value.matches.map(m => live.get(m.id) ?? m) }} onReplays={onReplays} />}
  </Fold></section>;
}

/** The bracket. Before the playoffs it is one line: who would be in with the results so far. */
function Playoffs({ overview, tables, actions, open, onToggle }: { overview: CompetitionOverview; tables?: CompetitionTables; actions: MatchActions; open: boolean; onToggle: (open: boolean) => void }) {
  const { people } = actions;
  const { value, error, retry } = useCompetitionPart<CompetitionBracketPart>(overview.id, 'bracket', overview.versions.bracket, open);
  const started = !!overview.playoffs?.started;
  const seeds = tables?.qualifyingStandings ?? [];
  const names = seeds.slice(0, 8).map(r => people.get(r.id)?.name ?? r.name);
  const live = new Map(overview.liveMatches.map(m => [m.id, m]));
  return <section className="setup-card competition-panel competition-stage" aria-label="Playoffs">
    <Fold level={3} title={overview.type === 'single' || overview.type === 'double' ? 'Bracket' : 'Playoffs'} summary={`${playoffsLabel(overview)}${started ? '' : ' · projection'}`} open={open} onToggle={onToggle}>
      <PartError what="bracket" error={error} stale={!!value} retry={retry} />
      {!value && !error && <Skeleton label="bracket" rows={4} height={96} />}
      {value && <Bracket overview={overview} part={value} live={live} actions={actions} />}
    </Fold>
    {!started && !open && names.length > 0 && <p className="panel-note">If the rounds ended now: {names.join(', ')}{seeds.length > names.length ? ` and ${seeds.length - names.length} more` : ''}.</p>}
  </section>;
}

const slotBadge = (state?: string) => state === 'qualified'
  ? <span className="slot-badge qualified" title="This entrant won its way here and no pending result can move it">Seed confirmed</span>
  : state === 'clinched' ? <span className="slot-badge qualified" title="Sure to make the playoffs; the seed can still change">Qualified</span>
  : state === 'projected' ? <span className="slot-badge projected" title="Estimated from the current results: subject to change">Seed estimated</span> : null;

function Bracket({ overview, part, live, actions }: { overview: CompetitionOverview; part: CompetitionBracketPart; live: Map<string, CompetitionMatch>; actions: MatchActions }) {
  const { people } = actions;
  const { matches, projection, playoffSeeds } = part;
  const projected = new Map(projection.map(m => [m.id, m]));
  const real = new Set(matches.map(m => m.id));
  /** Every match, an undecided slot filled with the server's projection. */
  const all = [...matches.map(m => m.status === 'pending' ? projected.get(m.id) ?? m : live.has(m.id) ? { ...m, liveScore: live.get(m.id)!.liveScore } : m), ...projection.filter(m => !real.has(m.id))];
  const seedOf = (p: string) => playoffSeeds.includes(p) ? playoffSeeds.indexOf(p) + 1 : people.get(p)?.seed ?? Infinity;
  const commander = overview.format === 'commander';
  const card = (m: CompetitionMatch, pairing?: string) => {
    const guess = m.projected && !real.has(m.id);
    const human = isHumanMatch(m, people);
    return <article key={m.id} className={`competition-match ${m.status}${m.projected ? ' projected' : ''}`}>
      <header><small>{[guess && 'Projected', pairing ?? (guess ? '' : m.id)].filter(Boolean).join(' · ')}</small><span className="match-header-end">{m.status === 'dispatching' ? 'Preparing table…' : m.cancelled ? 'no result' : m.forfeit ? 'forfeit' : m.status === 'playing' && m.liveScore?.gameNumber ? `playing · game ${m.liveScore.gameNumber}` : m.status}
        {m.status === 'playing' && m.jobId && <button type="button" className="match-icon live" aria-label={human ? 'Play match' : 'Watch live'} title={human ? 'Play match' : 'Watch live'} onClick={() => actions.onWatch(m.jobId!)}>●</button>}
        {m.replayId && <button type="button" className="match-icon replay" aria-label="Watch replay" title="Watch replay" onClick={() => actions.onReplays(m.replayId!)}><ReplayIcon />Replay</button>}</span></header>
      {m.seriesWins && <small>Series match wins · first to {overview.parameters.playoffWins}</small>}
      {m.seriesWins && m.liveScore && <small>Match being played: {m.liveScore.wins.join('–')}</small>}
      {(m.players.length ? m.players : [null, null]).map((p, i) => <div key={i} data-slot={i} className={p && p === m.winner ? 'match-winner' : ''}><span>{p ? <><small>#{seedOf(p)}</small> <EntrantBadge name={people.get(p)?.name ?? ''} persona={people.get(p)?.persona} size={22} />{m.projected && slotBadge(m.slotStates?.[i])}{m.deckNames?.[i] && !people.get(p)?.name?.includes(m.deckNames[i]) && <small className="match-deck-name">{m.deckNames[i]}</small>}</> : m.status === 'pending' || m.status === 'skipped' ? 'To be determined' : 'Bye'}</span><strong>{seatScore(m, i)}</strong></div>)}
      {m.projected && m.slotStates?.some(state => state === 'projected' || state === 'clinched') && <small className="projection-note">Projection · subject to change</small>}
      {!!m.seriesGames?.length && <details><summary>Series matches & replays</summary><div className="match-log-popover">{m.seriesGames.map((game, i) => <p key={i}>Match {i + 1}: {people.get(game.winner)?.name}{game.score ? ` · ${game.score.join('–')}` : ''}{game.replayId && <button type="button" onClick={() => actions.onReplays(game.replayId!)}>Replay match {i + 1}</button>}</p>)}</div></details>}
      <InterruptedAttempts match={m} onReplays={actions.onReplays} />
      {m.status === 'error' && <button type="button" className="secondary" title="Forget this match's failed attempts and queue it again; their recordings stay in Replays" onClick={() => actions.onRetry(m.id)}>Retry match</button>}
      {actions.canEnd && !m.projected && ['ready', 'playing', 'error'].includes(m.status) && <button type="button" className="danger subtle match-end" onClick={() => actions.onEnd(m, 'bracket')}>End match…</button>}
      {!m.projected && actions.site?.(m)}
      {actions.endPanel(m, 'bracket')}
      {m.status === 'skipped' && <small>Not needed: the undefeated finalist won.</small>}
    </article>;
  };
  const stages = [...new Set(all.map(m => m.stage))];
  return <>{stages.map(stage => {
    const title = (round: number, last = false) => stage === 'final' && round === 2 ? 'Final reset · if needed' : last && stage === 'winners' && overview.type !== 'double' ? 'Final' : `Round ${round}`;
    return <div key={stage}>{(overview.type === 'double' || stages.length > 1) && <h4 className="bracket-stage-title">{STAGE_LABEL[stage] ?? stage}</h4>}
      {stage === 'winners' && !commander && overview.parameters.reseed && <p className="bracket-reseed-note">Reseeded after every round: the best surviving seed plays the worst, the 2nd best plays the 2nd worst, and so on. No line shows where a winner goes.</p>}
      <div className="competition-rounds is-bracket" role="region" aria-label={STAGE_LABEL[stage] ?? stage} tabIndex={0}><BracketStage matches={all.filter(m => m.stage === stage)} tableSize={commander ? 4 : 2} extend={stage === 'winners' && overview.status !== 'completed'} reseeded={stage === 'winners' && (commander || !!overview.parameters.reseed)} seedOf={seedOf} title={title} renderMatch={card} /></div></div>;
  })}</>;
}
