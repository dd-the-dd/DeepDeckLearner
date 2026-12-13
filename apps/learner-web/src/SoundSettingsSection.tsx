import { useSoundSettings } from './sound-settings';

/** Settings › Sound: the same preferences the table's quick controls change. */
export default function SoundSettingsSection() {
  const [sound, setSound] = useSoundSettings();
  return <section className="sound-settings" aria-label="Sound">
    <div className="settings-title"><div><strong>Sound</strong><small>Short synthesized effects during games and replays</small></div></div>
    <label className="sound-setting-row"><input type="checkbox" checked={sound.enabled} onChange={(event) => setSound({ enabled: event.target.checked })} />Play match sounds</label>
    <label className="sound-setting-row">Volume<input aria-label="Sound volume" type="range" min={0} max={100} value={sound.volume} disabled={!sound.enabled} onChange={(event) => setSound({ volume: Number(event.target.value) })} /><span>{sound.volume}%</span></label>
    <label className="sound-setting-row"><input type="checkbox" checked={sound.chimes} disabled={!sound.enabled} onChange={(event) => setSound({ chimes: event.target.checked })} />Phase and turn chimes</label>
    <small className="muted">Kept in this browser. The table keeps a quick Sound on/off button.</small>
  </section>;
}
