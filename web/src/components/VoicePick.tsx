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
  const load = () => Promise.all([
    api<{ ttsProvider: string; hasElevenKey: boolean }>('/api/settings').then(s => { setEngine(s.ttsProvider); setHasKey(s.hasElevenKey); }),
    api<{ defaults: { voice: string; voiceMl: string }; voices: Voice[] }>('/api/short-defaults').then(r => { setVoices(r.voices); setEn(r.defaults.voice || ''); setMl(r.defaults.voiceMl || ''); }),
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
      {voices.length === 0 && <span className="text-amber-300">No voices came back from {engine === 'elevenlabs' ? 'ElevenLabs' : 'Gemini'}.</span>}
    </div>
  );
}
