import { describe, expect, it } from 'vitest';
import { foldLinks, layout, neighbourhood, provenanceText, type GraphEdge, type GraphNode, type MatchupAnalysis } from './matchup-analysis';

const p = (card: string | null, ability = 0, path = 'rules[0].effects[0]') => ({ card, ability, path });
const card = (side: 'me' | 'opponent', name: string): GraphNode => ({ id: `card:${side}:${name}`, type: 'card', label: name, side });
const ability = (side: 'me' | 'opponent', name: string): GraphNode => ({ id: `ability:${side}:${name}:0`, type: 'ability', label: name, side, card: name });
const resource = (side: 'me' | 'opponent', name: string): GraphNode => ({ id: `res:${side}:${name}`, type: 'resource', label: name, side, resource: name });
let n = 0;
const edge = (type: string, from: string, to: string, side: 'me' | 'opponent', extra: Partial<GraphEdge> = {}): GraphEdge =>
  ({ id: `e${n++}`, type, from, to, side, provenance: p(from), ...extra });

// Treasure Hunt fills my hand; Manabond moves lands from it; Field triggers on lands
// entering and requires distinct names; the opponent's Surgical Extraction takes my graveyard.
const graph: MatchupAnalysis['graph'] = {
  nodes: [
    card('me', 'Treasure Hunt'), ability('me', 'Treasure Hunt'),
    card('me', 'Manabond'), ability('me', 'Manabond'),
    card('me', 'Field of the Dead'), ability('me', 'Field of the Dead'),
    card('opponent', 'Surgical Extraction'), ability('opponent', 'Surgical Extraction'),
    resource('me', 'hand'), resource('me', 'lands'), resource('me', 'graveyard'), resource('me', 'creatures'),
    { id: 'event:me:landEnters', type: 'event', label: 'Un terrain arrive', side: 'me' },
    { id: 'cond:me:Field of the Dead:0', type: 'condition', label: 'distinct >= 7', side: 'me', card: 'Field of the Dead' },
  ],
  edges: [
    edge('produces', 'ability:me:Treasure Hunt:0', 'res:me:hand', 'me'),
    edge('moves', 'res:me:hand', 'res:me:lands', 'me', { via: 'ability:me:Manabond:0' }),
    edge('signals', 'res:me:lands', 'event:me:landEnters', 'me'),
    edge('triggersOn', 'event:me:landEnters', 'ability:me:Field of the Dead:0', 'me'),
    edge('reads', 'res:me:lands', 'cond:me:Field of the Dead:0', 'me'),
    edge('requires', 'cond:me:Field of the Dead:0', 'ability:me:Field of the Dead:0', 'me'),
    edge('produces', 'ability:me:Field of the Dead:0', 'res:me:creatures', 'me'),
    edge('reads', 'res:me:graveyard', 'ability:me:Field of the Dead:0', 'me'),
    edge('moves', 'res:me:graveyard', 'res:me:hand', 'opponent', { via: 'ability:opponent:Surgical Extraction:0' }),
  ],
  unmapped: [],
  cards: [],
};

describe('matchup analysis helpers', () => {
  const links = foldLinks(graph);

  it('folds abilities, conditions and events into card links', () => {
    const field = links.filter(l => l.card === 'card:me:Field of the Dead').map(l => `${l.direction}:${l.kind}:${l.resource}`);
    expect(field).toEqual(expect.arrayContaining([
      'in:triggersOn:res:me:lands', 'in:requires:res:me:lands', 'out:produces:res:me:creatures',
    ]));
    expect(links).toContainEqual(expect.objectContaining({ card: 'card:me:Manabond', direction: 'out', kind: 'movesTo', resource: 'res:me:lands' }));
  });

  it('highlights what a card produces, what feeds it and what threatens it', () => {
    const field = neighbourhood(links, 'card:me:Field of the Dead');
    expect([...field.produces]).toEqual(['res:me:creatures']);
    expect(field.feeds).toEqual(new Set(['card:me:Manabond']));
    expect(field.threats).toEqual(new Set(['card:opponent:Surgical Extraction']));
    expect(neighbourhood(links, 'card:me:Manabond').feeds).toEqual(new Set(['card:me:Treasure Hunt']));
  });

  it('lays cards out in side columns with resources between', () => {
    const { placed, height } = layout(graph, links, 900);
    const x = (id: string) => placed.find(item => item.id === id)?.x;
    expect(x('card:me:Manabond')).toBeLessThan(x('res:me:hand') ?? 0);
    expect(x('card:opponent:Surgical Extraction')).toBeGreaterThan(x('res:me:hand') ?? 0);
    expect(height).toBeGreaterThan(0);
  });

  it('writes provenance in French', () => {
    expect(provenanceText({ card: 'Manabond', ability: 0, path: 'rules[0].effects[0]' })).toBe('Manabond · capacité 0 · rules[0].effects[0]');
    expect(provenanceText({ card: null, ability: null, path: 'rules of the game' })).toBe('rules of the game');
  });
});
