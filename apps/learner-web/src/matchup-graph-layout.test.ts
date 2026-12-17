import { describe, expect, it } from 'vitest';
import { COLUMN_X, layeredLayout, lineRoots, RELATION } from './matchup-graph-layout';
import type { MatchupView } from './matchup-report';

const graph: MatchupView['graph'] = {
  nodes: [
    { id: 'card:me:Zeta', label: 'Zeta', kind: 'card', side: 'me' },
    { id: 'card:me:Alpha', label: 'Alpha', kind: 'card', side: 'me' },
    { id: 'card:me:Beta', label: 'Beta', kind: 'card', side: 'me' },
    { id: 'res:me:mana', label: 'Mana', kind: 'resource', side: 'me' },
    { id: 'res:me:hand', label: 'Hand', kind: 'resource', side: 'me' },
    { id: 'res:opponent:life', label: 'Life', kind: 'resource', side: 'opponent' },
    { id: 'card:opponent:Swords', label: 'Swords', kind: 'card', side: 'opponent' },
  ],
  edges: [
    { source: 'card:me:Alpha', target: 'res:me:hand', kind: 'produces' },
    { source: 'card:me:Beta', target: 'res:me:hand', kind: 'consumes' },
    { source: 'card:me:Zeta', target: 'res:me:mana', kind: 'produces' },
    { source: 'card:opponent:Swords', target: 'res:opponent:life', kind: 'produces' },
  ],
};

describe('layered matchup graph layout', () => {
  it('puts each node in its column: my cards, my resources, their resources, their cards', () => {
    const at = layeredLayout(graph);
    expect(at['card:me:Alpha'].x).toBe(COLUMN_X.myCards);
    expect(at['res:me:hand'].x).toBe(COLUMN_X.myResources);
    expect(at['res:opponent:life'].x).toBe(COLUMN_X.theirResources);
    expect(at['card:opponent:Swords'].x).toBe(COLUMN_X.theirCards);
  });

  it('keeps cards that share a resource next to each other and level with it', () => {
    const at = layeredLayout(graph);
    const order = ['card:me:Alpha', 'card:me:Beta', 'card:me:Zeta'].sort((a, b) => at[a].y - at[b].y);
    // Alpha and Beta both touch Hand, so Zeta (Mana) is never between them.
    expect(Math.abs(order.indexOf('card:me:Alpha') - order.indexOf('card:me:Beta'))).toBe(1);
    expect(Math.sign(at['res:me:hand'].y - at['res:me:mana'].y)).toBe(Math.sign(at['card:me:Alpha'].y - at['card:me:Zeta'].y));
  });

  it('is deterministic', () => {
    expect(layeredLayout(graph)).toEqual(layeredLayout({ ...graph, nodes: [...graph.nodes] }));
  });

  it('names five edge kinds with three plain words and finds a line by its cards', () => {
    expect(Object.values(RELATION).sort()).toEqual(['makes', 'stops', 'stops', 'uses', 'uses']);
    expect(lineRoots(graph, 'me', ['Alpha', 'Swords'])).toEqual(['card:me:Alpha']);
  });
});
