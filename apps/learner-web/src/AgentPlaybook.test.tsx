import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';

import AgentPlaybook from './AgentPlaybook';
import * as api from './api';
import type { AgentPlaybooks, ProgrammaticAgent } from './api';
import { topEntries } from './agent-playbook';

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), loadAgentPlaybooks: vi.fn() }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const agent = { id: 'programmatic-123456789abc' } as ProgrammaticAgent;
const base = { key: {}, stale: false, cuts: {}, roles: {}, choices: {} };
const playbooks: AgentPlaybooks = {
  agentId: agent.id, config: { enabled: true }, overlays: {},
  items: [
    { ...base, myDeck: { id: 'm', name: 'Lands' }, opponent: null, weights: {}, targets: {},
      cards: { 'Winding Way': { lineValue: 0.1 } }, stats: [{ id: 'library.composition', definition: 'Cards left by type', readBy: ['choices'] }],
      choices: { 'Winding Way': { decision: 'd', kind: 'cardTypeToHand', options: ['Creature', 'Land'], count: 4 } } },
    { ...base, myDeck: { id: 'm', name: 'Lands' }, opponent: { id: 'o', name: 'Delver' }, weights: { interaction: 1.2 },
      cards: {}, targets: { 'Delver of Secrets': { threat: 0.3, lineTurn: 2 } }, stats: [] },
  ],
};

test('shows the generic playbook then a matchup', async () => {
  vi.mocked(api.loadAgentPlaybooks).mockResolvedValue(playbooks);
  render(<AgentPlaybook agent={agent} />);
  const details = screen.getByText('Matchup playbooks').closest('details')!;
  details.open = true; fireEvent(details, new Event('toggle'));

  expect(await screen.findByText('library.composition')).toBeTruthy();
  expect(screen.getByText('Creature / Land by library count')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Matchup'), { target: { value: '1' } });
  expect(screen.getByText('Delver of Secrets')).toBeTruthy();
  expect(screen.getByText('×1.20')).toBeTruthy();
});

test('ranks rows and drops the empty ones', () => {
  expect(topEntries({ a: 1, b: 0, c: 3 }, (x) => x).map(([k]) => k)).toEqual(['c', 'a']);
});
