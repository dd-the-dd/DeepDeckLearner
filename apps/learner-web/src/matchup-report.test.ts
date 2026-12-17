import { describe, expect, it } from 'vitest';
import { answerGrid, at, convertText, delayText, versusMargin, marginText, rankCuts, spanText, versusLines, versusSummary, worstCut, type PlanVersus, type Plan, type VersusCut, answerImpactText, answersBy, answerTimingText, cutsOn, listText, shortName, synergyPhrase, synergySize, dropText, earlyCutTag, exchangeText, interactionTags, labelParts, leader, percent, reachText, turnText, type CardValue, type Cut, type MatchupReport } from './matchup-report';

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

  it('groups the cuts by answering card, sorted by how much of the early plan they take', () => {
    const at = (card: string, line: string, target: string, text: string, inTime: boolean): Cut => ({
      side: 'opponent', card, line, lineLabel: line, pieces: [], target, effect: 'counter', weight: 1, text, castTurn: inTime ? 1 : 4, lineTurn: 2, inTime,
    });
    const value = (card: string, cutEarly: number[]) => ({ card, cutEarly } as unknown as CardValue);
    const report = {
      horizon: 10, earlyTurns: [2, 3, 4],
      plans: { me: [{}, {}, {}], opponent: [] },
      cards: { me: [], opponent: [value('Daze', [0.13, 0.04, 0.03]), value('Force of Will', [0.12, 0.15, 0.17])] },
      cuts: [
        at('Daze', 'l1', 'Ral, Monsoon Mage // Ral, Leyline Prodigy', 'counters Ral (1/3)', true),
        at('Force of Will', 'l1', 'Ral, Monsoon Mage // Ral, Leyline Prodigy', 'counters Ral (1/3)', true),
        at('Force of Will', 'l2', 'Grapeshot', 'counters Grapeshot', true),
        { ...at('Force of Will', 'l2', 'Goblin token', 'exiles Goblin token (1/1)', false), effect: 'exile' },
        at('Karakas', 'l1', 'Ral, Monsoon Mage // Ral, Leyline Prodigy', 'bounces Ral (1/3)', false),
      ],
    } as unknown as MatchupReport;
    const answers = answersBy(report, 'opponent');
    expect(answers.map(a => a.card)).toEqual(['Force of Will', 'Daze', 'Karakas']);
    const force = answers[0];
    expect(force.actions).toEqual([{ verb: 'counters', targets: ['Ral, Monsoon Mage', 'Grapeshot'] }, { verb: 'exiles', targets: ['Goblin token'] }]);
    expect(force.lines.map(l => [l.id, l.inTime])).toEqual([['l1', true], ['l2', true]]);
    expect(force.of).toBe(3);
    expect(answerImpactText(force)).toBe('Takes 17 points off your chance to be ready by T4.');
    expect(answerTimingText(force, 10)).toBe('In time: castable T1, the line comes T2.');
    expect(answerImpactText(answers[2])).toBe('Barely slows your early plan.');
    expect(answerTimingText(answers[2], 10)).toBe('Too late: castable T4, the line comes T2.');
    expect(answersBy(report, 'me')).toEqual([]);
  });

  it('shortens double-faced names and joins lists in English', () => {
    expect(shortName('Ral, Monsoon Mage // Ral, Leyline Prodigy')).toBe('Ral, Monsoon Mage');
    expect(listText(['a'])).toBe('a');
    expect(listText(['a', 'b', 'c'])).toBe('a, b and c');
  });

  it('reads a synergy in plain words, verbs agreeing with the lists', () => {
    const group = { side: 'me' as const, resource: 'Spells on the stack', from: ['Ral', 'Grapeshot'], to: ['Grapeshot'], relations: ['reads'] };
    expect(synergyPhrase(group)).toEqual({ title: 'Spells cast this turn', use: 'counts the spells cast this turn', make: 'add to the spell count' });
    expect(synergySize(group)).toBe(2);
    expect(synergyPhrase({ ...group, resource: 'Mystery', from: ['A'], to: ['B', 'C'] })).toEqual({ title: 'Mystery', use: 'use it', make: 'adds to mystery' });
  });
});

