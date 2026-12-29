import { useMemo, useState, type ReactNode } from 'react';
import type { DeckWorkspaceCard } from './api';
import { copies, CURVE_BUCKETS, CURVE_COLORS, curveColorName, deckCurve, DECK_SECTIONS, formatShare, isGamePiece, landOdds, organizeCards, type DeckGroup, type DeckSection, type DeckSort } from './deck-page';
import { ManaCost } from './DeckVisuals';
import { cachedScryfallImage } from './scryfall-image';

const percent = (value: number) => `${Math.round(value * 100)}%`;

/** The card under the pointer, large, beside the list. */
export function DeckCardPreview({ card }: { card?: DeckWorkspaceCard }) {
  const image = cachedScryfallImage(card?.imageUri);
  return <aside className="deck-page-preview" aria-label="Current card">
    {image ? <img src={image} alt={card?.name} /> : <span className="deck-page-preview-empty">{card ? card.name : 'Point at a card to see it here.'}</span>}
    {card && <><strong>{card.name} {card.manaCost && <ManaCost value={card.manaCost} />}</strong><span>{card.typeLine}</span>{card.oracleText && <p>{card.oracleText}</p>}</>}
  </aside>;
}

/** The mana curve and opening-hand land odds, recomputed as the deck changes. */
export function DeckCurve({ cards }: { cards: DeckWorkspaceCard[] }) {
  const stats = useMemo(() => deckCurve(cards), [cards]);
  if (!stats.cards) return null;
  const tallest = Math.max(1, ...stats.curve); const draws = Math.min(7, stats.cards);
  const shown = CURVE_BUCKETS.map((_, i) => CURVE_COLORS.filter((color) => stats.curveColors[i][color] > 0));
  const legend = CURVE_COLORS.filter((color) => shown.some((colors) => colors.includes(color)));
  return <section className="deck-page-curve" aria-label="Mana curve and lands">
    <figure aria-label="Spells by mana value and color">
      <div className="deck-page-curve-bars">{CURVE_BUCKETS.map((bucket, i) => {
        const total = `${stats.curve[i]} ${stats.curve[i] === 1 ? 'card' : 'cards'}`;
        const shares = shown[i].map((color) => ({ color, name: curveColorName(color), share: formatShare(stats.curveColors[i][color]) }));
        return <div key={bucket} className="deck-page-curve-bar" role="img" tabIndex={shares.length ? 0 : undefined}
          aria-label={`Mana value ${bucket}: ${[total, ...shares.map(({ name, share }) => `${share} ${name}`)].join(', ')}`}>
          <b>{stats.curve[i] || ''}</b>
          <span className="deck-page-curve-track">{shares.length > 0 && <span className="deck-page-curve-stack" style={{ height: `${stats.curve[i] / tallest * 100}%` }}>
            {shares.map(({ color }) => <i key={color} data-color={color} style={{ flexGrow: stats.curveColors[i][color] }} />)}
          </span>}</span>
          <small>{bucket}</small>
          {shares.length > 0 && <span className="deck-page-curve-tip"><b>{total}</b>{shares.map(({ color, name, share }) => <span key={color}><i data-color={color} />{name}<b>{share}</b></span>)}</span>}
        </div>;
      })}</div>
      {legend.length > 0 && <figcaption title="A card of several colors is shared equally between them.">{legend.map((color) => <span key={color}><i data-color={color} aria-hidden="true" />{curveColorName(color)}</span>)}</figcaption>}
    </figure>
    <dl>
      <div><dt>Lands</dt><dd>{stats.lands} <small>of {stats.cards}</small></dd></div>
      <div><dt>Avg. mana value</dt><dd>{stats.average === null ? '—' : stats.average.toFixed(2)}</dd></div>
      <div><dt>2–4 lands in 7</dt><dd>{percent(landOdds(stats.cards, stats.lands, draws, 2, 4))}</dd></div>
      <div><dt>0–1 land in 7</dt><dd>{percent(landOdds(stats.cards, stats.lands, draws, 0, 1))}</dd></div>
    </dl>
  </section>;
}

