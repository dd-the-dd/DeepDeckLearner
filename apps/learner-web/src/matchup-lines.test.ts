import { describe, expect, it } from 'vitest';
import { atLeastRows, lawMean, parseHand } from './matchup-lines';

describe('line analysis helpers', () => {
  it('reads a typed hand with counts', () => {
    expect(parseHand('2 Swamp\nEntomb, Reanimate\nGriselbrand x2\n\nLotus Petal')).toEqual(
      ['Swamp', 'Swamp', 'Entomb', 'Reanimate', 'Griselbrand', 'Griselbrand', 'Lotus Petal']);
    expect(parseHand("Goryo's Vengeance ×2")).toEqual(["Goryo's Vengeance", "Goryo's Vengeance"]);
  });

  it('reads a law as its tail probabilities and its mean', () => {
    const law = [0.5, 0.25, 0.25];
    expect(atLeastRows(law)).toEqual([{ k: 1, p: 0.5 }, { k: 2, p: 0.25 }]);
    expect(lawMean(law)).toBeCloseTo(0.75);
    expect(atLeastRows([1])).toEqual([]);
  });
});
