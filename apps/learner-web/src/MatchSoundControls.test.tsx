import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import MatchSoundControls, { matchCue } from './MatchSoundControls';
import type { EngineView } from './LocalPixiTable';
import SoundSettingsSection from './SoundSettingsSection';
import { DEFAULT_SOUND_SETTINGS, loadSoundSettings, SOUND_SETTINGS_KEY } from './sound-settings';
import { DUCK_LEVEL, STINGER_SECONDS } from './audio-engine';
import { startedSources, stubAudioContext, type FakeAudio, type FakeParam } from './fake-audio-context';

const frame = (revision: number, extra: Partial<EngineView> = {}): EngineView => ({sessionId:'game:1', revision, state:{turnNumber:1, players:[{id:'a',life:20}]}, ...extra});
// Earlier tests exercise turn and phase cues: they turn the chimes on, and the music off so only cues sound.
beforeEach(() => window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({enabled:true, volume:25, chimes:true, music:0})));
const stops = (audio: FakeAudio) => audio.nodes.reduce((total, node) => total + ((node.stop as {mock?: {calls: unknown[]}} | undefined)?.mock?.calls.length ?? 0), 0);
afterEach(() => {cleanup(); vi.unstubAllGlobals(); window.localStorage.clear();});

test('sound follows forward playback only, without inventing initial or repeated actions', () => {
  expect(matchCue(null, frame(1))).toBeNull();
  expect(matchCue(frame(2), frame(1))).toBeNull();
  expect(matchCue(frame(1), frame(1))).toBeNull();
  expect(matchCue(frame(1), frame(2,{sessionId:'different'}))).toBeNull();
  expect(matchCue(frame(1), frame(2,{state:{turnNumber:2}}))).toBe('turn');
  expect(matchCue(frame(1), frame(2,{state:{players:[{id:'a',life:17}]}}))).toBe('damage');
  expect(matchCue(frame(1), frame(2,{state:{outcome:{winner:'a'}}}))).toBe('finish');
  for (const [kind,cue] of [['castSpell','cast'],['playLand','land'],['declareAttackers','attack'],['activateAbility','ability']] as const) {
    expect(matchCue(frame(1), {...frame(2),selectedAction:{kind}} as EngineView)).toBe(cue);
  }
});

test('audio is enabled by default, respects mute, and releases its context', async () => {
  const made = stubAudioContext();
  const {rerender,unmount} = render(<MatchSoundControls view={frame(1)} />);
  await waitFor(() => expect(screen.getByRole('button',{name:'Sound on'})).toHaveAttribute('aria-pressed','true'));
  expect(made).toHaveLength(1);
  expect(startedSources(made[0])).toHaveLength(0);
  rerender(<MatchSoundControls view={frame(2,{state:{turnNumber:2}})} />);
  expect(startedSources(made[0])).toHaveLength(2);
  fireEvent.click(screen.getByRole('button',{name:'Sound on'}));
  rerender(<MatchSoundControls view={frame(4,{state:{turnNumber:4}})} />);
  expect(startedSources(made[0])).toHaveLength(2);
  unmount();
  expect(made[0].close).toHaveBeenCalledOnce();
});

test('an unsupported audio device does not prevent viewing', async () => {
  vi.stubGlobal('AudioContext',undefined);
  render(<MatchSoundControls view={frame(1)} />);
  expect(await screen.findByRole('status')).toHaveTextContent('Audio is unavailable');
});

test('phase cues follow real phase boundaries, not priority or individual beginning/combat steps', () => {
  const step = (revision: number, name: string) => frame(revision,{state:{turnNumber:1,step:name}});
  expect(matchCue(step(1,'upkeep'),step(2,'draw'))).toBeNull();
  expect(matchCue(step(2,'draw'),step(3,'precombatMain'))).toBe('phase');
  expect(matchCue(step(3,'precombatMain'),step(4,'beginningOfCombat'))).toBe('phase');
  expect(matchCue(step(4,'beginningOfCombat'),step(5,'declareAttackers'))).toBeNull();
  expect(matchCue(step(5,'declareAttackers'),step(6,'declareBlockers'))).toBeNull();
  expect(matchCue(step(6,'combatDamage'),step(7,'postcombatMain'))).toBe('phase');
  expect(matchCue(step(7,'endStep'),step(8,'cleanup'))).toBeNull();
  expect(matchCue(step(1,'unknown'),step(2,'draw'))).toBeNull();
});

