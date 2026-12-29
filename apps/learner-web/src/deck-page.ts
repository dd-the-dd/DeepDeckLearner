import type { DeckSiteCopy, DeckWorkspace, DeckWorkspaceCard } from './api';

export type DeckSection = DeckWorkspaceCard['section'];
export type DeckGroup = 'none' | 'type' | 'mana' | 'color' | 'tag';
export type DeckSort = 'name' | 'mana' | 'type';

export const DECK_SECTIONS: Array<{ id: DeckSection; label: string }> = [
  { id: 'commander', label: 'Commander' },
  { id: 'companion', label: 'Companion' },
  { id: 'main', label: 'Main deck' },
  { id: 'sideboard', label: 'Sideboard' },
  { id: 'considering', label: 'Considering' },
];

const TYPES = ['Battle', 'Planeswalker', 'Creature', 'Instant', 'Sorcery', 'Artifact', 'Enchantment', 'Land'];
const COLORS: Record<string, string> = { W: 'White', U: 'Blue', B: 'Black', R: 'Red', G: 'Green' };
export const CURVE_BUCKETS = ['0', '1', '2', '3', '4', '5', '6', '7+'];
/** The order of the colours in the mana curve, as on the site. */
export const CURVE_COLORS = ['W', 'U', 'B', 'R', 'G', 'C'] as const;
export type CurveColor = typeof CURVE_COLORS[number];
export const curveColorName = (color: CurveColor) => COLORS[color] ?? 'Colorless';

export const isGamePiece = (card: DeckWorkspaceCard) => Boolean(card.isToken || card.isGamePiece);
export const copies = (cards: DeckWorkspaceCard[]) => cards.reduce((sum, card) => sum + card.quantity, 0);
/** The front face decides, as on the site. */
export function cardType(card: DeckWorkspaceCard) {
  const front = (card.typeLine ?? '').split('//')[0].split(/[—-]/u)[0];
  return TYPES.find((type) => front.includes(type)) ?? (front.trim() || 'Other');
}
function cardColor(card: DeckWorkspaceCard) {
  const colors = card.colors ?? card.colorIdentity ?? [];
  return colors.length > 1 ? 'Multicolor' : COLORS[colors[0]] ?? 'Colorless';
}
function groupOf(card: DeckWorkspaceCard, group: DeckGroup) {
  if (group === 'type') return cardType(card);
  if (group === 'mana') return (card.manaValue ?? 0) >= 8 ? '8+' : String(card.manaValue ?? 0);
  if (group === 'color') return cardColor(card);
  if (group === 'tag') return [...card.tags].sort((a, b) => a.localeCompare(b))[0] ?? 'Untagged';
  return 'All cards';
}

/** One zone's cards, grouped and sorted; `index` is the card's place in the saved list. */
export function organizeCards(cards: Array<{ card: DeckWorkspaceCard; index: number }>, group: DeckGroup, sort: DeckSort) {
  const groups = new Map<string, typeof cards>();
  for (const item of cards) {
    const label = groupOf(item.card, group);
    groups.set(label, [...(groups.get(label) ?? []), item]);
  }
  const compare = (a: DeckWorkspaceCard, b: DeckWorkspaceCard) =>
    (sort === 'mana' ? (a.manaValue ?? 0) - (b.manaValue ?? 0) : sort === 'type' ? cardType(a).localeCompare(cardType(b)) : 0) || a.name.localeCompare(b.name);
  return [...groups].sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }))
    .map(([label, items]) => ({ label, total: copies(items.map((item) => item.card)), items: [...items].sort((a, b) => compare(a.card, b.card)) }));
}

/** Chance of `low` to `high` lands among `draws` cards. */
export function landOdds(cards: number, lands: number, draws: number, low: number, high: number) {
  const choose = (n: number, k: number) => { if (k < 0 || k > n) return 0; let value = 1; for (let i = 0; i < k; i += 1) value = value * (n - i) / (i + 1); return value; };
  let odds = 0;
  for (let k = low; k <= high; k += 1) odds += choose(lands, k) * choose(cards - lands, draws - k);
  return odds / choose(cards, draws);
}

/**
 * The colours a spell counts for: those of its front cost, a hybrid symbol giving both. A spell with
 * no coloured symbol takes its printed colours (Ancestral Vision), and is colorless without any.
 */
