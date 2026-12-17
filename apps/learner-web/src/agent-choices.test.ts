import { expect, test } from 'vitest';
import type { ProgrammaticAgent } from './api';
import { agentChoices, defaultAgentChoice, latestGeneralAgent } from './agent-choices';

const deck = (id: string, unavailable = false) => ({ id, name: id, format: 'legacy', version: 1, unavailable });
const agents = [
  { id: 'a', name: 'Tempo', format: 'legacy', revision: 2, decks: [deck('d')] },
  { id: 'k', name: 'Cmdr', format: 'commander', revision: 1, decks: [deck('e')] },
  { id: 'p', name: 'Legacy pilot', format: 'legacy', revision: 3, tags: ['format-pilot'], updatedAt: '2026-12-10', decks: [deck('d')] },
  { id: 'g', name: 'Gone', format: 'legacy', revision: 1, decks: [deck('x', true)] },
] as ProgrammaticAgent[];

test('one list: format order, library order inside a format, variants after their pilot', () => {
  expect(agentChoices(agents, { format: ['commander', 'legacy'] }).map(c => c.value)).toEqual([
    'k', 'k::playbook', 'k::playbook-v2', 'a', 'a::playbook', 'a::playbook-v2', 'p', 'p::playbook', 'p::playbook-v2', 'g', 'g::playbook', 'g::playbook-v2',
  ]);
  expect(agentChoices(agents, { format: 'legacy', variants: false }).map(c => c.label)).toEqual(['Tempo · r2', 'Legacy pilot · r3', 'Gone · r1 · unavailable']);
});

test('the same library gives every context the same agents; contexts only disable and annotate', () => {
  const plain = agentChoices(agents).map(c => c.value);
  const league = agentChoices(agents, { variants: 'not here', disabledReason: agent => agent.id === 'a' ? 'already in the pool' : undefined });
  expect(league.map(c => c.value)).toEqual(plain);
  expect(league.find(c => c.value === 'a')).toMatchObject({ disabled: true, label: 'Tempo · r2 · already in the pool' });
  expect(league.find(c => c.value === 'p::playbook-v2')).toMatchObject({ disabled: true, label: 'Legacy pilot · Playbook v2 · r3 · not here' });
  expect(league.find(c => c.value === 'g')).toMatchObject({ disabled: true, reason: 'unavailable', label: 'Gone · r1 · unavailable' });
  expect(agentChoices(agents, { note: () => 'switches table' })[0]).toMatchObject({ disabled: false, label: 'Tempo · r2 · switches table' });
});

test('the latest general agent is the format pilot in its newest Playbook variant, else the first available', () => {
  const legacy = agents.filter(a => a.format === 'legacy');
  expect(latestGeneralAgent(legacy)).toEqual({ agent: agents[2], playbook: 'v2' });
  expect(latestGeneralAgent(legacy, false)).toEqual({ agent: agents[2], playbook: false });
  expect(defaultAgentChoice(legacy)).toEqual({ agent: agents[2], playbook: 'v2' });
  expect(defaultAgentChoice([agents[3], agents[0]])).toEqual({ agent: agents[0], playbook: false });
});
