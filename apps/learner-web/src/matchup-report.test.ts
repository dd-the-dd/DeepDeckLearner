import { describe, expect, it } from 'vitest';
import { cutsOn, dropText, earlyCutTag, exchangeText, interactionTags, labelParts, leader, percent, reachText, turnText, type CardValue, type Cut, type MatchupReport } from './matchup-report';

const cut = (side: Cut['side'], card: string, line: string, weight: number): Cut => ({
  side, card, line, lineLabel: line, pieces: [], target: 'x', effect: 'damage', weight, text: '', castTurn: 2, lineTurn: 3, inTime: true,
});

describe('matchup report helpers', () => {
  it('formats probabilities, drops and turns in English', () => {
    expect(percent(0.0034)).toBe('0.3%');
    expect(percent(0.684)).toBe('68%');
    expect(dropText(0.163)).toBe('−16 pts');
    expect(dropText(0.012)).toBe('−1 pt');
    expect(dropText(0.001)).toBe('—');
    expect(turnText(2)).toBe('T2');
    expect(turnText(null, 6)).toBe('not by T6');
  });

  it('reads a reach as the share of win chance with the line count aside', () => {
    expect(reachText({ share: 0.61, points: 0.4, cut: 3, of: 8 })).toEqual({ main: '61%', detail: '3 / 8 lines' });
  });

  it('marks who is ahead, a missing value losing', () => {
    expect(leader(2, 3, true)).toBe('me');
    expect(leader(null, 4, true)).toBe('opponent');
    expect(leader(0.5, 0.5)).toBeNull();
    expect(leader(0.4, 0.9)).toBe('opponent');
  });

  it('lists the opponent cuts on a line once per card, the most reliable first', () => {
    const report = { cuts: [cut('opponent', 'Bolt', 'L1', 0.5), cut('opponent', 'Bolt', 'L1', 1), cut('opponent', 'Ping', 'L1', 0.8), cut('me', 'Mine', 'L1', 1), cut('opponent', 'Other', 'L2', 1)] } as MatchupReport;
    expect(cutsOn(report, 'me', 'L1').map(c => [c.card, c.weight])).toEqual([['Bolt', 1], ['Ping', 0.8]]);
  });

  it('splits a line label into card names', () => {
    expect(labelParts('Dark Depths → Thespian\'s Stage / Lotus Petal')).toEqual([
      { text: 'Dark Depths', card: true }, { text: ' → ', card: false }, { text: "Thespian's Stage", card: true },
      { text: ' / ', card: false }, { text: 'Lotus Petal', card: true },
    ]);
  });

  it('names the interactions of a card value and its exchange', () => {
    const row = {
      interactions: [
        { kind: 'removal', value: 0.002, dropEarly: [0.01, 0.02, 0.03], text: '' },
        { kind: 'tax', value: 0.05, dropEarly: null, text: 'x' },
        { kind: 'denial', value: 0.1, dropEarly: [0, 0.04, 0.08], text: 'y' },
        { kind: 'lock', value: 0.2, dropEarly: null, text: 'z' },
      ],
    } as CardValue;
    expect(interactionTags(row)).toEqual(['lock −20 pts', 'land denial −10 pts', 'attack tax −5 pts']);
    expect(interactionTags({} as CardValue)).toEqual([]);
    expect(earlyCutTag({ cutEarly: [0.02, 0.12, 0.09] } as CardValue, [2, 3, 4])).toBe('their T3 plan −12 pts');
    expect(earlyCutTag({ cutEarly: [0, 0.001, 0.002] } as CardValue, [2, 3, 4])).toBeNull();
    expect(earlyCutTag({} as CardValue, [2, 3, 4])).toBeNull();
    expect(exchangeText({ cards: 1, mana: 2, against: 'L' })).toBe('+1 card, +2 mana');
    expect(exchangeText({ cards: -0.64, mana: -2.4, against: 'L' })).toBe('−0.6 cards, −2.4 mana');
    expect(exchangeText(null)).toBe('');
  });
});
