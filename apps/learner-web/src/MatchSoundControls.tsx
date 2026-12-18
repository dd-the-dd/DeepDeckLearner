// Original procedural music and effects, MIT licensed. No samples or network requests.
import { useEffect, useRef, useState } from 'react';
import MusicThemePicker from './MusicThemePicker';
import { MUSIC_THEMES, type MusicThemeId } from './music-themes';
import { resolveMusicTheme } from './music-theme-choice';
import type { EngineView } from './LocalPixiTable';
import { useSoundSettings } from './sound-settings';
import { AmbientMixer, applyVolumes, createSoundGraph, disposeSoundGraph, duckMusic, playCue, playStinger, STINGER_CUES, STINGER_SECONDS, type BroadcastSound, type MatchCue, type SoundGraph } from './audio-engine';
import { ambientLayer, cueAmount, musicLayer, type AmbientLayer } from './match-audio';
import type { BroadcastAudio } from './broadcast-audio';

export type { MatchCue } from './audio-engine';
/** One cue to play now; `amount` sizes it: life lost (damage), life gained (lifeGain) or mana value (cast). */
export type SoundSignal = {id: number; cue: MatchCue; amount?: number};
const eventCues: Record<string, MatchCue> = {
  spellCast:'cast', landPlayed:'land', attackersDeclared:'attack', attackerDeclared:'attack', blockersDeclared:'block', blockerDeclared:'block',
  damageDealt:'damage', creatureDied:'death', permanentDied:'death', permanentDestroyed:'removal', permanentExiled:'removal', lifeGained:'lifeGain',
  cardMovedToBattlefield:'arrival', permanentEnteredBattlefield:'arrival',
  activatedAbilityPutOnStack:'ability', triggeredAbilityPutOnStack:'trigger', reflexiveTriggeredAbilityPutOnStack:'trigger',
  spellCountered:'counter', stackObjectCountered:'counter', cardDrawn:'draw', cardsMilled:'mill', cardMilled:'mill', libraryShuffled:'shuffle',
  zoneShuffled:'shuffle', graveyardShuffledIntoLibrary:'shuffle', handAndGraveyardShuffledIntoLibrary:'shuffle',
};
const importance: Record<MatchCue, number> = {finish:10,damage:8,removal:7,death:7,counter:7,attack:6,block:6,lifeGain:6,land:5,cast:5,arrival:5,ability:4,trigger:4,draw:3,mill:3,shuffle:3,turn:2,phase:1};
export function matchCue(previous: EngineView | null, next: EngineView): MatchCue | null {
  if (!previous || previous.sessionId !== next.sessionId || next.revision <= previous.revision) return null;
  if (next.state?.outcome?.winner && !previous.state?.outcome?.winner) return 'finish';
  if (next.state?.players?.some(p => {
    const prior = previous.state?.players?.find(player => player.id === p.id);
    return typeof p.life === 'number' && typeof prior?.life === 'number' && p.life < prior.life;
  })) return 'damage';
  const priorSequence = Math.max(0, ...(previous.state?.events ?? []).map(e => Number(e.sequence ?? 0)));
  const cues = (next.state?.events ?? []).filter(e => Number(e.sequence ?? 0) > priorSequence)
    .map(e => eventCues[String(e.kind)]).filter((cue): cue is MatchCue => Boolean(cue));
  if (cues.length) return cues.sort((a,b) => importance[b] - importance[a])[0];
  if (next.state?.players?.some(p => {
    const prior = previous.state?.players?.find(player => player.id === p.id);
    return typeof p.life === 'number' && typeof prior?.life === 'number' && p.life > prior.life;
  })) return 'lifeGain';
  const action = next.state?.events?.length ? '' : (next as EngineView & {selectedAction?: {kind?: string}}).selectedAction?.kind ?? '';
  if (/attack/i.test(action)) return 'attack';
  if (/block/i.test(action)) return 'block';
  if (/playLand/i.test(action)) return 'land';
  if (/activate/i.test(action)) return 'ability';
  if (/cast/i.test(action)) return 'cast';
  if (next.state?.turnNumber !== previous.state?.turnNumber) return 'turn';
  // Only real phase changes, not individual steps or priority passes.
  const phase = (state: EngineView['state']) => state?.phase ?? phaseForStep(state?.step);
  if (phase(previous.state) && phase(next.state) && phase(previous.state) !== phase(next.state)) return 'phase';
  return null;
}
export function phaseForStep(step?: string): string | undefined {
  return ({untap:'beginning',upkeep:'beginning',draw:'beginning',precombatMain:'precombatMain',main1:'precombatMain',beginCombat:'combat',beginningOfCombat:'combat',declareAttackers:'combat',declareBlockers:'combat',firstStrikeDamage:'combat',combatDamage:'combat',endCombat:'combat',endOfCombat:'combat',postcombatMain:'postcombatMain',main2:'postcombatMain',end:'ending',endStep:'ending',cleanup:'ending'} as Record<string,string>)[step ?? ''];
}
/** A game-ending stinger and the engine's finish cue within this window play only once. */
export const ENDING_WINDOW_SECONDS = 4;
const ENDINGS: ReadonlySet<BroadcastSound> = new Set(['victory', 'elimination']);
/**
 * The table's sound: effects for each cue and, under them, adaptive music
 * whose layer follows the game (see ambientLayer). Synchronized tables pass
 * `signal` and `ambient` from what is on screen, so a replay stays in step.
 * `broadcast` carries the director's cues (Contract 4): its tension, once
 * given, leads the music instead of the life heuristic, and its stingers
 * play over everything with the music ducked. `autoTheme` is the music
 * theme of the decks on the table (see autoMusicTheme), played when the
 * theme setting is Auto.
 */
