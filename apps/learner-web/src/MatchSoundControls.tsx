// The table's quick sound controls. The sound itself (original procedural
// music and effects) belongs to the Pixi table: LocalPixiRenderer passes it
// the `sound` prop (see tableSound) and shows its state here.
import type { MatchCue, MusicThemeId, PixiSoundState, PixiTableSound } from '@deepdeck/pixi';
import MusicThemePicker from './MusicThemePicker';
import { useSoundSettings, type SoundSettings } from './sound-settings';

export type { MatchCue } from '@deepdeck/pixi';
/** One cue to play now; `amount` sizes it: life lost (damage), life gained (lifeGain) or mana value (cast). */
export type SoundSignal = { id: number; cue: MatchCue; amount?: number };

/** A card of a deck presentation, as the table's automatic theme reads it. */
type DeckCards = Array<Record<string, unknown>>;

/**
 * The table's `sound` prop: the Learner's settings, the cue of the settled
 * frame, the music layer it shows, the decklists for the automatic theme,
 * and keys naming the game and the playback epoch. The broadcast stage adds
 * its director's tension and stingers.
 */
export function tableSound({ settings, signal, layer, decks, gameKey, resetKey }: {
  settings: SoundSettings;
  signal: SoundSignal | null;
  layer: PixiTableSound['layer'];
  decks: DeckCards[];
  gameKey: string;
  resetKey: string;
}): PixiTableSound {
  return { settings, signal, layer, decks: decks.length ? decks : null, gameKey, resetKey };
}

/**
 * Sound on/off, volume, music volume and the music theme, kept in this
 * browser and shared with Settings › Sound. `state` is what the table's
 * audio reports (`sound-state`): the theme playing, and whether the browser
 * waits for a click or has no audio.
 */
export default function MatchSoundControls({ state }: { state: PixiSoundState | null }) {
  const [sound, setSound] = useSoundSettings();
  const { enabled, volume, music } = sound;
  const playing: MusicThemeId | undefined = state?.theme;
  return <div className="match-sound-controls" title="Original synthesized music and effects · more sound options in Settings">
    <button type="button" className="match-sound-toggle" aria-pressed={enabled} aria-label={enabled ? 'Sound on' : 'Sound off'} title={enabled ? 'Sound on · click to mute' : 'Sound off · click to unmute'} onClick={() => setSound({ enabled: !enabled })}><span aria-hidden="true">{enabled ? '🔊' : '🔇'}</span><span className="match-sound-text">{enabled ? 'Sound on' : 'Sound off'}</span></button>
    <label className="match-volume" title={`Volume ${volume}%`}><span className="match-volume-text">Volume</span><input aria-label="Match sound volume" type="range" min={0} max={100} value={volume} onChange={e => setSound({ volume: Number(e.target.value) })} /></label>
    <label className="match-volume match-music" title={`Music ${music}%`}><span className="match-music-glyph" aria-hidden="true">♪</span><span className="match-volume-text">Music</span><input aria-label="Match music volume" type="range" min={0} max={100} value={music} disabled={!enabled} onChange={e => setSound({ music: Number(e.target.value) })} /></label>
    <MusicThemePicker className="match-music-theme" label="Match music theme" value={sound.theme} playing={playing} disabled={!enabled} onChange={(theme) => setSound({ theme })} />
    {enabled && state?.error && <small role="status">{state.error}</small>}
    {enabled && !state?.error && state?.needsGesture && <small role="status">Click the table to enable browser audio.</small>}
  </div>;
}
