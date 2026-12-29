import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import * as api from './api';
import type { CompetitionMatch, CompetitionStanding, DeckSummary, LocalCompetition } from './api';
import CompetitionHistory, { CompetitionBuilder, type CompetitionDraft } from './LocalCompetitions';
import { cardOf, partOf } from './competition-test-parts';

vi.mock('./api', async original => ({ ...await original<typeof import('./api')>(), loadCompetitionCards: vi.fn(), loadCompetitionPart: vi.fn(), loadJob: vi.fn(), planLocalCompetition: vi.fn(), createLocalCompetition: vi.fn(), watchRoute: (_path: string, intervalMs: number, load: () => Promise<unknown>, _parse: unknown, onValue: (value: unknown) => void, onError: (error: Error) => void) => {
  let active = true;
  const read = () => void load().then(value => { if (active) onValue(value); }, reason => { if (active) onError(reason as Error); });
  read(); const timer = setInterval(read, intervalMs);
  return () => { active = false; clearInterval(timer); };
} }));

/** An invented Swiss event: `players` entrants, `rounds` drawn, the last one half played. */
function swiss(players: number, rounds: number): LocalCompetition {
  const entrants = Array.from({ length: players }, (_, i) => ({ id: `p${i + 1}`, name: `Player ${i + 1}`, seed: i + 1, agent_id: 'demo', deck_id: `d${i + 1}`, deckName: `Demo deck ${i + 1}` }));
  const half = players / 2;
  const matches = Array.from({ length: rounds }, (_, r) => Array.from({ length: half }, (_, i): CompetitionMatch => {
    const status = r < rounds - 1 || i < half / 2 ? 'done' : i === half / 2 ? 'playing' : i === half - 1 ? 'error' : 'ready';
    return { id: `m${r * half + i + 1}`, stage: 'swiss', round: r + 1, players: [`p${i + 1}`, `p${i + 1 + half}`], status, winner: status === 'done' ? `p${i + 1}` : null, loser: null, score: status === 'done' ? [2, 1] : null, replayId: null, jobId: status === 'playing' ? 'job' : undefined, attempts: status === 'error' ? [{ error: 'The game took too long.' }] : [] };
  })).flat();
  const standings = entrants.map((p, i): CompetitionStanding => ({ id: p.id, name: p.name, seed: p.seed, rank: i + 1, played: 1, wins: 1, losses: 0, draws: 0, byes: 0, points: 3, gameWins: 2, gameLosses: 0, omw: 0.5, gwp: 1, ogw: 0.5 }));
  return { id: 'c1', name: 'Demo open', type: 'swiss_cut', format: 'legacy', status: 'running', createdAt: '2026-10-19T00:00:00Z', updatedAt: '', entrants, matches, standings, parameters: { legs: 1, rounds: rounds + 1, cut: 8, losses: 3, playoffWins: 2, reseed: true }, champion: null, activeJobId: 'job', error: null, parallelMatches: 2, playSettings: { firstSeed: 7, seedSource: 'fixed', aiSpeed: '1ms', matchTimeoutSeconds: 1200 } };
}
let server: LocalCompetition;
let reads: string[];
let failing: string[];
beforeEach(() => {
  localStorage.clear();
  server = swiss(100, 6); reads = []; failing = [];
  vi.mocked(api.loadCompetitionCards).mockImplementation(async () => [cardOf(server)]);
  vi.mocked(api.loadCompetitionPart).mockImplementation(async (_id, part) => {
    reads.push(part);
    if (failing.some(name => part.startsWith(name))) throw new Error('Part unavailable');
    return partOf(server, part) as never;
  });
});
afterEach(() => { cleanup(); vi.useRealTimers(); });
const show = () => render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
const region = (name: string) => within(screen.getByRole('region', { name }));