/** The deck's zones one after the other, grouped and sorted, as text rows or card images. */
export default function DeckCards({ cards, commander, disabled, onPreview, onQuantity, onSection, onRemove, tagField }: {
  cards: DeckWorkspaceCard[];
  /** A Commander deck also has a commander zone to move cards to. */
  commander: boolean;
  disabled: boolean;
  onPreview: (card: DeckWorkspaceCard) => void;
  onQuantity: (index: number, quantity: number) => void;
  onSection: (index: number, section: DeckSection) => void;
  onRemove: (index: number) => void;
  tagField: (card: DeckWorkspaceCard, index: number) => ReactNode;
}) {
  const [view, setView] = useState<'text' | 'grid'>('text');
  const [group, setGroup] = useState<DeckGroup>('type');
  const [sort, setSort] = useState<DeckSort>('name');
  const indexed = cards.map((card, index) => ({ card, index }));
  const played = cards.filter((card) => card.section !== 'considering' && !isGamePiece(card));
  return <section className="deck-page-cards feature-card" aria-labelledby="deck-page-cards-title">
    <header><h2 id="deck-page-cards-title">Deck</h2>
      <div className="deck-page-view" role="group" aria-label="Deck view">{(['text', 'grid'] as const).map((value) => <button type="button" key={value} aria-pressed={view === value} onClick={() => setView(value)}>{value === 'text' ? 'Text' : 'Images'}</button>)}</div>
      <label>Group<select value={group} onChange={(event) => setGroup(event.target.value as DeckGroup)}><option value="none">No groups</option><option value="type">Type</option><option value="mana">Mana value</option><option value="color">Color</option><option value="tag">Tag</option></select></label>
      <label>Sort<select value={sort} onChange={(event) => setSort(event.target.value as DeckSort)}><option value="name">Name</option><option value="mana">Mana value</option><option value="type">Type</option></select></label>
      <span>{copies(played)} cards</span></header>
    {DECK_SECTIONS.map(({ id, label }) => {
      const zone = indexed.filter(({ card }) => card.section === id);
      if (!zone.length) return null;
      const counted = zone.map(({ card }) => card).filter((card) => !isGamePiece(card));
      return <section className="deck-page-zone" aria-label={label} key={id}>
        <header><h3>{label}</h3>{id === 'considering' && <small>Not sent to games</small>}<span>{copies(counted)} cards</span></header>
        {counted.length < zone.length && <p>Tokens and markers stay available as game pieces. They do not count toward the deck or sideboard size.</p>}
        {organizeCards(zone, group, sort).map((part) => <section key={part.label}>
          {group !== 'none' && <h4>{part.label} <span>({part.total})</span></h4>}
          <div className={view === 'text' ? 'deck-page-rows' : 'deck-page-grid'}>{part.items.map(({ card, index }) => <article key={card.entryId ?? `${card.name}-${card.section}`} onMouseEnter={() => onPreview(card)} onFocus={() => onPreview(card)}>
            {view === 'grid' && (card.imageUri ? <img src={cachedScryfallImage(card.imageUri)} alt="" loading="lazy" /> : <span className="deck-page-preview-empty">{card.name}</span>)}
            <div className="deck-page-quantity"><button type="button" disabled={disabled} aria-label={`Remove one ${card.name}`} onClick={() => card.quantity === 1 ? onRemove(index) : onQuantity(index, card.quantity - 1)}>−</button><strong>{card.quantity}</strong><button type="button" disabled={disabled} aria-label={`Add one ${card.name}`} onClick={() => onQuantity(index, card.quantity + 1)}>+</button></div>
            <div className="deck-page-name"><strong title={card.name}>{card.name}</strong>{tagField(card, index)}</div>
            <span><ManaCost value={card.manaCost ?? ''} /></span>
            <select aria-label={`Zone for ${card.name}`} disabled={disabled} value={card.section} onChange={(event) => onSection(index, event.target.value as DeckSection)}>{DECK_SECTIONS.filter((item) => commander || item.id !== 'commander' || card.section === 'commander').map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</select>
            <button className="remove-card" type="button" disabled={disabled} onClick={() => onRemove(index)} aria-label={`Remove ${card.name}`}>×</button>
          </article>)}</div>
        </section>)}
      </section>;
    })}
  </section>;
}
