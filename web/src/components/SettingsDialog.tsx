import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { api } from '../lib/api';
import { attempt, notify } from './Dialog';
import { botSummary, type BotStatus } from './BotDialog';

interface Stance { id: string; name: string; standing: string }
interface Critique { stances: Stance[]; activeId: string; ridicule: number; temperature: number; maxResults: number; language: string; customInstruction: string }
export interface Settings {
  hasGeminiKey: boolean; hasElevenKey: boolean; ttsProvider: 'gemini' | 'elevenlabs'; elevenModel: string; elevenModels: string[]; elevenMalayalam: string[];
  plug: Record<'English' | 'Malayalam', string>; plugDefault: Record<'English' | 'Malayalam', string>; pronounce: Record<string, Record<string, string>>;
  usage: Array<{ avoid: string; use: string; note: string }>;
  blurWords: string[]; blurAllText: boolean;
  critique: Critique; port: number; cardLook?: { card?: unknown; border?: unknown } | null;
}
type PriceKey = 'in' | 'in_audio' | 'out' | 'out_audio' | 'out_image';
interface Prices { prices: Record<string, Record<PriceKey, number>>; defaults: Record<string, Record<PriceKey, number>>; keys: PriceKey[] }
const PRICE_LABEL: Record<PriceKey, string> = { in: 'Text in', in_audio: 'Audio in', out: 'Text out', out_audio: 'Audio out', out_image: 'Image out' };

const LANGS = ['', 'English', 'Malayalam', 'Hindi', 'Tamil', 'Arabic', 'Urdu'];