test('public event cues are deduplicated and important effects win simultaneous bursts', () => {
  const previous = frame(1,{state:{events:[{sequence:1,kind:'cardDrawn'}]}});
  expect(matchCue(previous,frame(2,{state:{events:[{sequence:1,kind:'cardDrawn'}]}}))).toBeNull();
  for (const [kind,cue] of [['cardDrawn','draw'],['cardMilled','mill'],['triggeredAbilityPutOnStack','trigger'],['permanentDestroyed','removal'],['permanentExiled','removal'],['lifeGained','lifeGain'],['permanentDied','death'],['spellCountered','counter'],['blockerDeclared','block'],['zoneShuffled','shuffle'],['cardMovedToBattlefield','arrival']] as const) {
    expect(matchCue(previous,frame(2,{state:{events:[{sequence:2,kind}]}}))).toBe(cue);
  }
  expect(matchCue(previous,frame(2,{state:{events:[{sequence:2,kind:'cardDrawn'},{sequence:3,kind:'spellCountered'}]}}))).toBe('counter');
  expect(matchCue(previous,{...frame(2,{state:{events:[{sequence:1,kind:'cardDrawn'}]}}),selectedAction:{kind:'castSpell'}} as EngineView)).toBeNull();
  // Life going up without an event still sounds like life gain; going down is damage first.
  expect(matchCue(frame(1),frame(2,{state:{turnNumber:1, players:[{id:'a',life:23}]}}))).toBe('lifeGain');
});

test('synchronized audio waits for visual completion and never plays stale muted cues', async () => {
  const made = stubAudioContext();
  const {rerender} = render(<MatchSoundControls view={frame(1)} synchronized />);
  await waitFor(() => expect(screen.getByRole('button',{name:'Sound on'})).toHaveAttribute('aria-pressed','true'));
  const audio = made[0];
  rerender(<MatchSoundControls view={frame(2,{state:{turnNumber:2}})} synchronized />);
  expect(startedSources(audio)).toHaveLength(0);
  rerender(<MatchSoundControls view={frame(2)} synchronized signal={{id:1,cue:'phase'}} />);
  expect(startedSources(audio)).toHaveLength(1);
  rerender(<MatchSoundControls view={frame(2)} synchronized signal={{id:1,cue:'phase'}} />);
  expect(startedSources(audio)).toHaveLength(1);
  rerender(<MatchSoundControls view={frame(3)} synchronized signal={{id:2,cue:'damage',amount:3}} />);
  expect(startedSources(audio)).toHaveLength(3); // The impact: a falling tone and a noise burst.
  expect(stops(audio)).toBe(4); // Three scheduled stops, plus cancellation of the phase voice.
  fireEvent.change(screen.getByRole('slider',{name:'Match sound volume'}),{target:{value:0}});
  expect(stops(audio)).toBe(6);
  rerender(<MatchSoundControls view={frame(4)} synchronized signal={{id:3,cue:'finish'}} />);
  fireEvent.change(screen.getByRole('slider',{name:'Match sound volume'}),{target:{value:50}});
  expect(startedSources(audio)).toHaveLength(3);
});

test('blocked autoplay is explained and a gesture resumes sound without replaying past cues', async () => {
  const made = stubAudioContext({state:'suspended'});
  render(<MatchSoundControls view={frame(1)} />);
  expect(await screen.findByRole('status')).toHaveTextContent('Click the table');
  const audio = made[0];
  audio.resume.mockImplementation(async () => {audio.state='running';});
  fireEvent.pointerDown(document.body);
  await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
  expect(screen.getByRole('button',{name:'Sound on'})).toHaveAttribute('aria-pressed','true');
});

