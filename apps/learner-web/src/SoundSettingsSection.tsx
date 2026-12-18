import MusicThemePicker from './MusicThemePicker';
import { useSoundSettings } from './sound-settings';

/** Settings › Sound: the same preferences the table's quick controls change. */
export default function SoundSettingsSection() {
  const [sound, setSound] = useSoundSettings();
  return <section className="sound-settings" aria-label="Sound">
    <div className="settings-title"><div><strong>Sound</strong><small>Adaptive synthesized music, effects and broadcast stingers during games and replays</small></div></div>
    <label className="sound-setting-row"><input type="checkbox" checked={sound.enabled} onChange={(event) => setSound({ enabled: event.target.checked })} />Play match sounds</label>
    <label className="sound-setting-row">Master<input aria-label="Sound volume" type="range" min={0} max={100} value={sound.volume} disabled={!sound.enabled} onChange={(event) => setSound({ volume: Number(event.target.value) })} /><span>{sound.volume}%</span></label>
    <label className="sound-setting-row">Music<input aria-label="Music volume" type="range" min={0} max={100} value={sound.music} disabled={!sound.enabled} onChange={(event) => setSound({ music: Number(event.target.value) })} /><span>{sound.music}%</span></label>
    <label className="sound-setting-row">Theme<MusicThemePicker value={sound.theme} disabled={!sound.enabled} onChange={(theme) => setSound({ theme })} /></label>
    <label className="sound-setting-row">Effects<input aria-label="Effects volume" type="range" min={0} max={100} value={sound.effects} disabled={!sound.enabled} onChange={(event) => setSound({ effects: Number(event.target.value) })} /><span>{sound.effects}%</span></label>
    <label className="sound-setting-row"><input type="checkbox" checked={sound.chimes} disabled={!sound.enabled} onChange={(event) => setSound({ chimes: event.target.checked })} />Phase and turn chimes</label>
    <small className="muted">Kept in this browser. The table keeps a quick Sound on/off button.</small>
  </section>;
}
