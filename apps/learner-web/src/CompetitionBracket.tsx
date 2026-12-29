import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import type { CompetitionEntrant, CompetitionMatch, LocalCompetition } from './api';
import { bracketLayout, reseededLayout, type BracketNode } from './competition-helpers';
import { EntrantBadge } from './PlayerPortrait';

/** What an AI entrant plays (its pilot's technical name, under its memorable name), marking what
 * was drawn at random when the competition started. */
export function EntrantDraw({entrant}: {entrant?: CompetitionEntrant}) {
  if (!entrant || entrant.kind === 'human') return null;
  if (!(entrant.randomAgent || entrant.randomDeck)) return entrant.pilotName && entrant.pilotName !== entrant.name ? <small className="entrant-draw">{entrant.pilotName}</small> : null;
  const agent = entrant.agentName ?? entrant.agent_id;
  return <small className="entrant-draw">{entrant.randomAgent ? `Random agent: ${agent}` : agent}{entrant.deckName ? ` · ${entrant.randomDeck ? 'random deck: ' : ''}${entrant.deckName}` : ''}</small>;
}

const isBye = (node: BracketNode) => node.match?.status === 'bye';
const ordinal = (n: number) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] ?? 'th'}`;
/** How a reseeded pairing was made: the k-th best surviving seed meets the k-th worst. */
const reseedPairing = (index: number) => index === 0 ? 'Best seed vs worst seed' : `${ordinal(index + 1)} best vs ${ordinal(index + 1)} worst`;

type BracketEdge = {from: string; to: string; slot?: number; advanced: boolean};
/** Each feeder line: from a match to the seat its winner takes in the next match. A bye draws no
 * box; a bye fed by an earlier match passes that feeder straight on to the match after it. */
function bracketEdges(columns: BracketNode[][]): BracketEdge[] {
  const edges: BracketEdge[] = [];
  const add = (child: BracketNode, target: BracketNode, slot?: number) => {
    if (isBye(child)) { child.children.forEach(feeder => add(feeder, target, slot)); return; }
    const winner = child.match?.winner;
    edges.push({from: child.key, to: target.key, slot, advanced: !!winner && ['done', 'bye', 'skipped'].includes(child.match!.status) && !!target.match?.players.includes(winner)});
  };
  for (const node of columns.flat()) if (!isBye(node)) node.children.forEach(child => add(child, node, child.slot));
  return edges.sort((a, b) => Number(a.advanced) - Number(b.advanced));
}

type DrawnEdge = BracketEdge & {d: string};
/** A bracket stage.
 * Fixed bracket: every match's winner already knows its next match, so a line leaves each match
 * level with the rule between its two players and ends in the middle of the seat its winner takes.
 * A match fed by one real match and one bye shifts so that seat sits level with its feeder.
 * Reseeded playoff: the next pairing is not known before a round ends, so there are no lines; the
 * boxes sit level with the boxes they follow, each says which seeds it pairs, and a rule separates
 * the rounds. */
export function BracketStage({matches, tableSize = 2, extend = false, reseeded = false, seedOf = () => Infinity, title, renderMatch}: {matches: CompetitionMatch[]; tableSize?: number; extend?: boolean; reseeded?: boolean; seedOf?: (player: string) => number; title: (round: number, last: boolean) => string; renderMatch: (match: CompetitionMatch, pairing?: string) => ReactNode}) {
  const {columns, rounds, rows} = reseeded ? reseededLayout(matches, {seedOf, tableSize, extend}) : bracketLayout(matches, {tableSize, extend});
  const edges = reseeded ? [] : bracketEdges(columns);
  const root = useRef<HTMLDivElement>(null);
  const [drawn, setDrawn] = useState<DrawnEdge[]>([]);
  const signature = JSON.stringify(edges) + columns.flat().map(n => `${n.key}:${n.start}-${n.end}`).join(',');
  useLayoutEffect(() => {
    const box = root.current;
    if (!box) return;
    const draw = () => {
      const origin = box.getBoundingClientRect();
      const card = (key: string) => box.querySelector<HTMLElement>(`.bracket-slot[data-match="${CSS.escape(key)}"] > .competition-match, .bracket-slot[data-match="${CSS.escape(key)}"] > article`);
      const seats = (el: HTMLElement) => [...el.querySelectorAll<HTMLElement>(':scope > [data-slot]')].map(seat => seat.getBoundingClientRect());
      // The middle of a match: the rule between its two players (or the middle of its seats).
      const middle = (el: HTMLElement) => {
        const r = seats(el);
        if (r.length === 2) return (r[0].bottom + r[1].top) / 2 - origin.top;
        const rect = r.length ? {top: r[0].top, bottom: r[r.length - 1].bottom} : el.getBoundingClientRect();
        return (rect.top + rect.bottom) / 2 - origin.top;
      };
      const seat = (el: HTMLElement, slot?: number) => {
        const rect = slot === undefined ? undefined : seats(el)[slot];
        return rect ? (rect.top + rect.bottom) / 2 - origin.top : middle(el);
      };
      box.querySelectorAll<HTMLElement>('.bracket-slot > .competition-match, .bracket-slot > article').forEach(el => { el.style.transform = ''; });
      const byTarget = new Map<string, BracketEdge[]>();
      for (const edge of edges) byTarget.set(edge.to, [...byTarget.get(edge.to) ?? [], edge]);
      // Left to right, so a shifted match's own line leaves from where it now sits.
      for (const node of columns.flat().sort((a, b) => a.column - b.column)) {
        const feeders = byTarget.get(node.key) ?? [];
        const el = card(node.key), from = feeders[0] && card(feeders[0].from);
        if (feeders.length !== 1 || feeders[0].slot === undefined || !el || !from) continue;
        const slotBox = el.parentElement!.getBoundingClientRect(), rect = el.getBoundingClientRect();
        const wanted = middle(from) - seat(el, feeders[0].slot);
        const shift = Math.max(slotBox.top - rect.top, Math.min(slotBox.bottom - rect.bottom, wanted));
        if (shift) el.style.transform = `translateY(${shift.toFixed(1)}px)`;
      }
      setDrawn(edges.flatMap(edge => {
        const from = card(edge.from), to = card(edge.to);
        if (!from || !to) return [];
        const x1 = from.getBoundingClientRect().right - origin.left, x2 = to.getBoundingClientRect().left - origin.left;
        const y1 = middle(from), y2 = seat(to, edge.slot), xm = (x1 + x2) / 2;
        return [{...edge, d: `M${x1.toFixed(1)} ${y1.toFixed(1)} H${xm.toFixed(1)} V${y2.toFixed(1)} H${x2.toFixed(1)}`}];
      }));
    };
    draw();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => draw());
    observer.observe(box);
    box.querySelectorAll('.bracket-slot').forEach(el => observer.observe(el));
    return () => observer.disconnect();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);
  const pairings = new Map(reseeded && tableSize === 2 ? columns.flatMap(column => column.map(node => [node.key, reseedPairing(node.index)] as const)) : []);
  return <div ref={root} className={`competition-bracket${reseeded ? ' is-reseeded' : ''}`} style={{minWidth: `calc(${columns.length} * 220px + ${Math.max(columns.length - 1, 0)} * var(--bracket-gap))`, gridTemplateColumns: `repeat(${columns.length}, minmax(220px, 1fr))`, gridTemplateRows: `auto repeat(${Math.max(rows, 1)}, minmax(0, 1fr))`}}>
    {rounds.map((round, i) => <h4 key={`round-${i}`} style={{gridColumn: i + 1, gridRow: 1}}>{title(round, columns.length > 1 && i === columns.length - 1)}</h4>)}
    {reseeded && rounds.slice(1).map((_, i) => <div key={`rule-${i}`} className="bracket-round-rule" aria-hidden="true" style={{gridColumn: i + 2, gridRow: `1 / ${Math.max(rows, 1) + 2}`}} />)}
    {columns.flat().map(node => {
      if (isBye(node) && !node.children.length) return null;
      return <div key={node.key} className="bracket-slot" data-match={node.key} style={{gridColumn: node.column + 1, gridRow: `${node.start + 2} / ${node.end + 2}`}}>
        {isBye(node) ? null : node.match ? renderMatch(node.match, pairings.get(node.key)) : <article className="competition-match pending bracket-upcoming"><header><small>{pairings.get(node.key) ?? 'Next round'}</small><span>pending</span></header>
          {Array.from({length: tableSize}, (_, i) => <div key={i} data-slot={i}><span>To be determined</span><strong>–</strong></div>)}</article>}
      </div>;
    })}
    {!!drawn.length && <svg className="bracket-connector" aria-hidden="true" focusable="false">
      {drawn.map(edge => <path key={`${edge.from}-${edge.to}`} data-from={edge.from} data-to={edge.to} data-slot={edge.slot} className={edge.advanced ? 'is-advanced' : undefined} d={edge.d} />)}
    </svg>}
  </div>;
}

export function RoundRobinMatrix({competition, onReplays}: {competition: Pick<LocalCompetition, 'entrants' | 'matches'>; onReplays: (id?: string) => void}) {
  const pairs = new Map<string, LocalCompetition['matches']>();
  for (const match of competition.matches) {
    if (match.stage !== 'round_robin' || !match.players[0] || !match.players[1]) continue;
    for (const [row, column] of [[match.players[0], match.players[1]], [match.players[1], match.players[0]]]) {
      const key = JSON.stringify([row, column]);
      pairs.set(key, [...(pairs.get(key) ?? []), match]);
    }
  }
  return <div className="competition-matrix-section">
    <p className="muted">Read each score from the row entrant’s perspective. Each leg is shown separately. Playoff matches are not included.</p>
    <div className="competition-table-scroll" role="region" aria-label="Round-robin results" tabIndex={0}>
      <table className="competition-matrix"><caption>Round-robin head-to-head results</caption><thead><tr><th scope="col">Entrant</th>{competition.entrants.map(p => <th scope="col" key={p.id}>#{p.seed}<span>{p.name}</span></th>)}</tr></thead>
        <tbody>{competition.entrants.map(row => <tr key={row.id}><th scope="row"><EntrantBadge name={`#${row.seed} ${row.name}`} persona={row.persona} size={22} /></th>{competition.entrants.map(column => <td key={column.id}>
          {row.id === column.id ? <span aria-label="Same entrant">—</span> : (pairs.get(JSON.stringify([row.id, column.id])) ?? []).map(match => {
            const seat = match.players.indexOf(row.id);
            const result = match.status !== 'done' ? match.status === 'playing' ? `Live${match.liveScore ? ` ${match.liveScore.wins[seat]}–${match.liveScore.wins[1 - seat]}` : ''}` : match.status === 'error' ? 'Needs attention' : 'Not played'
              : match.winner === row.id ? 'Win' : match.winner ? 'Loss' : 'Draw';
            const score = match.status === 'done' && match.score ? `${match.score[seat]}–${match.score[1 - seat]}` : null;
            const text = `${result}${score ? ` ${score}` : ''}`;
            const description = `${row.name} against ${column.name}, round ${match.round}: ${text}`;
            return match.status === 'done' && match.replayId
              ? <button type="button" key={match.id} className={`matrix-result matrix-${result.toLowerCase()}`} aria-label={`${description}. Watch replay`} onClick={() => onReplays(match.replayId!)}>{text}</button>
              : <span key={match.id} className={`matrix-result matrix-${result.toLowerCase().replaceAll(' ', '-')}`} aria-label={description}>{text}</span>;
          })}
        </td>)}</tr>)}</tbody>
      </table>
    </div>
  </div>;
}