export default function MatchSoundControls({view, signal, ambient, synchronized = false, resetKey = '', broadcast = null, autoTheme = 'arena'}: {view: EngineView | null; signal?: SoundSignal | null; ambient?: AmbientLayer; synchronized?: boolean; resetKey?: string; broadcast?: BroadcastAudio | null; autoTheme?: MusicThemeId}) {
  const [sound, setSound] = useSoundSettings();
  const { enabled, volume, chimes, music, effects, voice } = sound;
  // Shuffle picks one theme per game: the engine session, else the table's reset key.
  const themeId = resolveMusicTheme(sound.theme, autoTheme, view?.sessionId || resetKey);
  const setEnabled = (value: boolean) => setSound({ enabled: value });
  const setVolume = (value: number) => setSound({ volume: value });
  const setMusic = (value: number) => setSound({ music: value });
  const [needsGesture, setNeedsGesture] = useState(false);
  const [running, setRunning] = useState(false);
  const [hidden, setHidden] = useState(() => typeof document !== 'undefined' && document.visibilityState === 'hidden');
  const [error, setError] = useState('');
  const context = useRef<AudioContext | null>(null);
  const graph = useRef<SoundGraph | null>(null);
  const mixer = useRef<AmbientMixer | null>(null);
  const previous = useRef<EngineView | null>(null);
  const consumedSignal = useRef<number | undefined>(undefined);
  const voices = useRef(new Set<AudioScheduledSourceNode>());
  const stingerVoices = useRef(new Set<AudioScheduledSourceNode>());
  const consumedStinger = useRef<number | undefined>(broadcast?.sound?.id);
  const lastEnding = useRef(-Infinity);
  const lastSound = useRef({time:-Infinity, priority:0});
  const volumes = useRef({ enabled, volume, music, effects, voice });
  volumes.current = { enabled, volume, music, effects, voice };
  const stop = () => {
    for (const set of [voices.current, stingerVoices.current]) {
      for (const node of set) {try {node.stop();} catch {/* Already ended. */}}
      set.clear();
    }
  };
  const track = (set: Set<AudioScheduledSourceNode>, played: AudioScheduledSourceNode[]) => {
    for (const node of played) {
      set.add(node);
      const ended = node.onended;
      node.onended = (event) => { set.delete(node); if (typeof ended === 'function') ended.call(node, event); };
    }
  };
  function initializeAudio() {
    if (!context.current || context.current.state === 'closed') {
      context.current = new AudioContext();
      graph.current = createSoundGraph(context.current);
      mixer.current = new AmbientMixer(graph.current);
      applyVolumes(graph.current, volumes.current);
    }
    return context.current;
  }
  async function unlock() {
    try {
      const audio = initializeAudio();
      // An initial resume may remain pending until the first user gesture.
      // Keep playback running and explain the browser restriction explicitly.
      setNeedsGesture(audio.state !== 'running');
      await audio.resume();
      setNeedsGesture(audio.state !== 'running');
      setRunning(audio.state === 'running');
      setError('');
    } catch {setError('Audio is unavailable in this browser.');}
  }
  async function toggle() {
    if (enabled) {stop(); mixer.current?.stop(); setEnabled(false); return;}
    setEnabled(true);
    await unlock();
  }
  useEffect(() => {
    if (!enabled) return;
    void unlock();
    const resume = () => { if (context.current?.state !== 'running') void unlock(); };
    document.addEventListener('pointerdown', resume, true);
    document.addEventListener('keydown', resume, true);
    return () => {
      document.removeEventListener('pointerdown', resume, true);
      document.removeEventListener('keydown', resume, true);
    };
    // Audio preference changes, not every game frame, manage the context.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled]);
  useEffect(() => {
    const follow = () => setHidden(document.visibilityState === 'hidden');
    document.addEventListener('visibilitychange', follow);
    return () => document.removeEventListener('visibilitychange', follow);
  }, []);
  useEffect(() => {
    if (graph.current) applyVolumes(graph.current, { enabled, volume, music, effects, voice });
    if (!volume || !effects) stop();
  }, [volume, enabled, music, effects, voice]);
  // The music: only once audio runs (after a gesture), with sound and music on, and the tab in view.
  // The director's tension leads once it is known; the end of the game still silences it.
  const heuristic: AmbientLayer = synchronized ? (ambient ?? 'silent') : ambientLayer(view);
  const tension = broadcast?.tension ?? null;
  const layer = musicLayer(heuristic, tension);
  useEffect(() => {
    const ambientMixer = mixer.current;
    if (!ambientMixer) return;
    if (!enabled || !running || !volume || !music || hidden) { ambientMixer.stop(); return; }
    ambientMixer.setTheme(MUSIC_THEMES[themeId]);
    ambientMixer.setIntensity(tension ?? 0.5);
    ambientMixer.request(layer);
  }, [layer, tension, enabled, running, volume, music, hidden, themeId]);
  // Director stingers: each id plays once, over the cues, with the music ducked.
  const stingerId = broadcast?.sound?.id;
  const stingerCue = broadcast?.sound?.cue;
  useEffect(() => {
    if (stingerId === undefined || stingerId === consumedStinger.current || !stingerCue) return;
    consumedStinger.current = stingerId;
    const audio = context.current;
    const mix = graph.current;
    if (!enabled || !audio || !mix || !volume || !effects || audio.state !== 'running') return;
    if (ENDINGS.has(stingerCue)) {
      if (audio.currentTime - lastEnding.current < ENDING_WINDOW_SECONDS) return;
      lastEnding.current = audio.currentTime;
    }
    duckMusic(mix, STINGER_SECONDS[stingerCue]);
    track(stingerVoices.current, playStinger(mix, stingerCue));
  }, [stingerId, stingerCue, enabled, volume, effects]);
  useEffect(() => {stop(); previous.current = view;}, [resetKey]);
  useEffect(() => {
    const prior = previous.current;
    previous.current = view;
    let cue: MatchCue | null = null;
    let amount = 0;
    if (synchronized) {
      if (signal && signal.id !== consumedSignal.current) { cue = signal.cue; amount = signal.amount ?? 0; }
      consumedSignal.current = signal?.id;
    } else if (view) {
      cue = matchCue(prior, view);
      amount = cueAmount(cue, prior, view);
    }
    const audio = context.current;
    const mix = graph.current;
    if (!cue || !enabled || !audio || !mix || !volume || !effects || audio.state !== 'running') return;
    // Phase and turn chimes repeat many times per turn: only when chosen in Settings.
    if (!chimes && (cue === 'phase' || cue === 'turn')) return;
    // At most one short gesture at a time, prioritizing important events.
    if (audio.currentTime - lastSound.current.time < .10 && importance[cue] <= lastSound.current.priority) return;
    if (voices.current.size && importance[cue] < lastSound.current.priority) return;
    if (cue === 'finish') {
      // The director's victory fanfare already ended the game.
      if (audio.currentTime - lastEnding.current < ENDING_WINDOW_SECONDS) return;
      lastEnding.current = audio.currentTime;
    }
    // A new cue cuts the previous cue, never a director stinger.
    for (const node of voices.current) {try {node.stop();} catch {/* Already ended. */}}
    voices.current.clear();
    lastSound.current = {time:audio.currentTime, priority:importance[cue]};
    if (STINGER_CUES.has(cue)) duckMusic(mix, cue === 'finish' ? 2.2 : undefined);
    track(voices.current, playCue(mix, cue, amount));
  }, [view, signal, synchronized, enabled, volume, effects, chimes]);
  useEffect(() => () => {
    stop();
    mixer.current?.stop();
    if (graph.current) disposeSoundGraph(graph.current);
    void context.current?.close();
    context.current = null; graph.current = null; mixer.current = null;
  }, []);
  return <div className="match-sound-controls" title="Original synthesized music and effects · more sound options in Settings">
    <button type="button" className="match-sound-toggle" aria-pressed={enabled} aria-label={enabled ? 'Sound on' : 'Sound off'} title={enabled ? 'Sound on · click to mute' : 'Sound off · click to unmute'} onClick={() => void toggle()}><span aria-hidden="true">{enabled ? '🔊' : '🔇'}</span><span className="match-sound-text">{enabled ? 'Sound on' : 'Sound off'}</span></button>
    <label className="match-volume" title={`Volume ${volume}%`}><span className="match-volume-text">Volume</span><input aria-label="Match sound volume" type="range" min={0} max={100} value={volume} onChange={e => setVolume(Number(e.target.value))} /></label>
    <label className="match-volume match-music" title={`Music ${music}%`}><span className="match-music-glyph" aria-hidden="true">♪</span><span className="match-volume-text">Music</span><input aria-label="Match music volume" type="range" min={0} max={100} value={music} disabled={!enabled} onChange={e => setMusic(Number(e.target.value))} /></label>
    <MusicThemePicker className="match-music-theme" label="Match music theme" value={sound.theme} playing={themeId} disabled={!enabled} onChange={(theme) => setSound({ theme })} />
    {error && <small role="status">{error}</small>}
    {!error && enabled && needsGesture && <small role="status">Click the table to enable browser audio.</small>}
  </div>;
}
