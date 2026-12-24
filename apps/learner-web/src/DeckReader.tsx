import { useEffect, useState } from 'react';
import AsyncActionButton from './AsyncActionButton';
import { loadDeckContents, type DeckContentsCard, type DeckSummary } from './api';
import { formatLabel } from './deck-search';
import Notice from './Notice';

const ZONES = [['commander', 'Commander'], ['companion', 'Companion'], ['main', 'Main deck'], ['sideboard', 'Sideboard'], ['considering', 'Considering']] as const;

/** Another player's deck, to read. Changing it takes a copy of your own. */
export default function DeckReader({ deck, copying, error, onCopy, onBack }: { deck: DeckSummary; copying: boolean; error?: string; onCopy: () => void; onBack: () => void }) {
  const [cards, setCards] = useState<DeckContentsCard[] | null>(null);
  const [failure, setFailure] = useState('');
  useEffect(() => {
    let active = true;
    loadDeckContents(deck.id).then((loaded) => { if (active) setCards(loaded); })
      .catch((reason: unknown) => { if (active) setFailure(reason instanceof Error ? reason.message : 'The deck could not be read.'); });
    return () => { active = false; };
  }, [deck.id]);
  return <section className="feature-card deck-reader" aria-labelledby="deck-reader-title">
    <header className="feature-heading">
      <div><span className="section-kicker">{formatLabel(deck.format ?? '')} · version {deck.version}</span><h2 id="deck-reader-title">{deck.name}</h2><p>By {deck.creator || 'a League player'}. This deck is not yours: make a copy to change it.</p></div>
      <div className="deck-reader-actions"><button type="button" onClick={onBack}>← Decks</button><AsyncActionButton className="primary-action" loading={copying} loadingLabel="Copying…" onClick={onCopy}>Make my own copy</AsyncActionButton></div>
    </header>
    {(failure || error) && <Notice tone="error">{failure || error}</Notice>}
    {!cards && !failure && <p role="status">Loading the deck…</p>}
    {cards && <div className="deck-reader-zones">{ZONES.map(([zone, label]) => {
      const inZone = cards.filter((card) => card.section === zone);
      if (!inZone.length) return null;
      return <section key={zone} aria-label={label}><h3>{label} <small>{inZone.reduce((sum, card) => sum + card.quantity, 0)}</small></h3>
        <ul>{inZone.map((card, index) => <li key={`${card.name}-${index}`}><strong>{card.quantity}</strong><span>{card.name}</span></li>)}</ul></section>;
    })}</div>}
  </section>;
}