export function spellColors(card: Pick<DeckWorkspaceCard, 'manaCost' | 'typeLine' | 'colors'>): CurveColor[] {
  const symbols = [...(card.manaCost ?? '').split('//')[0].toUpperCase().matchAll(/\{([^}]+)\}/gu)].flatMap((match) => match[1].split('/'));
  const colored = CURVE_COLORS.filter((color) => color !== 'C');
  const inCost = colored.filter((color) => symbols.includes(color));
  if (inCost.length) return inCost;
  // The printed colours of a double-faced card may come from its back; without any cost they are all we have.
  const printed = card.manaCost && card.typeLine?.includes('//') ? [] : colored.filter((color) => card.colors?.includes(color));
  return printed.length ? printed : ['C'];
}

/** A number of cards, which a card of several colours can leave with a fraction: 4, 2.5, 1.33. */
export const formatShare = (share: number) => String(Math.round(share * 100) / 100);

export function deckCurve(cards: DeckWorkspaceCard[]) {
  const main = cards.filter((card) => card.section === 'main' && !isGamePiece(card));
  const lands = main.filter((card) => cardType(card) === 'Land');
  const spells = main.filter((card) => cardType(card) !== 'Land');
  const curve = CURVE_BUCKETS.map(() => 0);
  // Each bar shared between the colours of its spells; the shares add up to `curve`.
  const curveColors = CURVE_BUCKETS.map(() => ({ W: 0, U: 0, B: 0, R: 0, G: 0, C: 0 }));
  for (const card of spells) {
    const bucket = Math.min(7, Math.floor(card.manaValue ?? 0));
    curve[bucket] += card.quantity;
    const colors = spellColors(card);
    for (const color of colors) curveColors[bucket][color] += card.quantity / colors.length;
  }
  const count = copies(spells);
  return { cards: copies(main), lands: copies(lands), curve, curveColors, average: count ? spells.reduce((sum, card) => sum + (card.manaValue ?? 0) * card.quantity, 0) / count : null };
}

/** The list as text, which the site and other deck tools read back. */
export function deckListText(cards: DeckWorkspaceCard[]) {
  return DECK_SECTIONS.flatMap(({ id, label }) => {
    const zone = cards.filter((card) => card.section === id && !isGamePiece(card));
    return zone.length ? [`${id === 'main' ? 'Deck' : label}\n${zone.map((card) => `${card.quantity} ${card.name}`).join('\n')}`] : [];
  }).join('\n\n');
}

export type CardDifference = { key: string; name: string; section: DeckSection; local: number; site: number };
const cardKey = (card: DeckWorkspaceCard) => `${card.section}:${card.name.toLocaleLowerCase()}`;

/** The cards whose number of copies differs between this computer and the site, zone by zone. */
export function cardDifferences(local: DeckWorkspaceCard[], site: DeckWorkspaceCard[]): CardDifference[] {
  const rows = new Map<string, CardDifference>();
  const count = (cards: DeckWorkspaceCard[], side: 'local' | 'site') => {
    for (const card of cards) {
      const key = cardKey(card);
      const row = rows.get(key) ?? { key, name: card.name, section: card.section, local: 0, site: 0 };
      row[side] += card.quantity; rows.set(key, row);
    }
  };
  count(local, 'local'); count(site, 'site');
  const order = (section: DeckSection) => DECK_SECTIONS.findIndex((item) => item.id === section);
  return [...rows.values()].filter((row) => row.local !== row.site)
    .sort((a, b) => order(a.section) - order(b.section) || a.name.localeCompare(b.name));
}

/** The local deck with the site's value for each difference in `fromSite`. */
export function combineCopies(deck: DeckWorkspace, site: DeckSiteCopy, fromSite: ReadonlySet<string>): Partial<DeckSiteCopy> {
  const result: Partial<DeckSiteCopy> = {};
  if (fromSite.has('name')) result.name = site.name;
  if (fromSite.has('description')) result.description = site.description;
  if (fromSite.has('format')) result.format = site.format;
  const taken = cardDifferences(deck.cards, site.cards).filter((row) => fromSite.has(row.key));
  if (!taken.length) return result;
  const wanted = new Map(taken.map((row) => [row.key, row]));
  const placed = new Set<string>();
  const cards = deck.cards.flatMap((card) => {
    const row = wanted.get(cardKey(card));
    if (!row) return [card];
    if (!row.site || placed.has(row.key)) return [];
    placed.add(row.key);
    return [{ ...card, quantity: row.site }];
  });
  for (const row of taken) {
    if (!row.site || placed.has(row.key)) continue;
    const card = site.cards.find((item) => cardKey(item) === row.key);
    cards.push({ name: row.name, section: row.section, quantity: row.site, tags: card?.tags ?? [] });
  }
  return { ...result, cards };
}
