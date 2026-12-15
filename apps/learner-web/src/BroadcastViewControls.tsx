import { useId, useState } from 'react';
import {
  BROADCAST_PRESET_OPTIONS,
  BROADCAST_SETTING_LABELS,
  toggleBroadcastSetting,
  type BroadcastPreset,
  type BroadcastView,
} from './broadcastView';

/** "View" select (Spectator / Broadcast / Short) and its settings popover, for the spectator docks. */
export default function BroadcastViewControls({ value, onChange, presets, settingKeys }: {
  value: BroadcastView;
  onChange: (value: BroadcastView) => void;
  /** Pixi's `BROADCAST_PRESETS`: each setting's default for the chosen preset. */
  presets: Readonly<Record<string, Readonly<Record<string, unknown>>>>;
  /** Pixi's `BROADCAST_SETTING_KEYS`. */
  settingKeys: readonly string[];
}) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const defaults = presets[value.preset] ?? {};
  const checked = (key: string) => value.overrides[key] ?? Boolean(defaults[key]);
  return <div className="broadcast-view-controls">
    <label>View <select aria-label="View" value={value.preset} onChange={event => onChange({ preset: event.target.value as BroadcastPreset, overrides: {} })}>
      {BROADCAST_PRESET_OPTIONS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
    </select></label>
    <button type="button" className="broadcast-view-settings-toggle" aria-expanded={open} aria-controls={panelId} title="View settings" onClick={() => setOpen(current => !current)}>Settings</button>
    {open && <fieldset id={panelId} className="broadcast-view-settings" aria-label="View settings">
      {settingKeys.map(key => <label key={key}>
        <input type="checkbox" checked={checked(key)} onChange={event => onChange(toggleBroadcastSetting(value, key, event.target.checked, Boolean(defaults[key])))} />
        <span>{BROADCAST_SETTING_LABELS[key] ?? key}</span>
      </label>)}
      {Object.keys(value.overrides).length > 0 && <button type="button" onClick={() => onChange({ ...value, overrides: {} })}>Reset to preset</button>}
    </fieldset>}
  </div>;
}
