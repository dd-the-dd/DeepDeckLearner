import { describe, expect, it } from 'vitest';
import type { CastCard, CastLayer, CastRoute } from './matchup-analysis';
import { piecesByTurn, routeCards, routeRows, tempoVerdict, turnText } from './matchup-cast';

const route = (id: string, routeKind: string, turn80: number | null, pieces = 1): CastRoute => ({
  id, routeKind, label: id, turn80, meanTurn: turn80 ?? 11, mana: 2, tempo: 1, free: false,
  castableCurve: [], piecesCurve: [pieces * 0.25, pieces * 0.5, pieces * 0.75, pieces],
});
const griselbrand: CastCard = {
  card: 'Griselbrand', side: 'opponent', intended: 'reanimate', fallback: 'hard', turn80: 2,
  routes: [route('reanimate', 'reanimation', 2, 0.4), route('hard', 'hardCast', null)],
};
const bolt: CastCard = { card: 'Lightning Bolt', side: 'me', intended: 'b', fallback: null, turn80: 1, routes: [route('b', 'hardCast', 1)] };
const layer: CastLayer = {
  cards: [griselbrand, bolt, { ...griselbrand, card: 'Atraxa', turn80: 3 }],
  decks: {},
  keyThreats: { 'opponent:Atraxa': { card: 'Atraxa', side: 'opponent', turn80: 3, redundancy: 2,
    zones: { hand: { meanTurn: 5, value: .5 }, graveyard: { meanTurn: 2, value: .8 }, library: { meanTurn: 8, value: .3 } } } },
  routeCuts: [],
};

describe('cast layer helpers', () => {
  it('flags the intended route and the hard-cast fallback', () => {
    const rows = routeRows(griselbrand);
    expect(rows.map(r => [r.id, r.intended, r.fallback])).toEqual([['reanimate', true, false], ['hard', false, true]]);
  });

  it('lists multi-route cards of one side, key threats first', () => {
    expect(routeCards(layer, 'opponent').map(c => c.card)).toEqual(['Atraxa', 'Griselbrand']);
    expect(routeCards(layer, 'me')).toEqual([]);
  });

  it('formats turns, pieces and the race verdict in French', () => {
    expect(turnText(null)).toBe('après le tour 10');
    expect(piecesByTurn(griselbrand.routes[0])).toBe('40 %');
    const deck = (turn: number | null) => ({ side: 'me' as const, earliestWinTurn: turn, plan: [], meanMana: 1, meanTempo: 1, freeSpells: 0, curve: {} });
    expect(tempoVerdict(deck(6), deck(3))).toBe("L'adversaire gagne en premier sur le papier (tour 3 contre tour 6).");
    expect(tempoVerdict(deck(4), deck(null))).toContain('Mon deck gagne en premier');
  });
});