test('a large event opens on what matters: progress, live matches, the top of the standings and one round', async () => {
  const { container } = show();
  expect(await screen.findByText('Swiss round 6 of 7')).toBeInTheDocument();
  expect(screen.getByText('25 of 50 played · 1 playing · 24 left')).toBeInTheDocument();
  expect(screen.getByText('top 8, single elimination, best of 3 matches')).toBeInTheDocument();
  expect(region('Now playing').getByRole('button', { name: 'Watch live: Player 26 vs Player 76' })).toBeInTheDocument();
  expect(region('Needs attention').getByText('The game took too long.')).toBeInTheDocument();
  expect(await region('Standings').findByText('Playoff cut · top 8')).toBeInTheDocument();
  expect(region('Standings').getAllByRole('row')).toHaveLength(1 + 8 + 1);
  await waitFor(() => expect(container.querySelectorAll('.fold .match-row')).toHaveLength(10));
  expect(screen.getByRole('button', { name: /Swiss round 5/ })).toHaveTextContent('finished · 50 matches');
  // Only what is open was read: no other round, no bracket.
  expect(new Set(reads)).toEqual(new Set(['overview', 'entrants', 'standings', 'matches?stage=swiss&round=6']));
  // The seed is a detail, and the settings are one click away.
  expect(screen.queryByRole('combobox', { name: 'Matches at once' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  expect(within(screen.getByRole('region', { name: 'Details' })).getByText('7')).toBeInTheDocument();
});

test('everything can be unfolded, and what was opened is remembered for this competition', async () => {
  const page = show();
  fireEvent.click(await screen.findByRole('button', { name: 'Show all 100' }));
  expect(region('Standings').getAllByRole('row')).toHaveLength(1 + 100 + 1);
  fireEvent.click(screen.getByRole('button', { name: /Swiss round 2/ }));
  await waitFor(() => expect(screen.getAllByRole('button', { name: 'Show all 50 matches' })).toHaveLength(2));
  expect(screen.getByRole('button', { name: /Swiss round 2/ })).toHaveAttribute('aria-expanded', 'true');
  page.unmount();
  const again = show();
  await waitFor(() => expect(region('Standings').getAllByRole('row')).toHaveLength(1 + 100 + 1));
  expect(screen.getByRole('button', { name: /Swiss round 2/ })).toHaveAttribute('aria-expanded', 'true');
  again.unmount();
  render(<CompetitionHistory initialId="other" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  expect(await screen.findByRole('button', { name: /Swiss round 2/ })).toHaveAttribute('aria-expanded', 'false');
});

test('a player or a deck is found without unfolding the standings', async () => {
  show();
  await screen.findByText('Swiss round 6 of 7');
  await region('Standings').findByText('Playoff cut · top 8');
  const search = screen.getByRole('searchbox', { name: 'Find a player or a deck' });
  fireEvent.change(search, { target: { value: 'demo deck 93' } });
  expect(region('Standings').getByText('Player 93')).toBeInTheDocument();
  expect(region('Standings').getAllByRole('row')).toHaveLength(2);
  fireEvent.change(search, { target: { value: 'nobody' } });
  expect(screen.getByText('No player or deck matches.')).toBeInTheDocument();
});

test('a round shows two mirrored players and is still read from the first player to the second', async () => {
  server.entrants[0] = { ...server.entrants[0], name: 'Ada « A Very Long Nickname »', persona: { country: 'fr', portrait: 1 } };
  const { container } = show();
  await waitFor(() => expect(container.querySelectorAll('.is-round .match-row.is-duel')).toHaveLength(10));
  const [first] = container.querySelectorAll('.is-round .match-row.is-duel');
  const [left, score, right] = first.querySelector('.match-line')!.children;
  expect(score).toHaveTextContent(/^2–1$/);
  expect(left).toHaveTextContent('Ada « A Very Long Nickname »');
  // A name the row cuts is still given whole.
  expect(left).toHaveAttribute('title', 'Ada « A Very Long Nickname » · Demo deck 1');
  expect(right).toHaveTextContent('Player 51');
  expect(first.querySelector('.match-state')).toHaveTextContent('done');
});

test('a round filters its matches', async () => {
  show();
  const filters = within(await screen.findByRole('group', { name: 'Matches of Swiss round 6' }));
  fireEvent.click(filters.getByRole('button', { name: 'Errors 1' }));
  expect(region('Rounds').getAllByRole('listitem')).toHaveLength(1);
  expect(region('Rounds').getByRole('button', { name: 'Retry match' })).toBeInTheDocument();
});

test('live progress neither closes a section, nor moves the focus, nor reads again what did not change', async () => {
  vi.useFakeTimers();
  show();
  await act(async () => { await vi.advanceTimersByTimeAsync(10); });
  const old = screen.getByRole('button', { name: /Swiss round 5/ });
  await act(async () => { fireEvent.click(old); });
  const search = screen.getByRole('searchbox');
  search.focus(); fireEvent.change(search, { target: { value: 'Player 1' } });
  reads = [];
  // The live match ends and the next round starts.
  const done = server.matches.map(m => m.round === 6 ? { ...m, status: 'done' as const, winner: m.players[0], score: [2, 0] } : m);
  server = { ...server, standings: [...server.standings!].reverse().map((r, i) => ({ ...r, rank: i + 1 })), matches: [...done, ...server.matches.filter(m => m.round === 6).map((m, i) => ({ ...m, id: `m${301 + i}`, round: 7 }))] };
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(screen.getByText('Swiss round 7 of 7')).toBeInTheDocument();
  for (const round of [5, 6, 7]) expect(screen.getByRole('button', { name: new RegExp(`Swiss round ${round}`) })).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByRole('button', { name: /Swiss round 5/ })).toBe(old);
  expect(search).toHaveFocus(); expect(search).toHaveValue('Player 1');
  expect(reads.sort()).toEqual(['matches?stage=swiss&round=6', 'matches?stage=swiss&round=7', 'overview', 'standings']);
});

test('a part that fails says so on its own and can be read again', async () => {
  failing = ['standings'];
  show();
  expect(await screen.findByRole('alert')).toHaveTextContent('The standings could not be loaded; the rest of the page still works.');
  expect(await screen.findByRole('button', { name: 'Show all 50 matches' })).toBeInTheDocument();
  failing = [];
  fireEvent.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Retry' }));
  expect(await region('Standings').findByText('Playoff cut · top 8')).toBeInTheDocument();
});

test('each part shows its own placeholder while it loads', async () => {
  let release = () => {};
  const gate = new Promise<void>(resolve => { release = resolve; });
  vi.mocked(api.loadCompetitionPart).mockImplementation(async (_id, part) => { if (part !== 'overview') await gate; return partOf(server, part) as never; });
  show();
  expect(screen.getByText('Loading competition…')).toBeInTheDocument();
  expect(await screen.findByText('Swiss round 6 of 7')).toBeInTheDocument();
  expect(region('Now playing').getByText('Player 26')).toBeInTheDocument();
  expect(screen.getByText('Loading standings…')).toBeInTheDocument();
  expect(screen.getByText('Loading matches…')).toBeInTheDocument();
  await act(async () => { release(); });
  await waitFor(() => expect(screen.queryByText(/^Loading/)).toBeNull());
});

test('before the playoffs one line says who would be in; the bracket is read when it is opened', async () => {
  show();
  expect(await screen.findByText(/^If the rounds ended now: Player 1, Player 2/)).toBeInTheDocument();
  expect(reads).not.toContain('bracket');
  fireEvent.click(screen.getByRole('button', { name: /^Playoffs/ }));
  await waitFor(() => expect(reads).toContain('bracket'));
});

test('the creation form opens by itself only when there is no competition', async () => {
  const create = vi.fn();
  const page = render(<CompetitionHistory onCreate={create} form={<p>The form</p>} onWatch={vi.fn()} onReplays={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: 'New competition' }));
  expect(create).toHaveBeenCalled();
  expect(await screen.findByRole('button', { name: /Demo open/ })).toBeInTheDocument();
  expect(screen.queryByText('The form')).toBeNull();
  page.unmount();
  vi.mocked(api.loadCompetitionCards).mockResolvedValue([]);
  render(<CompetitionHistory onCreate={create} form={<p>The form</p>} onWatch={vi.fn()} onReplays={vi.fn()} />);
  expect(await screen.findByText('The form')).toBeInTheDocument();
});

test('leaving the creation form keeps what was typed', () => {
  const draft: CompetitionDraft = new Map();
  const form = <CompetitionBuilder draft={draft} agents={[]} decks={[] as DeckSummary[]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />;
  const first = render(form);
  fireEvent.change(screen.getByLabelText('Competition name'), { target: { value: 'My unfinished event' } });
  fireEvent.change(screen.getByLabelText('Competition format'), { target: { value: 'swiss' } });
  first.unmount();
  render(form);
  expect(screen.getByLabelText('Competition name')).toHaveValue('My unfinished event');
  expect(screen.getByLabelText('Competition format')).toHaveValue('swiss');
});
