import { Fragment, useState, type ReactNode } from 'react';
import type { CompetitionEntrant, CompetitionOverview, CompetitionStanding, CompetitionTables } from './api';
import { EntrantDraw } from './CompetitionBracket';
import { MoreAction, PartError, Skeleton } from './CompetitionParts';
import type { Part } from './competition-page-state';
import HelpTip from './HelpTip';
import { EntrantBadge } from './PlayerPortrait';

/** Rows on screen before "Show all". */
export const TOP_ROWS = 8;
/** While the playoffs are played, the bracket comes sooner. */
const BRACKET_ROWS = 4;
const FOUND_ROWS = 20;
type Table = { id: string; title?: string; rows: CompetitionStanding[]; cut?: number };

/** The tables of an event, the one that decides something first. */
function viewsOf(overview: CompetitionOverview, tables: CompetitionTables): Array<{ id: string; label: string; tables: Table[] }> {
  const all = { id: 'all', label: 'All matches', tables: [{ id: 'all', rows: tables.standings }] };
  if (tables.groupStandings.length) return [{ id: 'groups', label: 'Groups', tables: tables.groupStandings.map(g => ({ id: g.id, title: `${g.name} standings`, rows: g.standings, cut: overview.parameters.qualifiersPerGroup })) }, all];
  if (!tables.seedStandings.length) return [all];
  const seeds = { id: 'seeds', label: 'Before the playoffs', tables: [{ id: 'seeds', rows: tables.seedStandings, cut: overview.parameters.cut }] };
  return overview.playoffs?.started ? [seeds, all] : [seeds];
}

const showConfirm = (cell: HTMLElement | null) => cell?.scrollIntoView?.({ block: 'nearest' });

function Rows({ table, wide, limit, matches, people, onDisqualify, confirm }: { table: Table; wide: boolean; limit: number; matches?: (row: CompetitionStanding) => boolean; people: Map<string, CompetitionEntrant>; onDisqualify?: (id: string) => void; confirm?: { id: string; panel: ReactNode } }) {
  const rows = (matches ? table.rows.filter(matches) : table.rows).slice(0, limit);
  const columns = wide ? 9 : 4;
  return <div className="competition-table-scroll">{table.title && <h4>{table.title}</h4>}
    <table className={`competition-standings ${wide ? 'is-wide' : 'is-compact'}`}>
      <thead><tr><th scope="col"><span className="sr-only">Rank</span><span aria-hidden="true">#</span></th><th scope="col">Entrant</th><th scope="col">W–L–D</th><th scope="col">Points</th>
        {wide && <><th scope="col">Games</th><th scope="col">Byes</th><th scope="col" title="Game-win percentage">Game %</th><th scope="col" title="Opponents’ match-win percentage">Opp. match %</th><th scope="col" title="Opponents’ game-win percentage">Opp. game %</th></>}</tr></thead>
      <tbody>{rows.map((r, i) => {
        const person = people.get(r.id);
        return <Fragment key={r.id}>
          <tr><td>{r.rank}</td>
            <th scope="row"><div className="standing-entrant"><EntrantBadge name={person?.name ?? r.name} persona={person?.persona} size={26}><EntrantDraw entrant={person} /></EntrantBadge>
              {person?.disqualified ? <span className="slot-badge disqualified">Disqualified</span> : onDisqualify && <MoreAction name={person?.name ?? r.name} action={`Disqualify ${person?.name ?? r.name}`} title="Give every match they have left to the opponent" onAct={() => onDisqualify(r.id)}>Disqualify…</MoreAction>}</div></th>
            <td>{r.wins}–{r.losses}–{r.draws}</td><td><strong>{r.points}</strong></td>
            {wide && <><td>{r.gameWins}–{r.gameLosses}</td><td>{r.byes}</td><td>{(r.gwp * 100).toFixed(1)}%</td><td>{(r.omw * 100).toFixed(1)}%</td><td>{(r.ogw * 100).toFixed(1)}%</td></>}</tr>
          {confirm?.id === r.id && <tr className="standing-confirm"><td colSpan={columns} ref={showConfirm}>{confirm.panel}</td></tr>}
          {!matches && table.cut === r.rank && i < table.rows.length - 1 && <tr className="standing-cut"><td colSpan={columns}><span>Playoff cut · top {table.cut}</span></td></tr>}
        </Fragment>;
      })}</tbody></table></div>;
}

