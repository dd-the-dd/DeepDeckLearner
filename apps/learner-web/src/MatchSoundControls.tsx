// Original procedural music and effects, MIT licensed. No samples or network requests.
import { useEffect, useRef, useState } from 'react';
import type { EngineView } from './LocalPixiTable';
import { useSoundSettings } from './sound-settings';
import { AmbientMixer, applyVolumes, createSoundGraph, disposeSoundGraph, duckMusic, playCue, STINGER_CUES, type MatchCue, type SoundGraph } from './audio-engine';
import { ambientLayer, lifeLoss, type AmbientLayer } from './match-audio';

export type { MatchCue } from './audio-engine';
/** One cue to play now; `amount` is the life lost, for a damage cue. */
export type SoundSignal = {id: number; cue: MatchCue; amount?: number};
const eventCues: Record<string, MatchCue> = {
  spellCast:'cast', landPlayed:'land', attackersDeclared:'attack', attackerDeclared:'attack', blockersDeclared:'block', blockerDeclared:'block',
  damageDealt:'damage', creatureDied:'death', permanentDied:'death', permanentDestroyed:'death',
  cardMovedToBattlefield:'arrival', permanentEnteredBattlefield:'arrival',
  activatedAbilityPutOnStack:'ability', triggeredAbilityPutOnStack:'trigger', reflexiveTriggeredAbilityPutOnStack:'trigger',
  spellCountered:'counter', stackObjectCountered:'counter', cardDrawn:'draw', cardsMilled:'mill', cardMilled:'mill', libraryShuffled:'shuffle',
  zoneShuffled:'shuffle', graveyardShuffledIntoLibrary:'shuffle', handAndGraveyardShuffledIntoLibrary:'shuffle',
};
const importance: Record<MatchCue, number> = {finish:10,damage:8,death:7,counter:7,attack:6,block:6,land:5,cast:5,arrival:5,ability:4,trigger:4,draw:3,mill:3,shuffle:3,turn:2,phase:1};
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
/**
 * The table's sound: effects for each cue and, under them, ambient music
 * whose layer follows the game (see ambientLayer). Synchronized tables pass
 * `signal` and `ambient` from what is on screen, so a replay stays in step.
 */
export default function MatchSoundControls({view, signal, ambient, synchronized = false, resetKey = ''}: {view: EngineView | null; signal?: SoundSignal | null; ambient?: AmbientLayer; synchronized?: boolean; resetKey?: string}) {
  const [sound, setSound] = useSoundSettings();
  const { enabled, volume, chimes, music, effects } = sound;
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
  const lastSound = useRef({time:-Infinity, priority:0});
  const volumes = useRef({ enabled, volume, music, effects });
  volumes.current = { enabled, volume, music, effects };
  const stop = () => {
    for (const voice of voices.current) {try {voice.stop();} catch {/* Already ended. */}}
    voices.current.clear();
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
    if (graph.current) applyVolumes(graph.current, { enabled, volume, music, effects });
    if (!volume || !effects) stop();
  }, [volume, enabled, music, effects]);
  // The music: only once audio runs (after a gesture), with sound and music on, and the tab in view.
  const layer: AmbientLayer = synchronized ? (ambient ?? 'silent') : ambientLayer(view);
  useEffect(() => {
    const ambientMixer = mixer.current;
    if (!ambientMixer) return;
    if (!enabled || !running || !volume || !music || hidden) { ambientMixer.stop(); return; }
    ambientMixer.request(layer);
  }, [layer, enabled, running, volume, music, hidden]);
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
      if (cue === 'damage') amount = lifeLoss(prior, view);
    }
    const audio = context.current;
    const mix = graph.current;
    if (!cue || !enabled || !audio || !mix || !volume || !effects || audio.state !== 'running') return;
    // Phase and turn chimes repeat many times per turn: only when chosen in Settings.
    if (!chimes && (cue === 'phase' || cue === 'turn')) return;
    // At most one short gesture at a time, prioritizing important events.
    if (audio.currentTime - lastSound.current.time < .10 && importance[cue] <= lastSound.current.priority) return;
    if (voices.current.size && importance[cue] < lastSound.current.priority) return;
    stop();
    lastSound.current = {time:audio.currentTime, priority:importance[cue]};
    if (STINGER_CUES.has(cue)) duckMusic(mix, cue === 'finish' ? 2.2 : undefined);
    for (const voice of playCue(mix, cue, amount)) {
      voices.current.add(voice);
      const ended = voice.onended;
      voice.onended = (event) => { voices.current.delete(voice); if (typeof ended === 'function') ended.call(voice, event); };
    }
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
    {error && <small role="status">{error}</small>}
    {!error && enabled && needsGesture && <small role="status">Click the table to enable browser audio.</small>}
  </div>;
}
