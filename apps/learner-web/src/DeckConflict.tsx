import { useEffect, useMemo, useState } from 'react';
import { loadDeckSiteCopy, type DeckSiteCopy, type DeckWorkspace } from './api';
import { cardDifferences, combineCopies, DECK_SECTIONS } from './deck-page';
import { formatLabel } from './deck-search';

/** Both copies of a deck changed: shows what differs and lets the player keep one copy, or
 * choose line by line. Nothing is written here. */
export default function DeckConflict({ deck, reason, busy, onUseSite, onUseLocal, onCombine, onCancel }: {
  deck: DeckWorkspace;
  reason: string;
  busy: boolean;
  onUseSite: () => void;
  onUseLocal: () => void;
  onCombine: (changes: Partial<DeckSiteCopy>) => void;
  onCancel: () => void;
}) {
  const [site, setSite] = useState<DeckSiteCopy | null>(null);
  const [failed, setFailed] = useState('');
  const [fromSite, setFromSite] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => {
    let active = true;
    setSite(null); setFailed(''); setFromSite(new Set());
    void loadDeckSiteCopy(deck.id).then((copy) => { if (active) setSite(copy); })
      .catch((error) => { if (active) setFailed(error instanceof Error ? error.message : 'The site copy could not be read.'); });
    return () => { active = false; };
  }, [deck.id, deck.version]);
  const rows = useMemo(() => {
    if (!site) return [];
    const zone = (id: string) => DECK_SECTIONS.find((item) => item.id === id)?.label ?? id;
    const text = (key: string, label: string, local: string, remote: string) => local === remote ? [] : [{ key, label, zone: '', local: local || 'Empty', site: remote || 'Empty' }];
    return [
      ...text('name', 'Deck name', deck.name, site.name),
      ...text('format', 'Format', formatLabel(deck.format), formatLabel(site.format)),
      ...text('description', 'Game plan', deck.description, site.description),
      ...cardDifferences(deck.cards, site.cards).map((row) => ({ key: row.key, label: row.name, zone: zone(row.section), local: row.local ? `${row.local}×` : 'Not in the deck', site: row.site ? `${row.site}×` : 'Not in the deck' })),
    ];
  }, [deck, site]);
  const pick = (key: string, useSite: boolean) => setFromSite((current) => { const next = new Set(current); if (useSite) next.add(key); else next.delete(key); return next; });
  return <section className="sync-conflict deck-conflict" role="alert">
    <strong>Choose which version to keep</strong>
    <p>{reason} A backup is kept before replacing either draft.</p>
    {!site && !failed && <p role="status">Comparing both copies…</p>}
    {failed && <p>The two copies could not be compared: {failed}</p>}
    {site && !rows.length && <p>The name, game plan and card counts are the same. Notes, card tags, key cards or card art differ.</p>}
    {rows.length > 0 && <>
      <table><thead><tr><th>Difference</th><th>This computer</th><th>Site</th></tr></thead>
        <tbody>{rows.map((row) => <tr key={row.key}>
          <th scope="row">{row.label}{row.zone && <small>{row.zone}</small>}</th>
          {([['local', row.local, 'this computer'], ['site', row.site, 'the site']] as const).map(([side, value, where]) => <td key={side}><label>
            <input type="radio" name={`conflict-${row.key}`} disabled={busy} aria-label={`${row.label}${row.zone && ` (${row.zone})`}: keep ${where}, ${value}`} checked={fromSite.has(row.key) === (side === 'site')} onChange={() => pick(row.key, side === 'site')} /><span>{value}</span>
          </label></td>)}
        </tr>)}</tbody></table>
      <p>Combining keeps your choices above; notes, card tags, key cards and art stay as on this computer.</p>
    </>}
    <div>
      {site && rows.length > 0 && <button type="button" className="primary-action" disabled={busy || !fromSite.size || fromSite.size === rows.length} onClick={() => onCombine(combineCopies(deck, site, fromSite))}>Combine my choices</button>}
      <button type="button" disabled={busy} onClick={onUseSite}>Use site version</button>
      <button type="button" disabled={busy} onClick={onUseLocal}>Use this local version</button>
      <button type="button" onClick={onCancel}>Cancel</button>
    </div>
  </section>;
}
