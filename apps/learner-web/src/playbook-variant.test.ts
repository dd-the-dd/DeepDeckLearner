import { expect, test } from 'vitest';

import type { DeckPlaybookStatus, Job, ProgrammaticAgent } from './api';
import { agentOptionValue, parseAgentOption, playbookProgressLabel, playbookStatusLabel, supportsPlaybookVariant } from './playbook-variant';

const pilot = { id: 'programmatic-123456789abc', format: 'legacy', tags: [], strategyGraph: {} } as unknown as ProgrammaticAgent;
const status = (patch: Partial<DeckPlaybookStatus>): DeckPlaybookStatus => ({ deckId: 'd', state: 'current', compiledAt: null, checkedAt: null, rulesChange: null, ...patch });

test('Legacy and Commander pilots without their own playbook and outside the frozen bench get a variant', () => {
  expect(supportsPlaybookVariant(pilot)).toBe(true);
  expect(supportsPlaybookVariant({ ...pilot, format: 'commander' })).toBe(true);
  expect(supportsPlaybookVariant({ ...pilot, tags: ['benchmark-opponent'] })).toBe(false);
  expect(supportsPlaybookVariant({ ...pilot, strategyGraph: { playbook: { enabled: true } } } as unknown as ProgrammaticAgent)).toBe(false);
});

test('the agent picker value carries the variant', () => {
  expect(parseAgentOption(agentOptionValue(pilot.id, true))).toEqual({ agentId: pilot.id, playbook: true });
  expect(parseAgentOption(agentOptionValue(pilot.id))).toEqual({ agentId: pilot.id, playbook: false });
  expect(parseAgentOption(agentOptionValue(pilot.id, 'v2'))).toEqual({ agentId: pilot.id, playbook: 'v2' });
  expect(agentOptionValue(pilot.id, 'v2')).not.toBe(agentOptionValue(pilot.id, true));
  expect(parseAgentOption(agentOptionValue(pilot.id, 'v3.1'))).toEqual({ agentId: pilot.id, playbook: 'v3.1' });
  expect(agentOptionValue('random', true)).toBe('random');
});

test('status and progress labels', () => {
  expect(playbookStatusLabel(status({ state: 'missing' }))).toMatch(/No playbook yet/);
  expect(playbookStatusLabel(status({ state: 'code' }))).toMatch(/older analysis/);
  expect(playbookStatusLabel(status({ state: 'rules', rulesChange: { at: '2026-12-02T08:00:00+00:00', cards: ['A', 'B'] } })))
    .toBe('Rules changed on 2026-12-02: A, B. It is recompiled at the next Playbook match.');
  expect(playbookStatusLabel(status({ checkedAt: '2026-12-03T00:00:00+00:00', rulesChange: { at: '2026-12-02T00:00:00+00:00', cards: ['A'] } })))
    .toBe('Up to date (rules checked 2026-12-03). Last rules change on 2026-12-02: A.');
  const job = (playbook: NonNullable<Job['details']>['playbook']) => ({ details: { playbook } }) as Job;
  expect(playbookProgressLabel(job({ state: 'preparing', deck: 'Lands', index: 1, total: 2 }))).toBe('Preparing the playbook… Lands (1/2)');
  expect(playbookProgressLabel(job({ state: 'fallback', note: 'Playing without a playbook for Lands.' }))).toBe('Playing without a playbook for Lands.');
  expect(playbookProgressLabel({ details: null } as Job)).toBe('');
});

test('a Playbook v5 option keeps what it knows and its time', () => {
  for (const playbook of ['v5-known-0.4s', 'v5-known-2s', 'v5-discover-20s'] as const) {
    expect(parseAgentOption(agentOptionValue(pilot.id, playbook))).toEqual({ agentId: pilot.id, playbook });
  }
});
