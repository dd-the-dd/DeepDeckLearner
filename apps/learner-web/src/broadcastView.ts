/** The spectator "View" (Pixi broadcast presets) chosen in the replay dock and the live viewer. */

export type BroadcastPreset = 'spectator' | 'broadcast' | 'short';
export type BroadcastView = { preset: BroadcastPreset; overrides: Record<string, boolean> };
/** What `PixiBroadcastStage` takes as `settings`: a preset name, or the preset with overrides. */
export type BroadcastSettingsInput = BroadcastPreset | ({ preset: BroadcastPreset } & Record<string, unknown>);

export const BROADCAST_PRESET_OPTIONS: ReadonlyArray<{ value: BroadcastPreset; label: string }> = [
  { value: 'spectator', label: 'Spectator' },
  { value: 'broadcast', label: 'Broadcast' },
  { value: 'short', label: 'Short' },
];

/** English names of Pixi's `BROADCAST_SETTING_KEYS`; an unknown key shows as itself. */
export const BROADCAST_SETTING_LABELS: Readonly<Record<string, string>> = {
  coldOpen: 'Cold open',
  intro: 'Introductions',
  topThree: 'Top three cards',
  decklists: 'Decklists',
  plan: 'Plan tracker',
  momentum: 'Momentum',
  coach: 'Coach captions',
  casters: 'Commentary captions',
  lowerThirds: 'Lower thirds',
  stingers: 'Stingers',
  timelapse: 'Time-lapse',
  outro: 'Outro',
  music: 'Music',
};

export const BROADCAST_VIEW_STORAGE_KEY = 'deepdeck.broadcastView';
export const DEFAULT_BROADCAST_VIEW: BroadcastView = { preset: 'spectator', overrides: {} };

const isPreset = (value: unknown): value is BroadcastPreset => value === 'spectator' || value === 'broadcast' || value === 'short';

export function loadBroadcastView(storage: Pick<Storage, 'getItem'> | null = globalThis.localStorage ?? null): BroadcastView {
  try {
    const raw = JSON.parse(storage?.getItem(BROADCAST_VIEW_STORAGE_KEY) ?? 'null') as Partial<BroadcastView> | null;
    if (!raw || !isPreset(raw.preset)) return DEFAULT_BROADCAST_VIEW;
    const overrides = Object.fromEntries(Object.entries(raw.overrides ?? {}).filter(([, value]) => typeof value === 'boolean'));
    return { preset: raw.preset, overrides };
  } catch {
    return DEFAULT_BROADCAST_VIEW;
  }
}

export function saveBroadcastView(view: BroadcastView, storage: Pick<Storage, 'setItem'> | null = globalThis.localStorage ?? null) {
  try { storage?.setItem(BROADCAST_VIEW_STORAGE_KEY, JSON.stringify(view)); } catch { /* private mode: the choice lasts the session */ }
}

/** The stage's `settings`: the bare preset name when nothing is overridden (the spectator default included). */
export function broadcastSettingsInput(view: BroadcastView): BroadcastSettingsInput {
  return Object.keys(view.overrides).length ? { preset: view.preset, ...view.overrides } : view.preset;
}

/** A setting toggled: an override only when it differs from the preset's own value. */
export function toggleBroadcastSetting(view: BroadcastView, key: string, checked: boolean, presetValue: boolean): BroadcastView {
  const overrides = { ...view.overrides };
  if (checked === presetValue) delete overrides[key];
  else overrides[key] = checked;
  return { ...view, overrides };
}
