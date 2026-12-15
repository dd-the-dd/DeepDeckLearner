import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';

import BroadcastViewControls from './BroadcastViewControls';
import {
  BROADCAST_VIEW_STORAGE_KEY,
  DEFAULT_BROADCAST_VIEW,
  broadcastSettingsInput,
  loadBroadcastView,
  saveBroadcastView,
  type BroadcastView,
} from './broadcastView';

afterEach(() => { cleanup(); localStorage.clear(); });

const presets = {
  spectator: { coach: true, casters: false, intro: false },
  broadcast: { coach: true, casters: true, intro: true },
  short: { coach: false, casters: true, intro: false },
};
const keys = ['coach', 'casters', 'intro'];

function Harness({ onView }: { onView: (view: BroadcastView) => void }) {
  const [view, setView] = useState(DEFAULT_BROADCAST_VIEW);
  return <BroadcastViewControls value={view} presets={presets} settingKeys={keys} onChange={next => { setView(next); onView(next); }} />;
}

test('the spectator view is the default and passes the bare preset, exactly as before', () => {
  expect(loadBroadcastView()).toEqual({ preset: 'spectator', overrides: {} });
  expect(broadcastSettingsInput(DEFAULT_BROADCAST_VIEW)).toBe('spectator');
  localStorage.setItem(BROADCAST_VIEW_STORAGE_KEY, '{"preset":"nonsense"}');
  expect(loadBroadcastView().preset).toBe('spectator');
  localStorage.setItem(BROADCAST_VIEW_STORAGE_KEY, 'not json');
  expect(loadBroadcastView().preset).toBe('spectator');
});

test('the choice and its overrides persist in localStorage', () => {
  saveBroadcastView({ preset: 'broadcast', overrides: { casters: false } });
  expect(loadBroadcastView()).toEqual({ preset: 'broadcast', overrides: { casters: false } });
  expect(broadcastSettingsInput(loadBroadcastView())).toEqual({ preset: 'broadcast', casters: false });
});

test('the View select picks a preset and the popover toggles settings from its defaults', () => {
  const views: BroadcastView[] = [];
  render(<Harness onView={view => views.push(view)} />);
  expect(screen.getByRole('combobox', { name: 'View' })).toHaveValue('spectator');
  expect(screen.getAllByRole('option').map(option => option.textContent)).toEqual(['Spectator', 'Broadcast', 'Short']);
  fireEvent.change(screen.getByRole('combobox', { name: 'View' }), { target: { value: 'broadcast' } });
  expect(views.at(-1)).toEqual({ preset: 'broadcast', overrides: {} });
  fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
  const casters = screen.getByRole('checkbox', { name: 'Commentary captions' });
  expect(casters).toBeChecked();
  expect(screen.getByRole('checkbox', { name: 'Introductions' })).toBeChecked();
  fireEvent.click(casters);
  expect(views.at(-1)).toEqual({ preset: 'broadcast', overrides: { casters: false } });
  fireEvent.click(screen.getByRole('checkbox', { name: 'Commentary captions' }));
  expect(views.at(-1)).toEqual({ preset: 'broadcast', overrides: {} });
  // A new preset starts from its own defaults.
  fireEvent.click(screen.getByRole('checkbox', { name: 'Coach captions' }));
  fireEvent.change(screen.getByRole('combobox', { name: 'View' }), { target: { value: 'short' } });
  expect(views.at(-1)).toEqual({ preset: 'short', overrides: {} });
  expect(screen.getByRole('checkbox', { name: 'Coach captions' })).not.toBeChecked();
});
