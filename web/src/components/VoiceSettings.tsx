import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { attempt, notify } from './Dialog';

// "Voice — who reads the shorts": the engine, the ElevenLabs key and model, the closing lines and the pronunciations.
// ONE component, shown in Settings and in the upload wizard (BUG-2090), saved with its own button so the two never
// disagree. Partial saves are safe: /api/settings changes only the keys it is sent.

interface VoiceCfg {
  hasElevenKey: boolean; ttsProvider: 'gemini' | 'elevenlabs'; elevenModel: string; elevenModels: string[]; elevenMalayalam: string[];
  plug: Record<'English' | 'Malayalam', string>; plugDefault: Record<'English' | 'Malayalam', string>; pronounce: Record<string, Record<string, string>>;
}
type Pron = { lang: 'Malayalam' | 'English' | 'Both'; written: string; said: string };

export function VoiceSettings({ onSaved }: { onSaved?: () => void }) {
  const [s, setS] = useState<VoiceCfg | null>(null);
  const [eleven, setEleven] = useState('');
  const [provider, setProvider] = useState<'gemini' | 'elevenlabs'>('gemini');
  const [model, setModel] = useState('');
  const [plug, setPlug] = useState<{ English: string; Malayalam: string }>({ English: '', Malayalam: '' });
  const [pron, setPron] = useState<Pron[]>([]);
  const [dirty, setDirty] = useState(false);
  const take = (v: VoiceCfg) => {
    setS(v); setProvider(v.ttsProvider); setModel(v.elevenModel);
    setPlug({ English: v.plug?.English ?? '', Malayalam: v.plug?.Malayalam ?? '' });
    setPron(Object.entries(v.pronounce ?? {}).flatMap(([lang, rows]) => Object.entries(rows).map(([written, said]) => ({ lang: lang as Pron['lang'], written, said }))));
    setDirty(false);
  };
  useEffect(() => { void api<VoiceCfg>('/api/settings').then(take).catch(() => {}); }, []);
  const change = <T,>(set: (v: T) => void) => (v: T) => { set(v); setDirty(true); };
  const save = async () => {
    const body: Record<string, unknown> = {
      ttsProvider: eleven.trim() && !s?.hasElevenKey ? 'elevenlabs' : provider, elevenModel: model, plug,
      pronounce: pron.reduce((acc, r) => { if (r.written.trim() && r.said.trim()) (acc[r.lang] ||= {})[r.written.trim()] = r.said.trim(); return acc; }, {} as Record<string, Record<string, string>>),
    };
    if (eleven.trim()) body.elevenKey = eleven.trim();
    const r = await attempt(api<VoiceCfg>('/api/settings', { method: 'PUT', json: body }), 'Save the voice settings');
    if (r) { take(r); setEleven(''); notify('Voice settings saved'); onSaved?.(); }
  };
  if (!s) return <p className="text-slate-500 text-[12px]">Loading…</p>;
  const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
  return (
    <div className="flex flex-col gap-2 text-[12px] text-slate-300">
      <div className="flex gap-3 text-slate-300">
        {(['gemini', 'elevenlabs'] as const).map(p => (
          <label key={p} className="flex items-center gap-1">
            <input type="radio" name="tts-voice" checked={provider === p} disabled={p === 'elevenlabs' && !s.hasElevenKey && !eleven.trim()}
              onChange={() => change(setProvider)(p)} />
            {p === 'gemini' ? 'Gemini TTS' : 'ElevenLabs'}
          </label>
        ))}
      </div>
      <input type="password" value={eleven} onChange={e => change(setEleven)(e.target.value)} placeholder={s.hasElevenKey ? 'ElevenLabs key saved — paste to replace' : 'Paste your ElevenLabs API key (profile → API keys)'} className={field} />
      <label className="flex items-center gap-2 text-slate-400">Model
        <select value={model} onChange={e => change(setModel)(e.target.value)} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5 text-slate-100">
          {s.elevenModels.map(m => <option key={m} value={m}>{m}{s.elevenMalayalam.includes(m) ? ' (Malayalam)' : ''}</option>)}
        </select>
      </label>
      <span className="mt-1 text-[11px] text-slate-300">Closing line — every narration ends with it</span>
      {(['Malayalam', 'English'] as const).map(l => (
        <div key={l} className="flex flex-col gap-0.5">
          <div className="flex items-center gap-2 text-[10px] text-slate-500"><span>{l === 'Malayalam' ? 'മലയാളം' : 'English'}</span>
            {s.plugDefault && plug[l] !== s.plugDefault[l] && <button onClick={() => change(setPlug)({ ...plug, [l]: s.plugDefault[l] })} className="ml-auto hover:text-slate-200">Reset</button>}</div>
          <textarea value={plug[l]} onChange={e => change(setPlug)({ ...plug, [l]: e.target.value })} rows={2} className={field} />
        </div>
      ))}
      <span className="mt-1 text-[11px] text-slate-300">Pronunciation — written → said, whole words, applied before anything else</span>
      <p className="text-[10px] text-slate-500">The card shows the written form; the voice is sent the spoken one. "Both" applies to either language. The channel is always കൈപ്പ്സ് കഫെ in Malayalam.</p>
      {pron.map((r, i) => (
        <div key={i} className="flex gap-1 items-center">
          <select value={r.lang} onChange={e => change(setPron)(pron.map((x, k) => (k === i ? { ...x, lang: e.target.value as Pron['lang'] } : x)))} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-1 text-[11px] text-slate-100">
            <option value="Malayalam">മലയാളം</option><option value="English">English</option><option value="Both">Both</option>
          </select>
          <input value={r.written} placeholder="written" onChange={e => change(setPron)(pron.map((x, k) => (k === i ? { ...x, written: e.target.value } : x)))} className={field} />
          <span className="text-slate-500">→</span>
          <input value={r.said} placeholder="said" onChange={e => change(setPron)(pron.map((x, k) => (k === i ? { ...x, said: e.target.value } : x)))} className={field} />
          <button onClick={() => change(setPron)(pron.filter((_, k) => k !== i))} className="px-2 rounded border border-rose-900 text-rose-300 text-[11px]">✕</button>
        </div>
      ))}
      <div className="flex items-center gap-2">
        <button onClick={() => setPron(p => [...p, { lang: 'Malayalam', written: '', said: '' }])} className="px-2 py-1 rounded border border-slate-700 text-[11px]">＋ Pronunciation</button>
        <button disabled={!dirty} onClick={() => void save()} className="ml-auto px-3 py-1 rounded text-[11px] font-semibold bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-40">Save voice settings</button>
      </div>
      <p className="text-[10px] text-slate-500">Only v4 and v3 speak Malayalam. The key needs <b>Voices: read</b> and <b>Text to speech</b> permissions (or no restrictions). A voice-over already made keeps its file; a new one is read by the engine chosen here. ElevenLabs bills characters: the <b>elevenlabs</b> line in AI prices is USD per million characters.</p>
    </div>
  );
}
