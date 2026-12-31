import { useEffect, useState, type ReactNode } from 'react';
import type { CompetitionEntrant, CompetitionMatch, CompetitionOverview, CompetitionRound } from './api';
import { Fold, MoreAction, PartError, ReplayIcon, Skeleton, seatScore } from './CompetitionParts';
import { roundName } from './competition-labels';
import { useCompetitionPart } from './competition-page-state';
import { EntrantBadge } from './PlayerPortrait';

/** Matches of a long round on screen before "Show all". */
export const ROUND_ROWS = 10;

export type MatchActions = {
  people: Map<string, CompetitionEntrant>;
  canEnd: boolean;
  /** `place`: where on the page, since a match can be shown twice. */
  onEnd: (match: CompetitionMatch, place: string) => void;
  endPanel: (match: CompetitionMatch, place: string) => ReactNode;
  onWatch: (jobId: string) => void;
  onReplays: (id: string) => void;
  onRetry: (matchId: string) => void;
  /** Sending a match to the site, for the people who administer it. */
  site?: (match: CompetitionMatch) => ReactNode;
};

export const isHumanMatch = (m: CompetitionMatch, people: Map<string, CompetitionEntrant>) => m.players.some(p => p && people.get(p)?.kind === 'human');
const isLive = (m: CompetitionMatch) => m.status === 'playing' || m.status === 'dispatching';

export function matchState(m: CompetitionMatch): string {
  if (m.status === 'dispatching') return 'Preparing table…';
  if (m.status === 'playing') return m.liveScore?.gameNumber ? `playing · game ${m.liveScore.gameNumber}` : 'playing';
  if (m.status === 'ready' || m.status === 'pending') return 'to play';
  if (m.status === 'error') return 'error';
  return m.cancelled ? 'no result' : m.forfeit ? 'forfeit' : m.status === 'done' && !m.winner ? 'draw' : m.status;
}

/** The recordings of games that stopped before their end. */
export function InterruptedAttempts({ match, onReplays }: { match: CompetitionMatch; onReplays: (id: string) => void }) {
  if (!match.attempts?.some(attempt => attempt.error && attempt.replayId)) return null;
  return <details><summary>Interrupted attempts & recordings</summary><div className="match-log-popover">{match.attempts.map((attempt, index) => attempt.error && attempt.replayId ? <p key={index}>Attempt {index + 1}: {attempt.error} <button type="button" onClick={() => onReplays(attempt.replayId!)}>Replay interrupted attempt {index + 1}</button></p> : null)}</div></details>;
}

/** One match on one line: who, the score, what can be done. In a round the two players mirror each other around the score. */
export function MatchRow({ match: m, place, actions, context, lead = false }: { match: CompetitionMatch; place: string; actions: MatchActions; /** The round, where rows of several rounds meet: the two players are then one above the other. */ context?: string; lead?: boolean }) {
  const { people } = actions;
  const names = m.players.map(p => p ? people.get(p)?.name ?? '…' : 'Bye');
  const title = names.join(' vs ');
  const failure = m.status === 'error' ? [...m.attempts ?? []].reverse().find(attempt => attempt.error)?.error : undefined;
  const seats = m.players.length ? m.players : [null, null];
  const seat = (p: string | null, i: number) => <span key={i} className={`match-seat ${p && p === m.winner ? 'match-winner' : ''}`} title={p ? [names[i], people.get(p)?.deckName].filter(Boolean).join(' · ') : undefined}>
    {p ? <EntrantBadge name={names[i]} persona={people.get(p)?.persona} size={22}>{people.get(p)?.deckName && !names[i].includes(people.get(p)!.deckName!) && <small className="match-deck-name">{people.get(p)!.deckName}</small>}</EntrantBadge> : m.status === 'bye' ? 'Bye' : 'To be determined'}</span>;
  const human = isHumanMatch(m, people);
  const duel = seats.length === 2 && !context;
  return <li className={`match-row ${m.status} ${lead ? 'competition-live-row' : ''} ${duel ? 'is-duel' : context ? 'is-stacked' : ''}`}>
    <div className="match-line">
      {duel ? <>{seat(seats[0], 0)}<strong className="match-score">{m.status === 'bye' || (!isLive(m) && m.status !== 'done') ? 'vs' : <><span>{seatScore(m, 0)}</span>–<span>{seatScore(m, 1)}</span></>}</strong>{seat(seats[1], 1)}</>
        : <span className="match-table">{seats.map((p, i) => <span key={i}>{seat(p, i)}<strong>{seatScore(m, i)}</strong></span>)}</span>}
      <span className="match-state">{context && <small>{context}</small>}{matchState(m)}{m.seriesWins && m.liveScore && <small title="The large score counts the matches won in the series">this match {m.liveScore.wins.join('–')}</small>}{m.rematch && <small title="They already played each other: no other pairing was left">rematch</small>}</span>
      <span className="match-actions">
        {m.status === 'playing' && m.jobId && <button type="button" className={lead ? 'watch-live' : 'match-icon live'} aria-label={`${human ? 'Play match' : 'Watch live'}: ${title}`} title={human ? 'Play match' : 'Watch live'} onClick={() => actions.onWatch(m.jobId!)}>{lead ? human ? 'Play' : 'Watch' : '●'}</button>}
        {m.replayId && <button type="button" className="match-icon replay" aria-label={`Watch replay: ${title}`} title="Watch replay" onClick={() => actions.onReplays(m.replayId!)}><ReplayIcon />Replay</button>}
        {m.status === 'error' && <button type="button" className="secondary" title="Forget this match's failed attempts and queue it again; their recordings stay in Replays" onClick={() => actions.onRetry(m.id)}>Retry match</button>}
        {actions.canEnd && ['ready', 'playing', 'error'].includes(m.status) && <MoreAction name={title} action="End match…" title="Give the win to a player, or record no result" onAct={() => actions.onEnd(m, place)}>End match…</MoreAction>}
      </span>
    </div>
    {lead && m.status === 'dispatching' && <p className="panel-note" role="status">Preparing decks and Oracle rules. The first launch can take longer; this match is already queued.</p>}
    {failure && <p className="match-failure">{failure}</p>}
    <InterruptedAttempts match={m} onReplays={actions.onReplays} />
    {actions.endPanel(m, place)}
  </li>;
}

