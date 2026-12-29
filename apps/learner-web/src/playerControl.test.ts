import { expect, test } from 'vitest';
import { controlledDecision, controllingPlayerId, decidingPlayerId } from './playerControl';
import type { EngineView } from './LocalPixiTable';

const control = (controllerId: string, playerId: string, more = {}) => ({
  kind: 'playerControl', controllerId, playerId, window: 'nextTurn', pending: false, createdAt: 1, ...more,
});
const state = (...ruleModifiers: Array<Record<string, unknown>>): EngineView['state'] => ({
  players: ['a', 'b', 'c'].map(id => ({ id, name: `Player ${id}` })), ruleModifiers,
});

test('the controller answers, else the player asked', () => {
  expect(decidingPlayerId({ playerId: 'b' })).toBe('b');
  expect(decidingPlayerId({ playerId: 'b', decidedByPlayerId: 'a' })).toBe('a');
  expect(decidingPlayerId(null)).toBeUndefined();
});

test('the newest control in force counts, through a chain of them', () => {
  expect(controllingPlayerId(state(), 'b')).toBeNull();
  expect(controllingPlayerId(state(control('a', 'b', { pending: true })), 'b')).toBeNull();
  expect(controllingPlayerId(state(control('c', 'b', { createdAt: 5 }), control('a', 'b')), 'b')).toBe('c');
  expect(controllingPlayerId(state(control('a', 'b'), control('c', 'a')), 'b')).toBe('c');
  expect(controllingPlayerId(state(control('a', 'b'), control('b', 'a')), 'b')).toBe('a');
});

test('a controlled decision names who decides and for whom', () => {
  const view = (decision: EngineView['decision']): EngineView => ({ sessionId: 's', revision: 1, state: state(), decision });
  expect(controlledDecision(view({ id: 'd', playerId: 'b', decidedByPlayerId: 'a' })))
    .toEqual({ deciderId: 'a', decider: 'Player a', other: 'Player b' });
  expect(controlledDecision(view({ id: 'd', playerId: 'b' }))).toBeNull();
  expect(controlledDecision(view(null))).toBeNull();
});
