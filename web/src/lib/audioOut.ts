import { useSyncExternalStore } from 'react';
import { getUiSetting, setUiSetting } from './uiSettings';

/**
 * Where this window's sound goes: the canvas video and the slide-change sound, in the SlideBook
 * window. The pages OBS captures (`/output`, `/sfx`) never pick a device — OBS takes their sound
 * itself, and a page that sent it elsewhere would go silent on air.
 */
const KEY = 'audio:sink';
const captured = /^\/(output|sfx)/.test(location.pathname);
let sink = captured ? '' : (getUiSetting(KEY) ?? '');
const subs = new Set<() => void>();

export function setAudioSink(id: string) {
  if (captured) return;
  sink = id;
  setUiSetting(KEY, id);
  for (const f of subs) f();
}

export function useAudioSink(): string {
  return useSyncExternalStore(f => { subs.add(f); return () => { subs.delete(f); }; }, () => sink);
}

/** Send one element's sound to the chosen device ('' = the Windows default). */
export function applySink(el: HTMLMediaElement) {
  const e = el as HTMLMediaElement & { setSinkId?: (id: string) => Promise<void>; sinkId?: string };
  if (captured || !e.setSinkId || e.sinkId === sink) return;
  e.setSinkId(sink).catch(() => { /* device gone: it stays on the default */ });
}

export interface AudioOutput { id: string; label: string }

/** The output devices, numbered when the browser keeps their names hidden. Never asks for anything: SlideBook has
 *  no use for a microphone, and asking for one on every start only to read the speaker names was a prompt too many. */
export async function listAudioOutputs(): Promise<AudioOutput[]> {
  const ds = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'audiooutput' && d.deviceId !== 'communications');
  return ds.map((d, i) => ({ id: d.deviceId === 'default' ? '' : d.deviceId, label: d.label || `Output ${i + 1}` }));
}

/** Whether the names are hidden (then the picker offers to show them). */
export const namesHidden = (outs: AudioOutput[]) => outs.some(o => o.id && /^Output \d+$/.test(o.label));

/** Only when the operator asks for the names: the browser reveals them once a page has opened a microphone,
 *  so one is opened and closed at once. Nothing is recorded. */
export async function revealOutputNames(): Promise<AudioOutput[]> {
  try {
    const s = await navigator.mediaDevices.getUserMedia({ audio: true });
    s.getTracks().forEach(t => t.stop());
  } catch { /* refused: they stay numbered */ }
  return listAudioOutputs();
}
