import type { MusicThemeChoice, MusicThemeId } from '@deepdeck/pixi';
// The themes alone, not the whole table: Settings loads this picker before any table.
import { MUSIC_THEME_IDS, MUSIC_THEMES } from '../../../external/deepdeck-pixi/src/helpers/audio/musicThemes.mjs';

/**
 * The music theme drop-down, in Settings and on the table: follow the decks
 * (Auto), a new theme each game (Shuffle), or one theme. `playing` names the
 * theme the current game resolved to, shown next to Auto and Shuffle.
 */
export default function MusicThemePicker({ value, onChange, playing, disabled = false, label = 'Music theme', className }: {
  value: MusicThemeChoice;
  onChange: (value: MusicThemeChoice) => void;
  playing?: MusicThemeId;
  disabled?: boolean;
  label?: string;
  className?: string;
}) {
  const now = playing ? ` · ${MUSIC_THEMES[playing].name}` : '';
  const title = playing ? `Playing ${MUSIC_THEMES[playing].name}: ${MUSIC_THEMES[playing].evokes}` : 'Original synthesized music themes';
  return <select className={className} aria-label={label} title={title} value={value} disabled={disabled} onChange={event => onChange(event.target.value as MusicThemeChoice)}>
    <option value="auto">{`Auto, from the decks${value === 'auto' ? now : ''}`}</option>
    <option value="shuffle">{`Shuffle each game${value === 'shuffle' ? now : ''}`}</option>
    {(MUSIC_THEME_IDS as MusicThemeId[]).map(id => <option key={id} value={id} title={MUSIC_THEMES[id].evokes}>{MUSIC_THEMES[id].name}</option>)}
  </select>;
}
