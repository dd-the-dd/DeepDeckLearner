import { describe, expect, test } from 'vitest';
import { clickedPayment, clickedTap, offeredActionIds, payWith, paymentWayLabel, type OpenPayment, type PaymentSource } from './paymentChoice';
import { PIXI_LABELS } from './pixiLabels';

const source = (cardInstanceId: string, symbol: string, more: Partial<PaymentSource> = {}): PaymentSource => ({
  actionId: `mana:${cardInstanceId}:${symbol}`, cardInstanceId, label: `Tap ${cardInstanceId}: Add {${symbol}}`, mana: [symbol], ...more,
});
const payment = (part: Partial<OpenPayment> = {}): OpenPayment => ({
  actionId: 'cast:elf', cost: '{1}{G}', paid: [], steps: [],
  sources: [source('forest', 'G'), source('cavern', 'C'), source('cavern', 'G', { uncounterable: true })], ...part,
});

describe('paying by clicking permanents', () => {
  test('a click taps, and a click on a chosen one puts it back', () => {
    expect(clickedPayment(payment(), 'forest')).toEqual({ proposal: { actionId: 'cast:elf', steps: ['mana:forest:G'] } });
    const chosen = payment({ steps: [source('forest', 'G'), source('cavern', 'C')], sources: [] });
    expect(clickedPayment(chosen, 'forest')).toEqual({ proposal: { actionId: 'cast:elf', steps: ['mana:cavern:C'] } });
    expect(clickedPayment(payment(), 'elf')).toBeNull();
  });
  test('a permanent that pays in different ways asks which, and says what differs', () => {
    const ways = clickedPayment(payment(), 'cavern')!.ways!;
    expect(ways.map((way) => paymentWayLabel(way, PIXI_LABELS.tableChoice))).toEqual(['{C}', '{G} · can’t be countered']);
    expect(paymentWayLabel(source('tomb', 'C', { mana: ['C', 'C'], life: 2 }), PIXI_LABELS.tableChoice)).toBe('{C}{C} · −2 life');
  });
  test('an ability that taps others asks for each of them on the table', () => {
    const druid = source('druid', 'G', { mana: ['G', 'G', 'G'], taps: 3, tappable: ['druid', 'a', 'b', 'c'] });
    const elves = payment({ sources: [druid, source('a', 'G')] });
    expect(clickedPayment(elves, 'druid')).toEqual({ ways: [druid] });
    expect(clickedTap(elves, druid, [], 'forest')).toBeNull();
    expect(clickedTap(elves, druid, ['a'], 'a')).toEqual({ chosen: [] });
    expect(clickedTap(elves, druid, ['a'], 'c')).toEqual({ chosen: ['a', 'c'] });
    const step = 'mana:druid:G=a,c,druid';
    expect(clickedTap(elves, druid, ['a', 'c'], 'druid')?.proposal).toEqual({ actionId: 'cast:elf', steps: [step] });
    // Put back by one it tapped; the Druid itself is used once more.
    const again = payment({ steps: [{ ...druid, actionId: 'mana:druid:G=a,b,c', tapped: ['a', 'b', 'c'] }], sources: [druid] });
    expect(clickedPayment(again, 'b')).toEqual({ proposal: { actionId: 'cast:elf', steps: [] } });
    expect(clickedPayment(again, 'druid')).toEqual({ ways: [druid] });
    // Nothing to choose: they are all tapped.
    const three = payment({ sources: [{ ...druid, tappable: ['a', 'b', 'c'] }] });
    expect(clickedPayment(three, 'druid')?.proposal?.steps).toEqual(['mana:druid:G=a,b,c']);
  });
  test('the rest can be paid automatically', () => {
    expect(payWith(payment(), [source('forest', 'G')], true)).toEqual({ actionId: 'cast:elf', steps: ['mana:forest:G'], confirm: true });
  });
  test('the actions grouped behind one button are offered too', () => {
    expect([...offeredActionIds([{ id: 'a', engineTargetActions: [{ id: 'a' }, { id: 'b' }] }, { id: 'c' }])]).toEqual(['a', 'b', 'c']);
  });
});