test('phase and turn chimes are off by default, and Settings and the table share one preference', async () => {
  window.localStorage.clear();
  const made = stubAudioContext();
  const started = () => startedSources(made[0]).length;
  const {rerender} = render(<><SoundSettingsSection /><MatchSoundControls view={frame(1)} synchronized /></>);
  await waitFor(() => expect(screen.getByRole('button',{name:'Sound on'})).toHaveAttribute('aria-pressed','true'));
  rerender(<><SoundSettingsSection /><MatchSoundControls view={frame(2)} synchronized signal={{id:1,cue:'phase'}} /></>);
  expect(started()).toBe(0);
  fireEvent.click(screen.getByRole('checkbox',{name:'Phase and turn chimes'}));
  rerender(<><SoundSettingsSection /><MatchSoundControls view={frame(3)} synchronized signal={{id:2,cue:'phase'}} /></>);
  expect(started()).toBe(1);
  rerender(<><SoundSettingsSection /><MatchSoundControls view={frame(4)} synchronized signal={{id:3,cue:'damage'}} /></>);
  expect(started()).toBe(3);
  fireEvent.click(screen.getByRole('checkbox',{name:'Play match sounds'}));
  expect(screen.getByRole('button',{name:'Sound off'})).toHaveAttribute('aria-pressed','false');
  expect(JSON.parse(window.localStorage.getItem(SOUND_SETTINGS_KEY) ?? '{}')).toEqual({enabled:false, volume:25, chimes:true, music:20, effects:100, voice:100, theme:'auto'});
});

const gainParams = (audio: FakeAudio) => audio.nodes.filter(node => node.kind === 'gain').map(node => node.gain as FakeParam);

test('music plays the ambient layer the table shows, and stops with music or sound off', async () => {
  window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({enabled:true, volume:25, chimes:false, music:30}));
  const made = stubAudioContext();
  const {rerender} = render(<MatchSoundControls view={frame(1)} synchronized ambient="silent" />);
  await waitFor(() => expect(screen.getByRole('button',{name:'Sound on'})).toHaveAttribute('aria-pressed','true'));
  const audio = made[0];
  expect(startedSources(audio)).toHaveLength(0);
  rerender(<MatchSoundControls view={frame(2)} synchronized ambient="tension" />);
  const layer = startedSources(audio);
  expect(layer.length).toBeGreaterThan(2);
  fireEvent.change(screen.getByRole('slider',{name:'Match music volume'}),{target:{value:0}});
  expect(layer.every(node => node.stopped)).toBe(true);
  expect(JSON.parse(window.localStorage.getItem(SOUND_SETTINGS_KEY) ?? '{}').music).toBe(0);
  fireEvent.change(screen.getByRole('slider',{name:'Match music volume'}),{target:{value:30}});
  expect(startedSources(audio).length).toBeGreaterThan(layer.length);
  fireEvent.click(screen.getByRole('button',{name:'Sound on'}));
  expect(startedSources(audio).every(node => node.stopped)).toBe(true);
});

test('an unsynchronized table picks the layer from its own view, and stingers duck it', async () => {
  window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({enabled:true, volume:25, chimes:false, music:30}));
  const made = stubAudioContext();
  const {rerender} = render(<MatchSoundControls view={frame(1)} />);
  await waitFor(() => expect(startedSources(made[0]).length).toBeGreaterThan(0));
  const ducked = () => gainParams(made[0]).some(param => param.calls.some(([method, value]) => method === 'setTargetAtTime' && value === DUCK_LEVEL));
  expect(ducked()).toBe(false);
  rerender(<MatchSoundControls view={frame(2,{state:{turnNumber:1, players:[{id:'a',life:16}]}})} />);
  expect(ducked()).toBe(true);
});

