import { expect, test } from 'vitest';
import type { DeckSummary, ProgrammaticAgent } from './api';
import { agentChoices, defaultAgentChoice, isGeneralAgent, latestGeneralAgent } from './agent-choices';

const deck = (id: string, unavailable = false) => ({ id, name: id, format: 'legacy', version: 1, unavailable }) as DeckSummary;
const agents = [
  { id: 'a', name: 'Tempo', format: 'legacy', revision: 2, decks: [deck('d')] },
  { id: 'k', name: 'Cmdr', format: 'commander', revision: 1, decks: [deck('e')] },
  { id: 'p', name: 'Legacy pilot', format: 'legacy', revision: 3, tags: ['format-pilot'], updatedAt: '2026-12-10', decks: [deck('d')] },
  { id: 'g', name: 'Gone', format: 'legacy', revision: 1, decks: [deck('x', true)] },
] as ProgrammaticAgent[];
/** A library without a general agent: its deck pilots are listed, so a choice is never a dead end. */
const specialists = agents.filter(a => a.id !== 'p');

test('one list: format order, library order inside a format, variants after their pilot', () => {
  expect(agentChoices(specialists, { format: ['commander', 'legacy'] }).map(c => c.value)).toEqual([
    'k', 'k::playbook', 'k::playbook-v2', 'k::playbook-v3.1', 'k::playbook-v3.2', 'k::playbook-v5-known-10s', 'k::playbook-v5-discover-10s', 'a', 'a::playbook', 'a::playbook-v2', 'a::playbook-v3.1', 'a::playbook-v3.2', 'a::playbook-v5-known-10s', 'a::playbook-v5-discover-10s',
    'g', 'g::playbook', 'g::playbook-v2', 'g::playbook-v3.1', 'g::playbook-v3.2', 'g::playbook-v5-known-10s', 'g::playbook-v5-discover-10s',
  ]);
  expect(agentChoices(specialists, { format: 'legacy', variants: false }).map(c => c.label)).toEqual(['Tempo · r2', 'Gone · r1 · unavailable']);
});

test('only general agents are offered; a deck pilot stays listed while it is the current choice', () => {
  expect(agents.filter(isGeneralAgent).map(a => a.id)).toEqual(['p']);
  expect(isGeneralAgent({ ...agents[0], decks: [deck('d'), deck('e')] } as ProgrammaticAgent)).toBe(true);
  expect(isGeneralAgent({ ...agents[0], tags: ['benchmark-opponent'], decks: [deck('d'), deck('e')] } as ProgrammaticAgent)).toBe(false);
  // Legacy has its format pilot: Tempo (one deck) and Gone leave the list; Commander has none, so its pilot stays.
  expect(agentChoices(agents, { format: ['commander', 'legacy'], variants: false }).map(c => c.value)).toEqual(['k', 'p']);
  expect(agentChoices(agents, { format: 'legacy', variants: false, keep: 'a' }).map(c => c.value)).toEqual(['a', 'p']);
  // A deck no general agent plays still lists the agents that master it.
  expect(agentChoices([...agents, { id: 'q', name: 'Owner', format: 'legacy', revision: 1, decks: [deck('z')] } as ProgrammaticAgent], { masters: 'z', variants: false }).map(c => c.value)).toEqual(['q']);
  const several = { ...agents[2], tags: [], decks: [deck('d'), deck('y')] } as ProgrammaticAgent;
  expect(defaultAgentChoice([agents[0], several])).toEqual({ agent: several, playbook: false });
});

test('the same library gives every context the same agents; contexts only disable and annotate', () => {
  const plain = agentChoices(specialists).map(c => c.value);
  const league = agentChoices(specialists, { variants: 'not here', disabledReason: agent => agent.id === 'a' ? 'already in the pool' : undefined });
  expect(league.map(c => c.value)).toEqual(plain);
  expect(league.find(c => c.value === 'a')).toMatchObject({ disabled: true, label: 'Tempo · r2 · already in the pool' });
  expect(league.find(c => c.value === 'a::playbook-v2')).toMatchObject({ disabled: true, label: 'Tempo · Playbook v2 · r2 · not here' });
  expect(league.find(c => c.value === 'g')).toMatchObject({ disabled: true, reason: 'unavailable', label: 'Gone · r1 · unavailable' });
  expect(agentChoices(specialists, { note: () => 'switches table' })[0]).toMatchObject({ disabled: false, label: 'Tempo · r2 · switches table' });
});

test('the shared list offers Playbook v3.1 on every general pilot, for any deck it masters', () => {
  const legacy = agentChoices(agents, { format: 'legacy' });
  expect(legacy.map(c => c.value)).toEqual(['p', 'p::playbook', 'p::playbook-v2', 'p::playbook-v3.1', 'p::playbook-v3.2', 'p::playbook-v5-known-10s', 'p::playbook-v5-discover-10s']);
  expect(legacy.find(c => c.playbook === 'v3.1')).toMatchObject({ agent: agents[2], disabled: false, label: 'Legacy pilot · Playbook v3.1 · r3' });
  expect(agentChoices(agents, { format: 'legacy', masters: 'd' }).some(c => c.value === 'p::playbook-v3.1')).toBe(true);
});

test('the latest general agent is the format pilot in its default Playbook variant (v2), else the first available', () => {
  const legacy = agents.filter(a => a.format === 'legacy');
  expect(latestGeneralAgent(legacy)).toEqual({ agent: agents[2], playbook: 'v2' });
  expect(latestGeneralAgent(legacy, false)).toEqual({ agent: agents[2], playbook: false });
  expect(defaultAgentChoice(legacy)).toEqual({ agent: agents[2], playbook: 'v2' });
  expect(defaultAgentChoice([agents[3], agents[0]])).toEqual({ agent: agents[0], playbook: false });
});