/** The top of the standings, all of them on demand, and a search that needs no unfolding. */
export default function CompetitionStandings({ overview, part, people, expanded, onExpand, onDisqualify, confirm }: {
  overview: CompetitionOverview; part: Part<CompetitionTables>; people: Map<string, CompetitionEntrant>; expanded: boolean; onExpand: (open: boolean) => void;
  onDisqualify?: (id: string) => void; confirm?: { id: string; panel: ReactNode };
}) {
  const [query, setQuery] = useState('');
  const [chosen, setChosen] = useState('');
  const views = part.value ? viewsOf(overview, part.value) : [];
  const view = views.find(v => v.id === chosen) ?? views[0];
  const words = query.trim().toLocaleLowerCase();
  const matches = words ? (r: CompetitionStanding) => {
    const p = people.get(r.id);
    return [r.name, p?.name, p?.persona?.englishName, p?.deckName, p?.pilotName, p?.agentName].some(text => text?.toLocaleLowerCase().includes(words));
  } : undefined;
  const found = matches && view ? view.tables.reduce((n, t) => n + t.rows.filter(matches).length, 0) : 0;
  const top = (table: Table) => table.title ? Math.max(4, (table.cut ?? 0) + 1) : overview.playoffs?.started && overview.status !== 'completed' && overview.type.endsWith('_cut') ? BRACKET_ROWS : TOP_ROWS;
  const hidden = !!view?.tables.some(t => t.rows.length > top(t));
  const eliminationOnly = overview.type === 'single' || overview.type === 'double';
  return <section className={`setup-card competition-panel standings-panel ${expanded ? 'is-expanded' : ''}`} aria-label="Standings">
    <div className="panel-heading"><h3>{eliminationOnly ? 'Entrant statistics' : 'Standings'}</h3>
      <HelpTip label="How standings are calculated">{`Match win: 3 points; draw: 1; loss: 0. Byes award 3 points and count as 2–0 for percentage tiebreakers, but are not played matches. ${overview.parameters.officialTiebreakers ? 'Ties: opponents’ match percentage, game percentage (33% floor), opponents’ game percentage, then initial seed.' : 'Ties: game percentage, opponents’ match percentage, opponents’ game percentage, then initial seed.'} Elimination champions are determined by the bracket, not by accumulated points.`}</HelpTip>
      <input type="search" aria-label="Find a player or a deck" placeholder="Find a player or a deck" value={query} onChange={event => setQuery(event.target.value)} /></div>
    <PartError what="standings" error={part.error} stale={!!part.value} retry={part.retry} />
    {!part.value && !part.error && <Skeleton label="standings" rows={TOP_ROWS} />}
    {view && <>
      {views.length > 1 && <div className="panel-filters" role="group" aria-label="Which standings">{views.map(v => <button type="button" key={v.id} aria-pressed={v === view} onClick={() => setChosen(v.id)}>{v.label}</button>)}</div>}
      {matches && <p role="status" className="panel-note">{found ? `${found} found${found > FOUND_ROWS ? `, first ${FOUND_ROWS} shown` : ''}` : 'No player or deck matches.'}</p>}
      <div className={view.tables.length > 1 ? 'standings-groups' : undefined}>{view.tables.map(table => matches && !table.rows.some(matches) ? null
        : <Rows key={table.id} table={table} wide={expanded} limit={matches ? FOUND_ROWS : expanded ? table.rows.length : top(table)} matches={matches} people={people} onDisqualify={onDisqualify} confirm={confirm} />)}</div>
      {!matches && (hidden || expanded || !eliminationOnly) && <button type="button" className="show-all" aria-expanded={expanded} onClick={() => onExpand(!expanded)}>{expanded ? 'Show only the top' : hidden ? `Show all ${overview.entrantCount}` : 'Show the tiebreakers'}</button>}
    </>}
  </section>;
}
