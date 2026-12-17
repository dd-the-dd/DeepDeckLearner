import { DECK_FORMATS, formatLabel, type DeckFormat } from './deck-search';
import Segmented from './Segmented';

/**
 * The one way to choose a game format.
 *
 * `select` is a drop-down for forms; `segmented` is a radio group (see
 * Segmented) for filters. `allLabel` adds a first "any format" choice whose value is `''`.
 * `describe` adds a short note after a format's name ("Legacy · 1 vs 1").
 */
export default function FormatPicker<V extends DeckFormat | ''>({
  value,
  onChange,
  variant = 'select',
  ariaLabel,
  formats = DECK_FORMATS,
  allLabel,
  describe,
  disabled = false,
}: {
  value: V;
  onChange: (format: V) => void;
  variant?: 'select' | 'segmented';
  ariaLabel?: string;
  formats?: readonly DeckFormat[];
  allLabel?: string;
  describe?: (format: DeckFormat) => string;
  disabled?: boolean;
}) {
  const choices = [...(allLabel ? [''] : []), ...formats] as V[];
  const name = (item: V) => item ? `${formatLabel(item)}${describe ? ` · ${describe(item as DeckFormat)}` : ''}` : allLabel ?? '';
  if (variant === 'segmented') {
    return <Segmented ariaLabel={ariaLabel ?? 'Format'} value={value} onChange={onChange} disabled={disabled} options={choices.map(item => ({ value: item, label: name(item) }))} />;
  }
  return <select aria-label={ariaLabel} value={value} disabled={disabled} onChange={event => onChange(event.target.value as V)}>
    {choices.map(item => <option key={item || 'all'} value={item}>{name(item)}</option>)}
  </select>;
}