test('music and effects volumes persist, old settings migrate, and less motion means no music by default', () => {
  window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({enabled:true, volume:40, chimes:false}));
  expect(loadSoundSettings()).toEqual({enabled:true, volume:40, chimes:false, music:DEFAULT_SOUND_SETTINGS.music, effects:100, voice:100, theme:'auto'});
  render(<SoundSettingsSection />);
  fireEvent.change(screen.getByRole('slider',{name:'Music volume'}),{target:{value:55}});
  fireEvent.change(screen.getByRole('slider',{name:'Effects volume'}),{target:{value:70}});
  expect(JSON.parse(window.localStorage.getItem(SOUND_SETTINGS_KEY) ?? '{}')).toEqual({enabled:true, volume:40, chimes:false, music:55, effects:70, voice:100, theme:'auto'});
  window.localStorage.clear();
  vi.stubGlobal('matchMedia', (query: string) => ({matches: query.includes('reduce'), media: query}));
  expect(loadSoundSettings().music).toBe(0);
  window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({music:35}));
  expect(loadSoundSettings().music).toBe(35);
});

const duckedFor = (audio: FakeAudio, seconds: number) => gainParams(audio).some(param => {
  const down = param.calls.findIndex(([method, value]) => method === 'setTargetAtTime' && value === DUCK_LEVEL);
  return down >= 0 && param.calls.slice(down + 1).some(([method, value, time]) => method === 'setTargetAtTime' && value === 1 && Math.abs(time - param.calls[down][2] - seconds) < 1e-9);
});

test('director stingers play once each, duck the music, and the engine finish does not repeat a victory', async () => {
  window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({enabled:true, volume:25, chimes:false, music:30}));
  const made = stubAudioContext();
  const {rerender} = render(<MatchSoundControls view={frame(1)} synchronized ambient="calm" broadcast={{tension:null, sound:null}} />);
  await waitFor(() => expect(startedSources(made[0]).length).toBeGreaterThan(10));
  const audio = made[0];
  const music = startedSources(audio).length;
  rerender(<MatchSoundControls view={frame(2)} synchronized ambient="calm" broadcast={{tension:0.8, sound:{id:1, cue:'lethal'}}} />);
  const afterLethal = startedSources(audio).length;
  expect(afterLethal).toBeGreaterThan(music);
  expect(duckedFor(audio, STINGER_SECONDS.lethal)).toBe(true);
  // The same stinger id never plays twice.
  rerender(<MatchSoundControls view={frame(3)} synchronized ambient="calm" broadcast={{tension:0.8, sound:{id:1, cue:'lethal'}}} />);
  expect(startedSources(audio).length).toBe(afterLethal);
  // A cue does not cut the stinger.
  rerender(<MatchSoundControls view={frame(4)} synchronized ambient="calm" signal={{id:1, cue:'damage', amount:2}} broadcast={{tension:0.8, sound:{id:1, cue:'lethal'}}} />);
  const stinger = startedSources(audio).slice(music, afterLethal);
  // Only their own scheduled stop: nothing cut them short.
  expect(stinger.every(node => (node.stop as {mock: {calls: unknown[]}}).mock.calls.length === 1)).toBe(true);
  rerender(<MatchSoundControls view={frame(5)} synchronized ambient="silent" broadcast={{tension:0.8, sound:{id:2, cue:'victory'}}} />);
  const afterVictory = startedSources(audio).length;
  expect(duckedFor(audio, STINGER_SECONDS.victory)).toBe(true);
  rerender(<MatchSoundControls view={frame(6)} synchronized ambient="silent" signal={{id:2, cue:'finish'}} broadcast={{tension:0.8, sound:{id:2, cue:'victory'}}} />);
  expect(startedSources(audio).length).toBe(afterVictory);
});

test('stinger ids seen before the audio started are not replayed', async () => {
  window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify({enabled:true, volume:25, chimes:false, music:0}));
  const made = stubAudioContext();
  render(<MatchSoundControls view={frame(1)} synchronized broadcast={{tension:null, sound:{id:4, cue:'highlight'}}} />);
  await waitFor(() => expect(screen.getByRole('button',{name:'Sound on'})).toHaveAttribute('aria-pressed','true'));
  expect(startedSources(made[0])).toHaveLength(0);
});
