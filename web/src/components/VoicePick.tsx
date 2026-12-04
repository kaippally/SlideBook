import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { attempt, notify } from './Dialog';

// The voice of every narration, chosen in the Audio step (BUG-2085): the engine, and the English and Malayalam voices by
// NAME — with ElevenLabs, the account's own voices (your clones among them) as well as the premade ones. Saved as the
// default for every future video; a short picks it up at its next remake.

interface Voice { id: string; name: string; labels?: string }

export function VoicePick({ onChanged }: { onChanged: () => void }) {
  const [engine, setEngine] = useState('');
  const [hasKey, setHasKey] = useState(false);
  const [voices, setVoices] = useState<Voice[]>([]);
  const [en, setEn] = useState('');
  const [ml, setMl] = useState('');
  const [tEngine, setTEngine] = useState('gemini');
  const [tVoice, setTVoice] = useState('');
  const [gem, setGem] = useState<string[]>([]);
  const [eleven, setEleven] = useState<Voice[]>([]);
  const load = () => Promise.all([
    api<{ ttsProvider: string; hasElevenKey: boolean }>('/api/settings').then(s => { setEngine(s.ttsProvider); setHasKey(s.hasElevenKey); }),
    api<{ defaults: { voice: string; voiceMl: string; titleEngine: string; titleVoice: string }; voices: Voice[]; geminiVoices: string[]; elevenVoices: Voice[] }>('/api/short-defaults').then(r => {
      setVoices(r.voices); setEn(r.defaults.voice || ''); setMl(r.defaults.voiceMl || '');
      setTEngine(r.defaults.titleEngine || 'gemini'); setTVoice(r.defaults.titleVoice || ''); setGem(r.geminiVoices || []); setEleven(r.elevenVoices || []);
    }),
  ]).catch(() => {});
  useEffect(() => { void load(); }, []);
  const pickEngine = async (e: string) => {
    if (await attempt(api('/api/settings', { method: 'PUT', json: { ttsProvider: e } }), 'Voice engine')) {
      await load();
      notify(`Voices come from ${e === 'elevenlabs' ? 'ElevenLabs' : 'Gemini'} now — pick the English and Malayalam voices.`);
      onChanged();
    }
  };
  const pickVoice = async (key: 'voice' | 'voiceMl', v: string) => {
    if (key === 'voice') setEn(v); else setMl(v);
    if (await attempt(api('/api/short-defaults', { method: 'PUT', json: { [key]: v } }), 'Voice')) onChanged();
  };
  // The titles' own engine and voice (Nishad, 2026-12-04): one voice reads every point's heading.
  const pickTitle = async (engine: string, voice: string) => {
    setTEngine(engine); setTVoice(voice);
    if (await attempt(api('/api/short-defaults', { method: 'PUT', json: { titleEngine: engine, titleVoice: voice } }), 'Title voice')) {
      notify('Title voice saved. Every title is read again by it at the next Play or render.');
      onChanged();
    }
  };
  const tList = tEngine === 'elevenlabs' ? eleven : gem.map(g => ({ id: g, name: g, labels: '' }));
  const tKnown = tList.some(x => x.id === tVoice);
  const known = (v: string) => !v || voices.some(x => x.id === v);
  const field = 'bg-[#0d1117] border border-slate-700 rounded px-1.5 py-1 text-[11px] min-w-0';
  const opts = voices.map(v => <option key={v.id} value={v.id}>{v.name.trim()}{v.labels ? ` — ${v.labels}` : ''}</option>);
  return (
    <div className="rounded border border-slate-800 p-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px] text-slate-300">
      <span className="text-[10px] uppercase tracking-wider text-slate-500 w-full">The voice — default for every future video</span>
      <label className="flex items-center gap-1.5">Engine
        <select value={engine} onChange={e => void pickEngine(e.target.value)} className={field}>
          <option value="gemini">Gemini</option>
          <option value="elevenlabs" disabled={!hasKey}>ElevenLabs{hasKey ? '' : ' (no key in Settings)'}</option>
        </select>
      </label>
      <label className="flex items-center gap-1.5">English voice
        <select value={known(en) ? en : ''} onChange={e => void pickVoice('voice', e.target.value)} className={`${field} max-w-[260px]`}>
          {!known(en) && <option value="">— pick a voice —</option>}
          {opts}
        </select>
      </label>
      <label className="flex items-center gap-1.5">Malayalam voice
        <select value={known(ml) ? ml : ''} onChange={e => void pickVoice('voiceMl', e.target.value)} className={`${field} max-w-[260px]`}>
          <option value="">Same as English</option>
          {opts}
        </select>
      </label>
      <label className="flex items-center gap-1.5">Title engine
        <select value={tEngine} onChange={e => { const en2 = e.target.value; const first = en2 === 'elevenlabs' ? eleven[0]?.id : gem[0]; void pickTitle(en2, first || ''); }} className={field}>
          <option value="gemini">Gemini</option>
          <option value="elevenlabs" disabled={!hasKey}>ElevenLabs{hasKey ? '' : ' (no key in Settings)'}</option>
        </select>
      </label>
      <label className="flex items-center gap-1.5">Title voice
        <select value={tKnown ? tVoice : ''} onChange={e => void pickTitle(tEngine, e.target.value)} className={`${field} max-w-[260px]`}>
          {!tKnown && <option value="">— pick a voice —</option>}
          {tList.map(v => <option key={v.id} value={v.id}>{v.name.trim()}{v.labels ? ` — ${v.labels}` : ''}</option>)}
        </select>
      </label>
      {voices.length === 0 && <span className="text-amber-300">No voices came back from {engine === 'elevenlabs' ? 'ElevenLabs' : 'Gemini'}.</span>}
    </div>
  );
}