describe('plan.versus helpers', () => {
  const cut = (card: string, target: string, outcome: VersusCut['outcome'], curve: number[], extra: Partial<VersusCut> = {}): VersusCut =>
    ({ card, target, timing: 'after', outcome, curve, text: `${card} on ${target}`, ...extra });
  const versus = (fatal: number[], cutCurve: number[], cuts: VersusCut[]): PlanVersus => ({
    horizon: 5, drop: [0.1, 0.4, 0.6, 0.8, 0.9], fatal, cut: cutCurve, bigCut: cutCurve.map(p => p / 2), delay: 2, delayText: 'attacks twice', cuts, protections: [],
  });
  const linePlan = (id: string, rank: number, v: PlanVersus) => ({ id, rank, label: id, versus: v }) as unknown as Plan;

  it('spans, delays and margins read in plain words', () => {
    expect(spanText([0, 0.1, 0.4, 0.6, 0.9], 5)).toBe('T2 earliest · T4 typical');
    expect(spanText([0, 0, 0.1, 0.2, 0.3], 5)).toBe('T3 earliest · T4 typical');
    expect(spanText([0, 0, 0, 0, 0], 5)).toBe('not by T5');
    expect([delayText(null), delayText(0), delayText(1), delayText(2)]).toEqual(["doesn't kill alone", 'same turn', '+1 turn', '+2 turns']);
    expect(marginText(0.124)).toBe('+12 pts');
    expect(marginText(-0.08)).toBe('−8 pts');
    expect(at([0.1, 0.2], 5)).toBe(0.2);
    expect([convertText('big>none'), convertText('small>slow')]).toEqual(['big cut → no cut', 'small cut → slowed']);
  });

  it('ranks cuts, finds the worst answer, sorts lines by margin and builds the grid', () => {
    const big = cut('Swords to Plowshares', 'Dreadnought', 'big', [0, 0.2, 0.3, 0.4, 0.5]);
    const slow = cut('Daze', 'Dreadnought', 'slow', [0.3, 0.5, 0.6, 0.7, 0.8], { timing: 'response' });
    const none = cut('Orcish Bowmasters', 'Karn', 'none', [0, 0, 0, 0, 0], { reason: '1 damage kills neither' });
    const a = versus([0, 0, 0.2, 0.4, 0.6], [0, 0.2, 0.3, 0.5, 0.7], [none, big, slow]);
    const b = versus([0, 0.3, 0.5, 0.7, 0.8], [0, 0.1, 0.2, 0.3, 0.4], [cut('Swords to Plowshares', 'Mole Man', 'small', [0, 0.1, 0.2, 0.3, 0.4])]);
    expect(rankCuts(a.cuts, 5).map(c => c.card)).toEqual(['Daze', 'Swords to Plowshares', 'Orcish Bowmasters']);
    expect(worstCut(a)?.card).toBe('Swords to Plowshares');
    const lines = versusLines([linePlan('a', 1, a), linePlan('b', 2, b), { id: 'c', rank: 3 } as unknown as Plan]);
    expect(lines.map(l => l.plan.id)).toEqual(['b', 'a']);
    expect(lines[0].margin).toBeCloseTo(0.4);
    const summary = versusSummary(lines)!;
    expect(summary).toMatchObject({ anyFatal: 0.8, allCut: 0.4, exact: false });
    const totals = { horizon: 5, anyFatal: [0, 0.1, 0.3, 0.6, 0.9], allCut: [0, 0, 0.1, 0.2, 0.25], samples: 4000, unread: [{ card: 'Massacre', reason: 'sweepers are not read yet' }] };
    expect(versusSummary(lines, totals)).toMatchObject({ anyFatal: 0.9, allCut: 0.25, exact: true });
    expect(summary.best).toEqual({ card: 'Swords to Plowshares', lines: 2, of: 2, p: 0.5 });
    const grid = answerGrid(lines);
    expect(grid[0].card).toBe('Swords to Plowshares');
    expect(grid[0].cells.map(c => c?.outcome)).toEqual(['small', 'big']);
    expect(answerGrid(lines, totals.unread).at(-1)).toEqual({ card: 'Massacre', cells: [null, null], unread: 'sweepers are not read yet' });
    expect(grid.find(r => r.card === 'Daze')!.cells[0]).toBeNull();
  });

  it('reads misses as greyed cells and lines with no lethal by in play', () => {
    const lock = { ...versus([0, 0, 0, 0, 0], [0, 0.1, 0.1, 0.2, 0.3], []), fatal: null, misses: [{ card: 'Orcish Bowmasters', reason: '1 damage' }] };
    expect(versusMargin(lock)).toBeCloseTo(0.6);
    const lines = versusLines([linePlan('lock', 1, lock)]);
    expect(versusSummary(lines)!.anyFatal).toBeNull();
    expect(answerGrid(lines)[0].cells[0]).toMatchObject({ card: 'Orcish Bowmasters', outcome: 'none', reason: '1 damage' });
  });
});
