import { describe, expect, it } from 'vitest';
import { atLeastRows, lawMean, parseHand, percentText, pieceText, turnBars } from './matchup-lines';

describe('line analysis helpers', () => {
  it('formats probabilities in French', () => {
    expect(percentText(0.0034)).toBe('0,3 %');
    expect(percentText(0.684)).toBe('68 %');
    expect(percentText(1)).toBe('100 %');
  });

  it('draws one bar per turn, clamped to the track', () => {
    expect(turnBars([0, 0.25, 1.2])).toEqual([
      { turn: 1, width: 0, label: '0,0 %' },
      { turn: 2, width: 25, label: '25 %' },
      { turn: 3, width: 100, label: '120 %' },
    ]);
  });

  it('reads a typed hand with counts', () => {
    expect(parseHand('2 Swamp\nEntomb, Reanimate\nGriselbrand x2\n\nLotus Petal')).toEqual(
      ['Swamp', 'Swamp', 'Entomb', 'Reanimate', 'Griselbrand', 'Griselbrand', 'Lotus Petal']);
    expect(parseHand("Goryo's Vengeance ×2")).toEqual(["Goryo's Vengeance", "Goryo's Vengeance"]);
  });

  it('lists the alternatives of a piece with their copies', () => {
    const piece = { role: 'reanimation', label: '', phase: 'deploy' as const, land: false, copies: 6,
      alternatives: [{ card: 'Reanimate', copies: 4, cost: '{B}' }, { card: "Goryo's Vengeance", copies: 2, cost: '{1}{B}' }] };
    expect(pieceText(piece)).toBe("Reanimate ×4 ou Goryo's Vengeance ×2 (6 exemplaires)");
  });

  it('reads a law as its tail probabilities and its mean', () => {
    const law = [0.5, 0.25, 0.25];
    expect(atLeastRows(law)).toEqual([{ k: 1, p: 0.5 }, { k: 2, p: 0.25 }]);
    expect(lawMean(law)).toBeCloseTo(0.75);
    expect(atLeastRows([1])).toEqual([]);
  });
});
