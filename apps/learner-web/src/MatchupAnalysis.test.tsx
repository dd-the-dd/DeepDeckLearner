import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import * as api from './api';
import MatchupAnalysis from './MatchupAnalysis';
import type { MatchupGraph, MatchupReport } from './matchup-report';

vi.mock('./api', async original => ({ ...await original<typeof import('./api')>(), analyzeMatchup: vi.fn(), analyzeMatchupReport: vi.fn(), analyzeLines: vi.fn() }));
vi.mock('./MatchupGraph', () => ({ default: () => <div>graph canvas</div> }));

const decks = [
  { id: 'a', name: 'Dune Bullies', version: 9, format: 'legacy' },
  { id: 'b', name: 'Lands', version: 2, format: 'legacy' },
] as unknown as api.DeckSummary[];
const reach = (share: number) => ({ share, points: share / 2, cut: 1, of: 4 });
const plan = (id: string, label: string) => ({
  id, rank: 1, label, curve: [0, 0.3, 0.6, 0.7, 0.8, 0.9], firstTurn: 2, turn50: 3, typicalTurn: 3, method: 'exact', cards: [],
  steps: [{ phase: 'deploy' as const, text: 'cast it' }], mana: { setup: '', deploy: '{B}' }, notes: [],
});
function report(onThePlay: boolean): MatchupReport {
  return {
    decks: { me: { id: 'a', name: 'Dune Bullies' }, opponent: { id: 'b', name: 'Lands' } }, onThePlay, horizon: 6,
    verdict: {
      me: { speed: 2, anyCurve: [0, 0.6, 0.8, 0.9, 0.95, 0.97], consistency: 0.97, bestLine: { id: 'm1', label: 'Dreadnought / Torpor Orb', p6: 0.8, turn50: 2 }, interaction: reach(0.61), vulnerability: reach(0.2) },
      opponent: { speed: null, anyCurve: [0, 0, 0.1, 0.2, 0.3, 0.5], consistency: 0.5, bestLine: null, interaction: reach(0.2), vulnerability: reach(0.61) },
    },
    plans: { me: [plan('m1', 'Dreadnought / Torpor Orb')], opponent: [plan('o1', 'Mole Man, Moloid Master')] },
    cards: {
      me: [
        { card: 'Self-Destruct', copies: 3, drop4: 0, drop6: 0, cutValue: 0.06, lines: [], cuts: ['o1'], cutBy: [], tone: 'good', reason: 'kills Mole Man: −6 pts of their win chance by T6' },
        { card: 'Orcish Bowmasters', copies: 1, drop4: 0, drop6: 0, cutValue: 0.01, lines: [], cuts: ['o1'], cutBy: [], tone: 'bad', reason: 'kills Mole Man, Moloid Master (1 copy) only' },
      ],
      opponent: [],
    },
    slots: { me: [{ cards: ['Karn, Argent Defender', 'Torpor Orb'], drop4: 0.02, drop6: 0.02, lines: ['m1'] }], opponent: [] },
    cuts: [{ side: 'me', card: 'Self-Destruct', line: 'o1', lineLabel: 'Mole Man, Moloid Master', pieces: ['Mole Man, Moloid Master'], target: 'Mole Man', effect: 'damage', weight: 1, text: 'deals 2 damage to Mole Man', castTurn: 2, lineTurn: 3, inTime: true }],
  };
}
const graph: MatchupGraph = {
  decks: [{ id: 'a', name: 'Dune Bullies', side: 'me' }, { id: 'b', name: 'Lands', side: 'opponent' }],
  view: { graph: { nodes: [], edges: [] }, details: [{ side: 'opponent', resource: 'Lands in play', from: ['Exploration'], to: ['Field of the Dead'], relations: ['feeds'] }], images: {} },
  analysis: { coverage: { bySide: { me: { cards: 10, mapped: 9, unmapped: 1, noRules: [] } } } },
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.analyzeMatchup).mockResolvedValue(graph);
  vi.mocked(api.analyzeMatchupReport).mockImplementation(async (_a, _b, _f, play) => report(play ?? true));
});
afterEach(cleanup);

test('shows the side-by-side verdict and the server-computed card values', async () => {
  render(<MatchupAnalysis decks={decks} deckA="a" deckB="b" onChange={vi.fn()} onBack={vi.fn()} />);
  const verdict = await screen.findByRole('region', { name: 'Verdict' });
  expect(within(verdict).getByText('T2')).toBeInTheDocument();
  expect(within(verdict).getByText('not by T6')).toBeInTheDocument();
  expect(within(verdict).getAllByText('61%')).toHaveLength(2);
  expect(api.analyzeMatchupReport).toHaveBeenCalledWith('a', 'b', 'legacy', true);
  expect(screen.getAllByText('kills Mole Man, Moloid Master (1 copy) only').length).toBeGreaterThan(0);
  expect(screen.getByText(/Interchangeable cards/)).toBeInTheDocument();
});

test('the play / draw toggle refetches the report and the tabs switch views', async () => {
  render(<MatchupAnalysis decks={decks} deckA="a" deckB="b" onChange={vi.fn()} onBack={vi.fn()} />);
  await screen.findByRole('region', { name: 'Verdict' });
  fireEvent.click(screen.getByRole('radio', { name: 'On the draw' }));
  await waitFor(() => expect(api.analyzeMatchupReport).toHaveBeenLastCalledWith('a', 'b', 'legacy', false));
  expect(await screen.findByText(/Me · on the draw/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Interactions' }));
  expect(screen.getByText('deals 2 damage to Mole Man')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Details' }));
  expect(screen.getByText('Lands in play')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Graph' }));
  expect(screen.getByText('graph canvas')).toBeInTheDocument();
  expect(screen.getByText(/9\/10 cards fully read/)).toBeInTheDocument();
});

test('swapping the decks goes through the URL', async () => {
  const change = vi.fn();
  render(<MatchupAnalysis decks={decks} deckA="a" deckB="b" onChange={change} onBack={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Swap decks' }));
  expect(change).toHaveBeenCalledWith('b', 'a');
});