export function SettingsDialog({ onClose, onSaved, bot, onBot }: { onClose: () => void; onSaved: (s: Settings) => void; bot: BotStatus | null; onBot: () => void }) {
  const [s, setS] = useState<Settings | null>(null);
  const [gemini, setGemini] = useState('');
  const [eleven, setEleven] = useState('');
  const [tts, setTts] = useState<{ provider: 'gemini' | 'elevenlabs'; model: string } | null>(null);
  // Nishad's own voice rules (BUG-2035): the closing line per language, and pronunciation rows (written → said).
  const [plug, setPlug] = useState<{ English: string; Malayalam: string } | null>(null);
  const [pron, setPron] = useState<Array<{ lang: 'Malayalam' | 'English' | 'Both'; written: string; said: string }>>([]);
  // The usage dictionary (BUG-2036): words Nishad does not use → the words he uses; in every Malayalam prompt and enforced after.
  const [usage, setUsage] = useState<Array<{ avoid: string; use: string; note: string }>>([]);
  // Privacy (BUG-2038): words (brands, names) pixelated wherever they appear on screen; or every on-screen text.
  const [blurWords, setBlurWords] = useState('');
  const [blurAll, setBlurAll] = useState(false);
  const [crit, setCrit] = useState<Critique | null>(null);
  const [stanceId, setStanceId] = useState('');
  const [rules, setRules] = useState<{ text: string; default: string } | null>(null);
  const [prefs, setPrefs] = useState<{ text: string; default: string } | null>(null);
  const [prices, setPrices] = useState<Prices | null>(null);

  useEffect(() => {
    api<Settings>('/api/settings').then(v => {
      setS(v); setCrit(v.critique); setStanceId(v.critique.activeId); setTts({ provider: v.ttsProvider, model: v.elevenModel });
      setPlug({ English: v.plug?.English ?? '', Malayalam: v.plug?.Malayalam ?? '' });
      setUsage(v.usage ?? []);
      setBlurWords((v.blurWords ?? []).join('\n')); setBlurAll(!!v.blurAllText);
      setPron(Object.entries(v.pronounce ?? {}).flatMap(([lang, rows]) => Object.entries(rows).map(([written, said]) => ({ lang: lang as 'Malayalam' | 'English' | 'Both', written, said }))));
    });
    api<{ text: string; default: string }>('/api/house-rules').then(setRules).catch(() => {});
    api<{ text: string; default: string }>('/api/report-guidance').then(setPrefs).catch(() => {});
    api<Prices>('/api/prices').then(setPrices).catch(() => {});
  }, []);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [onClose]);

  const save = async () => {
    if (!crit) return;
    const body: any = { critique: { ...crit, activeId: stanceId } };
    if (gemini.trim()) body.geminiKey = gemini.trim();
    if (eleven.trim()) body.elevenKey = eleven.trim();
    if (tts) { body.ttsProvider = eleven.trim() && !s?.hasElevenKey ? 'elevenlabs' : tts.provider; body.elevenModel = tts.model; }
    if (plug) body.plug = plug;
    body.usage = usage.filter(r => r.avoid.trim() && r.use.trim());
    body.blurWords = blurWords.split(/\n/).map(w => w.trim()).filter(Boolean); body.blurAllText = blurAll;
    body.pronounce = pron.reduce((acc, r) => { if (r.written.trim() && r.said.trim()) (acc[r.lang] ||= {})[r.written.trim()] = r.said.trim(); return acc; }, {} as Record<string, Record<string, string>>);
    const r = await attempt(api<Settings>('/api/settings', { method: 'PUT', json: body }), 'Save settings');
    if (rules) await attempt(api('/api/house-rules', { method: 'PUT', json: { text: rules.text === rules.default ? '' : rules.text } }), 'Save house rules');
    if (prefs) await attempt(api('/api/report-guidance', { method: 'PUT', json: { text: prefs.text === prefs.default ? '' : prefs.text } }), 'Save report preferences');
    if (prices) await attempt(api('/api/prices', { method: 'PUT', json: { prices: prices.prices } }), 'Save AI prices');
    if (r) { setS(r); setGemini(''); setEleven(''); setTts({ provider: r.ttsProvider, model: r.elevenModel }); onSaved(r); notify('Settings saved'); }
  };
  const setPrice = (model: string, key: PriceKey, v: string) =>
    prices && setPrices({ ...prices, prices: { ...prices.prices, [model]: { ...prices.prices[model], [key]: Math.max(0, Number(v) || 0) } } });

  const stance = crit?.stances.find(x => x.id === stanceId);
  const setStance = (patch: Partial<Stance>) => crit && setCrit({ ...crit, stances: crit.stances.map(x => (x.id === stanceId ? { ...x, ...patch } : x)) });
  const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
  const outputUrl = `http://127.0.0.1:${s?.port ?? 8780}/output`;

  return createPortal(
    <div className="fixed inset-0 z-[900] grid place-items-center bg-black/60" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="w-[760px] max-w-[95vw] max-h-[92vh] flex flex-col rounded-lg border border-slate-700 bg-[#11151c] shadow-2xl">
        <div className="px-4 py-2.5 border-b border-slate-800 text-sm font-semibold text-slate-100">Settings</div>
        {!s || !crit ? <div className="p-6 text-slate-500 text-sm">Loading…</div> : (
          <div className="p-4 overflow-auto grid grid-cols-2 gap-x-6 gap-y-4 text-[12px] text-slate-300">
            <section className="flex flex-col gap-2">
              <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-400">OBS</h3>
              <p className="text-slate-400">Add a <b>Browser Source</b> (1920×1080) with this URL. It shows the book that is on air.</p>
              <div className="flex gap-1">
                <input readOnly value={outputUrl} className={`${field} font-mono`} />
                <button onClick={() => { void navigator.clipboard.writeText(outputUrl); notify('Copied'); }} className="px-2 rounded border border-slate-700 text-[11px]">Copy</button>
              </div>
              <h3 className="mt-2 text-[11px] font-bold uppercase tracking-wider text-slate-400">Gemini</h3>
              <input type="password" value={gemini} onChange={e => setGemini(e.target.value)} placeholder={s.hasGeminiKey ? 'Key saved — paste to replace' : 'Paste your Gemini API key'} className={field} />
              <h3 className="mt-2 text-[11px] font-bold uppercase tracking-wider text-slate-400">Voice — who reads the shorts</h3>
              <div className="flex gap-3 text-slate-300">
                {(['gemini', 'elevenlabs'] as const).map(p => (
                  <label key={p} className="flex items-center gap-1">
                    <input type="radio" name="tts" checked={(tts?.provider ?? s.ttsProvider) === p} disabled={p === 'elevenlabs' && !s.hasElevenKey && !eleven.trim()}
                      onChange={() => tts && setTts({ ...tts, provider: p })} />
                    {p === 'gemini' ? 'Gemini TTS' : 'ElevenLabs'}
                  </label>
                ))}
              </div>
              <input type="password" value={eleven} onChange={e => setEleven(e.target.value)} placeholder={s.hasElevenKey ? 'ElevenLabs key saved — paste to replace' : 'Paste your ElevenLabs API key (profile → API keys)'} className={field} />
              <label className="flex items-center gap-2 text-slate-400">Model
                <select value={tts?.model ?? s.elevenModel} onChange={e => tts && setTts({ ...tts, model: e.target.value })} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5 text-slate-100">
                  {s.elevenModels.map(m => <option key={m} value={m}>{m}{s.elevenMalayalam.includes(m) ? ' (Malayalam)' : ''}</option>)}
                </select>
              </label>
              {plug && (<>
                <span className="mt-1 text-[11px] text-slate-300">Closing line — every narration ends with it</span>
                {(['Malayalam', 'English'] as const).map(l => (
                  <div key={l} className="flex flex-col gap-0.5">
                    <div className="flex items-center gap-2 text-[10px] text-slate-500"><span>{l === 'Malayalam' ? 'മലയാളം' : 'English'}</span>
                      {s.plugDefault && plug[l] !== s.plugDefault[l] && <button onClick={() => setPlug({ ...plug, [l]: s.plugDefault[l] })} className="ml-auto hover:text-slate-200">Reset</button>}</div>
                    <textarea value={plug[l]} onChange={e => setPlug({ ...plug, [l]: e.target.value })} rows={2} className={field} />
                  </div>
                ))}
                <span className="mt-1 text-[11px] text-slate-300">Pronunciation — written → said, whole words, applied before anything else</span>
                <p className="text-[10px] text-slate-500">The card shows the written form; the voice is sent the spoken one. "Both" applies to either language. The channel is always കൈപ്പ്സ് കഫെ in Malayalam.</p>
                {pron.map((r, i) => (
                  <div key={i} className="flex gap-1 items-center">
                    <select value={r.lang} onChange={e => setPron(p => p.map((x, k) => (k === i ? { ...x, lang: e.target.value as typeof r.lang } : x)))} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-1 text-[11px] text-slate-100">
                      <option value="Malayalam">മലയാളം</option><option value="English">English</option><option value="Both">Both</option>
                    </select>
                    <input value={r.written} placeholder="written" onChange={e => setPron(p => p.map((x, k) => (k === i ? { ...x, written: e.target.value } : x)))} className={field} />
                    <span className="text-slate-500">→</span>
                    <input value={r.said} placeholder="said" onChange={e => setPron(p => p.map((x, k) => (k === i ? { ...x, said: e.target.value } : x)))} className={field} />
                    <button onClick={() => setPron(p => p.filter((_, k) => k !== i))} className="px-2 rounded border border-rose-900 text-rose-300 text-[11px]">✕</button>
                  </div>
                ))}
                <button onClick={() => setPron(p => [...p, { lang: 'Malayalam', written: '', said: '' }])} className="self-start px-2 py-1 rounded border border-slate-700 text-[11px]">＋ Pronunciation</button>
              </>)}
              <p className="text-[10px] text-slate-500">Only v4 and v3 speak Malayalam. The key needs <b>Voices: read</b> and <b>Text to speech</b> permissions (or no restrictions). The voice list in Reports → AI voice is the account&apos;s own voices; a voice-over already made keeps its file, a new one is read by the provider chosen here. ElevenLabs bills characters: the <b>elevenlabs</b> line in AI prices is USD per million characters.</p>
              <h3 className="mt-2 text-[11px] font-bold uppercase tracking-wider text-slate-400">Telegram</h3>
              <p className="text-slate-400">Links arrive through StudioMate&apos;s bot: <b>Analyse and send to SlideBook</b> on its link menu, for anyone with the <b>SlideBook</b> grant. Step the book on air with <b>/sb next</b> and <b>/sb prev</b>.</p>
              <p className="text-slate-400">{botSummary(bot)}</p>
              <button onClick={onBot} className="self-start px-2 py-1 rounded border border-slate-700 text-[11px]">SlideBook&apos;s own bot…</button>
            </section>
            <section className="flex flex-col gap-2">
              <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-400">Critique</h3>
              <div className="flex gap-1">
                <select value={stanceId} onChange={e => setStanceId(e.target.value)} className={field}>
                  {crit.stances.map(x => <option key={x.id} value={x.id}>{x.name}</option>)}
                </select>
                <button onClick={() => { const id = `s${Date.now()}`; setCrit({ ...crit, stances: [...crit.stances, { id, name: 'New stance', standing: '' }] }); setStanceId(id); }} className="px-2 rounded border border-slate-700 text-[11px]">＋</button>
                {crit.stances.length > 1 && <button onClick={() => { const rest = crit.stances.filter(x => x.id !== stanceId); setCrit({ ...crit, stances: rest }); setStanceId(rest[0]!.id); }} className="px-2 rounded border border-rose-900 text-rose-300 text-[11px]">✕</button>}
              </div>
              {stance && (<>
                <input value={stance.name} onChange={e => setStance({ name: e.target.value })} className={field} />
                <textarea value={stance.standing} onChange={e => setStance({ standing: e.target.value })} rows={6} placeholder="Empty = the generic misinformation brief" className={field} />
                <p className="text-[10px] text-slate-500">Write a posture — what is examined and by which standard — not the conclusion you want. A mandate that names its finding gets it back whether or not it is there.</p>
              </>)}
              <label className="flex items-center gap-2">Ridicule <input type="range" min={0} max={1} step={0.05} value={crit.ridicule} onChange={e => setCrit({ ...crit, ridicule: Number(e.target.value) })} className="flex-1" /><span className="w-8 text-right font-mono">{crit.ridicule.toFixed(2)}</span></label>
              <label className="flex items-center gap-2">Temperature <input type="range" min={0} max={1} step={0.05} value={crit.temperature} onChange={e => setCrit({ ...crit, temperature: Number(e.target.value) })} className="flex-1" /><span className="w-8 text-right font-mono">{crit.temperature.toFixed(2)}</span></label>
              <label className="flex items-center gap-2">Max claims <input type="number" min={0} max={40} value={crit.maxResults} onChange={e => setCrit({ ...crit, maxResults: Number(e.target.value) })} className="w-16 bg-[#0d1117] border border-slate-700 rounded px-1" /><span className="text-slate-500">0 = no limit</span></label>
              <label className="flex items-center gap-2">Verdicts in
                <select value={crit.language} onChange={e => setCrit({ ...crit, language: e.target.value })} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5">
                  {LANGS.map(l => <option key={l} value={l}>{l || 'Auto (the video\'s language)'}</option>)}
                </select>
              </label>
              <textarea value={crit.customInstruction} onChange={e => setCrit({ ...crit, customInstruction: e.target.value })} rows={2} placeholder="Extra instruction for every run (optional)" className={field} />
            </section>
            <section className="col-span-2 flex flex-col gap-2">
              <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-400">Privacy — what is pixelated in the source clips</h3>
              <p className="text-slate-400">Faces, phone numbers, social handles, links and e-mail, address lines and PIN codes are pixelated on every blurred clip (on by default for a Facebook or Instagram source; a switch per short). Add brand names or other words below, one per line, to pixelate them wherever they appear on screen.</p>
              <div className="grid grid-cols-2 gap-3">
                <textarea value={blurWords} onChange={e => setBlurWords(e.target.value)} rows={4} placeholder={'NalanFoods\nSamad Elements'} className={field} />
                <label className="flex items-start gap-2"><input type="checkbox" checked={blurAll} onChange={e => setBlurAll(e.target.checked)} className="mt-1" /><span>Pixelate <b>every</b> on-screen text in the source clips (captions, overlays, everything)</span></label>
              </div>
            </section>
            <section className="col-span-2 flex flex-col gap-2">
              <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-400">Usage — my words</h3>
              <p className="text-slate-400">Words you do not use and the words you use instead. The list rides on every prompt that writes Malayalam — Claude&apos;s reports, Gemini&apos;s scripts, titles and descriptions — in every inflected form, and an exact match in what comes back is replaced anyway. Example: never <b>സങ്കീർണതകൾ</b>, write <b>complications</b> (medical).</p>
              <div className="grid grid-cols-[1fr_1fr_1fr_auto] gap-1 text-[10px] text-slate-500"><span>never</span><span>write</span><span>note (optional)</span><span /></div>
              {usage.map((r, i) => (
                <div key={i} className="grid grid-cols-[1fr_1fr_1fr_auto] gap-1 items-center">
                  <input value={r.avoid} placeholder="the word I do not use" onChange={e => setUsage(u => u.map((x, k) => (k === i ? { ...x, avoid: e.target.value } : x)))} className={field} />
                  <input value={r.use} placeholder="the word I use" onChange={e => setUsage(u => u.map((x, k) => (k === i ? { ...x, use: e.target.value } : x)))} className={field} />
                  <input value={r.note} placeholder="when (e.g. medical)" onChange={e => setUsage(u => u.map((x, k) => (k === i ? { ...x, note: e.target.value } : x)))} className={field} />
                  <button onClick={() => setUsage(u => u.filter((_, k) => k !== i))} className="px-2 py-1 rounded border border-rose-900 text-rose-300 text-[11px]">✕</button>
                </div>
              ))}
              <button onClick={() => setUsage(u => [...u, { avoid: '', use: '', note: '' }])} className="self-start px-2 py-1 rounded border border-slate-700 text-[11px]">＋ Word</button>
            </section>
            {rules && (
              <section className="col-span-2 flex flex-col gap-2">
                <div className="flex items-center gap-2">
                  <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-400">House rules — Claude</h3>
                  {rules.text !== rules.default && <button onClick={() => setRules({ ...rules, text: rules.default })} className="ml-auto text-[10px] text-slate-400 hover:text-white">Reset to draft</button>}
                </div>
                <p className="text-slate-400">The standing standard every Claude analysis and answer follows, for every video. Gemini only transcribes; Claude does all the thinking from the text record.</p>
                <textarea value={rules.text} onChange={e => setRules({ ...rules, text: e.target.value })} rows={12} className={`${field} font-mono text-[11px] leading-snug`} />
              </section>
            )}
            {prices && (
              <section className="col-span-2 flex flex-col gap-2">
                <div className="flex items-center gap-2">
                  <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-400">AI prices — USD per million tokens</h3>
                  <button onClick={() => setPrices({ ...prices, prices: { ...prices.prices, ...prices.defaults } })} className="ml-auto text-[10px] text-slate-400 hover:text-slate-200">Reset to defaults</button>
                </div>
                <p className="text-slate-400">What a video cost (the line under each debunk short, the bot&apos;s <b>/cost</b>) is Gemini&apos;s tokens at these rates plus the dollars Claude reports itself. The 3.x rates are placeholders copied from the 2.5 generation: set them from Google&apos;s price list. <b>elevenlabs</b> is per million <i>characters</i> (Text in only).</p>
                <table className="text-[11px] tabular-nums">
                  <thead><tr className="text-slate-500"><th className="text-left font-normal pr-3">Model</th>{prices.keys.map(k => <th key={k} className="text-right font-normal px-1">{PRICE_LABEL[k]}</th>)}</tr></thead>
                  <tbody>
                    {Object.keys(prices.prices).map(m => (
                      <tr key={m}><td className="pr-3 font-mono text-slate-300">{m}</td>
                        {prices.keys.map(k => <td key={k} className="px-1"><input type="number" min={0} step={0.01} value={prices.prices[m][k]} onChange={e => setPrice(m, k, e.target.value)} className={`${field} w-20 text-right`} /></td>)}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
            {prefs && (
              <section className="col-span-2 flex flex-col gap-2">
                <div className="flex items-center gap-2">
                  <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-400">Report preferences — learned</h3>
                  {prefs.text !== prefs.default && <button onClick={() => setPrefs({ ...prefs, text: prefs.default })} className="ml-auto text-[10px] text-slate-400 hover:text-white">Reset</button>}
                </div>
                <p className="text-slate-400">Claude updates this list from every report you request on Telegram, and every report follows it. Edit it freely.</p>
                <textarea value={prefs.text} onChange={e => setPrefs({ ...prefs, text: e.target.value })} rows={8} className={`${field} font-mono text-[11px] leading-snug`} />
              </section>
            )}
          </div>
        )}
        <div className="flex justify-end gap-2 px-4 py-2.5 border-t border-slate-800">
          <button onClick={onClose} className="px-3 py-1 rounded text-xs border border-slate-700 text-slate-300">Close <span className="opacity-50">esc</span></button>
          <button onClick={save} className="px-3 py-1 rounded text-xs font-semibold bg-blue-600 hover:bg-blue-500 text-white">Save</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
