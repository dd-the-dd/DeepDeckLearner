import { describe, expect, test } from 'vitest';
import { announcedChoices, openedCardChoices, type OpenedCard } from './openedCard';

const cast = (id: string, decisions: Record<string, unknown> = {}, label = 'Cast Kozilek\'s Command (X = 0)') => ({ id, kind: 'castSpell', label, decisions });

function opened(part: Partial<OpenedCard>): OpenedCard {
  return { cardInstanceId: 'command', actions: [], choices: {}, numbers: [], refusal: null, ...part };
}

describe('an opened card', () => {
  test('asks for a number before it lists what depends on it', () => {
    const card = opened({ actions: [cast('a', { xValue: 0 })], numbers: [{ decisionId: 'xValue', actionIds: ['a'], minimum: 0 }] });
    const [choice, ...others] = openedCardChoices(card);
    expect([choice.label, choice.number?.minimum, others]).toEqual(["Cast Kozilek's Command (X = …)", 0, []]);
    expect(announcedChoices(card, choice, 4)).toEqual({ decisions: { xValue: 4 } });
  });

  test('once announced, offers its actions as any other card does', () => {
    const card = opened({ choices: { decisions: { xValue: 4 } }, actions: [cast('a', { xValue: 4, mode: 'draw' }), cast('b', { xValue: 4, mode: 'scry' })] });
    expect(openedCardChoices(card).map((choice) => [choice.action.id, choice.number])).toEqual([['a', undefined], ['b', undefined]]);
  });

  test('a number belongs to the ability it is asked for', () => {
    const plain = { id: 'tap', kind: 'activateAbility', label: '{T}: Add {C}', decisions: { abilityRuleIndex: 0 } };
    const pump = { id: 'pump', kind: 'activateAbility', label: 'Activate (X = 1)', decisions: { abilityRuleIndex: 2, xValue: 1 } };
    const card = opened({ actions: [plain, pump], numbers: [{ decisionId: 'xValue', actionIds: ['pump'], minimum: 1 }] });
    const choices = openedCardChoices(card);
    expect(choices.map((choice) => choice.number?.decisionId)).toEqual([undefined, 'xValue']);
    expect(announcedChoices(card, choices[1], 3)).toEqual({ decisions: { abilityRuleIndex: 2, xValue: 3 } });
  });
});