type Filter = 'all' | 'playing' | 'waiting' | 'done' | 'error';
const FILTERS: Array<{ id: Filter; label: string; count: (r: CompetitionRound) => number; keep: (m: CompetitionMatch) => boolean }> = [
  { id: 'all', label: 'All', count: r => r.total, keep: () => true },
  { id: 'playing', label: 'Playing', count: r => r.playing, keep: isLive },
  { id: 'waiting', label: 'To play', count: r => r.waiting, keep: m => m.status === 'ready' || m.status === 'pending' },
  { id: 'done', label: 'Finished', count: r => r.done, keep: m => m.status === 'done' },
  { id: 'error', label: 'Errors', count: r => r.errors, keep: m => m.status === 'error' },
];

function RoundMatches({ overview, round, actions }: { overview: CompetitionOverview; round: CompetitionRound; actions: MatchActions }) {
  const { value, error, retry } = useCompetitionPart<{ matches: CompetitionMatch[] }>(overview.id, `matches?stage=${encodeURIComponent(round.stage)}&round=${round.round}`, round.version);
  const [filter, setFilter] = useState<Filter>('all');
  const [all, setAll] = useState(false);
  const live = new Map(overview.liveMatches.map(m => [m.id, m]));
  const chosen = FILTERS.find(f => f.id === filter)!;
  const matches = (value?.matches ?? []).filter(m => m.status !== 'skipped' && chosen.keep(m));
  const shown = all ? matches : matches.slice(0, ROUND_ROWS);
  return <>
    <PartError what="matches" error={error} stale={!!value} retry={retry} />
    {!value && !error && <Skeleton label="matches" rows={Math.min(ROUND_ROWS, round.total + round.byes)} height={50} />}
    {value && <>
      {round.total > 4 && <div className="panel-filters" role="group" aria-label={`Matches of ${roundName(overview, round.stage, round.round)}`}>{FILTERS.map(f => (f.id === 'all' || f.id === filter || f.count(round) > 0) && <button type="button" key={f.id} aria-pressed={f.id === filter} onClick={() => setFilter(f.id)}>{f.label} <span>{f.count(round)}</span></button>)}</div>}
      {matches.length ? <ul className="match-rows is-round">{shown.map(m => <MatchRow key={m.id} match={live.has(m.id) ? { ...m, liveScore: live.get(m.id)!.liveScore } : m} place={`round-${round.stage}-${round.round}`} actions={actions} />)}</ul> : <p className="panel-note">No match here right now.</p>}
      {matches.length > ROUND_ROWS && <button type="button" className="show-all" aria-expanded={all} onClick={() => setAll(!all)}>{all ? `Show only the first ${ROUND_ROWS}` : `Show all ${matches.length} matches`}</button>}
    </>}
  </>;
}

export function roundSummary(r: CompetitionRound): string {
  const matches = `${r.total} match${r.total === 1 ? '' : 'es'}`;
  if (!r.total) return `${r.byes} bye${r.byes === 1 ? '' : 's'}`;
  if (r.done === r.total) return `finished · ${matches}`;
  return [`${r.done} of ${r.total} played`, r.playing && `${r.playing} playing`, r.waiting && `${r.waiting} to play`, r.errors && `${r.errors} in error`].filter(Boolean).join(' · ');
}

/** The qualifying rounds, the latest first: the current one open, the others one line each. */
export default function CompetitionRounds({ overview, rounds, actions, isOpen, onToggle }: { overview: CompetitionOverview; rounds: CompetitionRound[]; actions: MatchActions; isOpen: (section: string, byDefault?: boolean) => boolean; onToggle: (section: string, open: boolean) => void }) {
  const key = (r: { stage: string; round: number }) => `round-${r.stage}-${r.round}`;
  const current = overview.status !== 'completed' && overview.currentRound ? key(overview.currentRound) : '';
  // A round that was current during this visit stays open when the next one starts: nothing closes under the reader.
  const [visited, setVisited] = useState<string[]>([]);
  useEffect(() => { if (current) setVisited(v => v.includes(current) ? v : [...v, current]); }, [current]);
  return <section className="setup-card competition-panel" aria-label="Rounds"><div className="panel-heading"><h3>Rounds</h3></div>
    {[...rounds].sort((a, b) => b.round - a.round).map(r => {
      const section = key(r);
      return <Fold key={section} title={roundName(overview, r.stage, r.round)} summary={`${section === current ? 'current · ' : ''}${roundSummary(r)}`} open={isOpen(section, section === current || visited.includes(section))} onToggle={open => onToggle(section, open)}>
        <RoundMatches overview={overview} round={r} actions={actions} />
      </Fold>;
    })}
  </section>;
}
