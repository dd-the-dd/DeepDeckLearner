import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import MatchSoundControls, { tableSound } from './MatchSoundControls';
import SoundSettingsSection from './SoundSettingsSection';
import { DEFAULT_SOUND_SETTINGS, loadSoundSettings, SOUND_SETTINGS_KEY } from './sound-settings';

const stored = () => JSON.parse(window.localStorage.getItem(SOUND_SETTINGS_KEY) ?? '{}');
const running = { running: true, needsGesture: false, error: '', theme: 'sylvan' } as const;

beforeEach(() => window.localStorage.clear());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.localStorage.clear(); });

test('the quick controls mute, set the volumes and the theme, and share one preference with Settings', () => {
  render(<><SoundSettingsSection /><MatchSoundControls state={running} /></>);
  const toggle = screen.getByRole('button', { name: 'Sound on' });
  expect(toggle).toHaveAttribute('aria-pressed', 'true');
  fireEvent.change(screen.getByRole('slider', { name: 'Match music volume' }), { target: { value: 0 } });
  expect(stored().music).toBe(0);
  expect(screen.getByRole('slider', { name: 'Music volume' })).toHaveValue('0');
  fireEvent.change(screen.getByRole('combobox', { name: 'Match music theme' }), { target: { value: 'goblin' } });
  expect(stored().theme).toBe('goblin');
  expect(screen.getByRole('combobox', { name: 'Music theme' })).toHaveValue('goblin');
  fireEvent.click(toggle);
  expect(screen.getByRole('button', { name: 'Sound off' })).toHaveAttribute('aria-pressed', 'false');
  expect(screen.getByRole('checkbox', { name: 'Play match sounds' })).not.toBeChecked();
  expect(screen.getByRole('combobox', { name: 'Match music theme' })).toBeDisabled();
});

test('Auto and Shuffle name the theme the table plays', () => {
  const { rerender } = render(<MatchSoundControls state={running} />);
  const picker = screen.getByRole('combobox', { name: 'Match music theme' });
  expect(picker).toHaveValue('auto');
  expect(screen.getByRole('option', { name: 'Auto, from the decks · Sylvan Grove' })).toBeInTheDocument();
  expect(picker).toHaveAttribute('title', expect.stringContaining('Elves and forests'));
  fireEvent.change(picker, { target: { value: 'shuffle' } });
  rerender(<MatchSoundControls state={{ ...running, theme: 'crypt' }} />);
  expect(screen.getByRole('option', { name: 'Shuffle each game · Crypt & Bog' })).toBeInTheDocument();
  expect(screen.getAllByRole('option')).toHaveLength(11);
});

test('the table\'s audio state: a needed click, or no audio at all', () => {
  const { rerender } = render(<MatchSoundControls state={{ ...running, running: false, needsGesture: true }} />);
  expect(screen.getByRole('status')).toHaveTextContent('Click the table to enable browser audio.');
  rerender(<MatchSoundControls state={{ ...running, running: false, error: 'Audio is unavailable in this browser.' }} />);
  expect(screen.getByRole('status')).toHaveTextContent('Audio is unavailable');
  rerender(<MatchSoundControls state={running} />);
  expect(screen.queryByRole('status')).toBeNull();
});

test('the table\'s sound prop carries the settings, the settled cue and layer, the decklists and the game keys', () => {
  const settings = loadSoundSettings();
  const decks = [[{ typeLine: 'Creature — Elf', manaCost: '{G}', quantity: 4 }]];
  expect(tableSound({ settings, signal: { id: 3, cue: 'damage', amount: 2 }, layer: 'tension', decks, gameKey: 'g', resetKey: 'g:1' }))
    .toEqual({ settings, signal: { id: 3, cue: 'damage', amount: 2 }, layer: 'tension', decks, gameKey: 'g', resetKey: 'g:1' });
  expect(tableSound({ settings, signal: null, layer: 'calm', decks: [], gameKey: 'g', resetKey: 'g:0' }).decks).toBeNull();
});

test('volumes persist, old settings migrate, and less motion means no music by default', () => {
  window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({ enabled: true, volume: 40, chimes: false }));
  expect(loadSoundSettings()).toEqual({ enabled: true, volume: 40, chimes: false, music: DEFAULT_SOUND_SETTINGS.music, effects: 100, voice: 100, theme: 'auto' });
  render(<SoundSettingsSection />);
  fireEvent.change(screen.getByRole('slider', { name: 'Music volume' }), { target: { value: 55 } });
  fireEvent.change(screen.getByRole('slider', { name: 'Effects volume' }), { target: { value: 70 } });
  fireEvent.click(screen.getByRole('checkbox', { name: 'Phase and turn chimes' }));
  expect(stored()).toEqual({ enabled: true, volume: 40, chimes: true, music: 55, effects: 70, voice: 100, theme: 'auto' });
  window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({ theme: 'not-a-theme' }));
  expect(loadSoundSettings().theme).toBe('auto');
  window.localStorage.clear();
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: query.includes('reduce'), media: query }));
  expect(loadSoundSettings().music).toBe(0);
  window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({ music: 35 }));
  expect(loadSoundSettings().music).toBe(35);
});
