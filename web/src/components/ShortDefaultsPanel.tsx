import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../lib/api';
import { useVideos } from '../lib/videos';
import { Dialog, attempt, notify } from './Dialog';
import { RenderQueue } from './RenderQueue';
import { FramingDialog } from './FramingDialog';
import { Est } from './AiCost';

// The Reports tab's right panel: what every report short is made with (outro, background score, AI voice, look),
// the selected point's script and voice-over, and the queue of report shorts being made.

export interface ShortDefaults {
  outro: string; music: string; musicGain: number; duck: boolean; musicUnderOutro: boolean;
  voice: string; voiceMl: string; pace: string; tone: string; padBefore: number; padAfter: number;
  subSize: number; subY: number; highlight: string; badgeSize?: number; scoreDing?: string; scoreDingDb?: number; cardHead?: number; cardBody?: number; track: boolean; fullRes: boolean; watermark: boolean; stripMusic?: boolean;
}
interface Asset { id: string; name: string; path: string; exists: boolean }
/** A voice of the current provider (Settings → Voice): Gemini's id is its name; ElevenLabs' is the account's voice id. */
interface Voice { id: string; name: string; labels: string; premade?: boolean }
interface Assets { outros: Asset[]; music: Asset[] }
interface LibFile { name: string; path: string; added: boolean }
interface Item { id: string; tag: string; headline: string; t: string }
interface Script { heading: string; body: string; edited?: boolean; lang?: string; untranslated?: boolean }
export type ShortLang = 'English' | 'Malayalam';
type Kind = 'outros' | 'music';

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[11px] text-slate-100';
const btn = 'px-2 py-1 rounded border border-slate-700 text-[11px] text-slate-300 hover:border-slate-500 disabled:opacity-40';
const ADD = '__add__';

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="p-2 border-b border-slate-800 flex flex-col gap-1.5">
      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{title}</span>
      {children}
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="flex items-center gap-2 text-[11px] text-slate-400"><span className="w-20 shrink-0">{label}</span>{children}</label>;
}

export function ShortDefaultsPanel({ runId, itemId, lang, onLang, onPreview, onMake, locked }: {
  runId: number | null; itemId: string | null; lang: ShortLang; onLang: (l: ShortLang) => void; onPreview: (url: string) => void;
  /** Opens the thumbnail dialog, which queues the short when it is done. */
  onMake: (itemId: string, lang: ShortLang, force: boolean) => void;
  /** Points are being collected into one short at the bottom of the report: single-point making is off. */
  locked?: boolean;
}) {
  const videos = useVideos();
  const [d, setD] = useState<ShortDefaults | null>(null);
  const [assets, setAssets] = useState<Assets>({ outros: [], music: [] });
  const [voices, setVoices] = useState<Voice[]>([]);
  const [provider, setProvider] = useState('gemini');
  const [paces, setPaces] = useState<string[]>([]);
  const [items, setItems] = useState<Item[]>([]);
  const [script, setScript] = useState<Script | null>(null);
  const [dirty, setDirty] = useState(false);
  const [voicing, setVoicing] = useState(false);
  const [translating, setTranslating] = useState(false);
  const [voiceUrl, setVoiceUrl] = useState('');
  const [tag, setTag] = useState('');
  const [adding, setAdding] = useState<Kind | null>(null);
  const [framing, setFraming] = useState(false);
  const audio = useRef<HTMLAudioElement>(null);
  const saveTimer = useRef<number>();

  useEffect(() => {
    void attempt(api<{ defaults: ShortDefaults; assets: Assets; voices: Voice[]; paces: string[]; provider: string }>('/api/short-defaults'), 'Short defaults')
      .then(r => { if (r) { setD(r.defaults); setAssets(r.assets); setVoices(r.voices); setPaces(r.paces); setProvider(r.provider); } });
  }, []);
  useEffect(() => {
    setItems([]); setTag('');
    if (runId) void api<Item[]>(`/api/runs/${runId}/items`).then(setItems).catch(() => {});
  }, [runId]);
  useEffect(() => {
    setScript(null); setDirty(false); setVoiceUrl('');
    if (runId && itemId) void api<Script>(`/api/runs/${runId}/items/${itemId}/script?lang=${lang}`).then(setScript).catch(() => {});
  }, [runId, itemId, lang]);

  const translate = async () => {
    if (!runId || !itemId) return;
    setTranslating(true);
    const r = await attempt(api<Script>(`/api/runs/${runId}/items/${itemId}/script?lang=${lang}&make=1`), 'Translate');
    setTranslating(false);
    if (r) setScript(r);
  };

  const patch = (p: Partial<ShortDefaults>) => {
    if (!d) return;
    const next = { ...d, ...p };
    setD(next);
    clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(() => void attempt(api('/api/short-defaults', { method: 'PUT', json: next }), 'Save defaults'), 400);
  };

  const tags = useMemo(() => [...new Set(items.filter(i => i.t && i.tag).map(i => i.tag.toUpperCase()))], [items]);
  const item = items.find(i => i.id === itemId) ?? null;

  const saveScript = async () => {
    if (!runId || !itemId || !script) return;
    const r = await attempt(api<Script>(`/api/runs/${runId}/items/${itemId}/script`, { method: 'PUT', json: { ...script, lang } }), 'Save script');
    if (r) { setScript(r); setDirty(false); setVoiceUrl(''); }
  };

  // A script being edited is saved a moment after typing stops, so a reload or a crash never loses it.
  useEffect(() => {
    if (!dirty || !runId || !itemId || !script) return;
    const t = window.setTimeout(() => {
      void api<Script>(`/api/runs/${runId}/items/${itemId}/script`, { method: 'PUT', json: { ...script, lang } })
        .then(() => { setDirty(false); setVoiceUrl(''); }).catch(() => {});
    }, 900);
    return () => window.clearTimeout(t);
  }, [dirty, script, runId, itemId, lang]);

  const playVoice = async () => {
    if (!runId || !itemId) return;
    if (dirty) await saveScript();
    setVoicing(true);
    const r = await attempt(api<{ url: string; heading: string; body: string }>(`/api/runs/${runId}/items/${itemId}/voice`, { method: 'POST', json: { lang } }), 'Voice-over');
    setVoicing(false);
    if (!r) return;
    setScript(s => (s && !dirty ? { ...s, heading: r.heading, body: r.body, untranslated: false } : s));
    setVoiceUrl(r.url);
    requestAnimationFrame(() => void audio.current?.play());
  };

  const make = async (force: boolean) => {
    if (!runId || !itemId) return;
    if (dirty) await saveScript();
    onMake(itemId, lang, force);
  };

  const makeAll = async () => {
    if (!runId) return;
    const r = await attempt(api<{ made: boolean }[]>(`/api/runs/${runId}/shorts`, { method: 'POST', json: { tag, lang } }), 'Make shorts');
    if (r) { notify(`${r.filter(x => x.made).length} queued, ${r.filter(x => !x.made).length} already made`); refreshReport(); }
  };

  const refreshReport = () => document.querySelectorAll('iframe').forEach(f => f.contentWindow?.postMessage({ type: 'slidebook-report-refresh' }, '*'));

  const removeAsset = async (kind: Kind, id: string) => {
    const r = await attempt(api<{ assets: Assets }>(`/api/short-assets/${kind}/${id}`, { method: 'DELETE' }), 'Remove');
    if (r) setAssets(r.assets);
  };

  const pick = (kind: Kind, value: string) => {
    if (value === ADD) { setAdding(kind); return; }
    patch(kind === 'outros' ? { outro: value } : { music: value });
  };

  const outro = assets.outros.find(a => a.id === d?.outro);
  const music = assets.music.find(a => a.id === d?.music);

  return (
    <div className="h-full flex flex-col min-h-0 bg-[#0b0d12] text-slate-200 overflow-y-auto">
      <div className="px-2 py-1.5 border-b border-slate-800 text-[11px] font-bold uppercase tracking-wider text-fuchsia-300">Report shorts</div>

      <Section title="Language">
        <div className="flex rounded border border-slate-700 overflow-hidden text-[11px]">
          {(['English', 'Malayalam'] as const).map(l => (
            <button key={l} onClick={() => onLang(l)} className={`flex-1 py-1 ${lang === l ? 'bg-fuchsia-700/60 text-white' : 'text-slate-400 hover:text-slate-200'}`}>{l === 'Malayalam' ? 'മലയാളം' : 'English'}</button>
          ))}
        </div>
        <span className="text-[10px] text-slate-500">The card and the voice-over are made in this language. A point from a report in the other language is translated once by Gemini, and you can edit it.</span>
      </Section>

      <Section title="Selected point">
        {!runId ? <p className="text-[11px] text-slate-500">Pick a report.</p>
          : !itemId ? <p className="text-[11px] text-slate-500">Click a point in the report to edit what is shown and read for it.</p>
          : <>
            {item && <div className="text-[11px] text-slate-300 line-clamp-2"><span className="px-1 mr-1 rounded bg-fuchsia-900/60 text-[9px] text-fuchsia-100">{item.tag || 'point'}</span>{item.headline}</div>}
            {script?.untranslated && <button className={`${btn} border-sky-700 text-sky-200`} disabled={translating} onClick={() => void translate()}>{translating ? 'Translating…' : `Translate into ${lang === 'Malayalam' ? 'മലയാളം' : 'English'}`}</button>}
            {script && !script.untranslated && <>
              <input value={script.heading} onChange={e => { setScript({ ...script, heading: e.target.value }); setDirty(true); }} className={`${field} font-semibold`} placeholder="Heading (bold)" />
              <textarea value={script.body} onChange={e => { setScript({ ...script, body: e.target.value }); setDirty(true); }} rows={6} className={field} placeholder="Body (read aloud, scrolls under the heading)" />
              <span className="text-[10px] text-slate-500">{script.body.split(/\s+/).filter(Boolean).length} words{script.edited ? ' · edited' : ''}{script.body.split(/\s+/).length > 85 && !script.edited ? ' · will be condensed to ~75' : ''}</span>
            </>}
            <div className="flex flex-wrap gap-1">
              <button className={btn} disabled={!dirty} onClick={() => void saveScript()}>Save script</button>
              <button className={`${btn} border-sky-700 text-sky-200`} disabled={voicing} onClick={() => void playVoice()}>{voicing ? 'Making the voice…' : '▶ Play voice-over'}</button>
              <Est parts={[['voice', 1]]} note="Nothing when the text is unchanged: the voice file is reused." />
              <button className={`${btn} border-fuchsia-600 text-fuchsia-100`} disabled={locked} onClick={() => void make(false)}>Draft a {lang === 'Malayalam' ? 'മലയാളം' : 'English'} video</button>
              <button className={btn} disabled={locked} title="Make this point's draft again — its render, if any, is deleted (asks first)" onClick={() => void make(true)}>Start over</button>
              <button className={btn} disabled={locked} title="Pick the face the 9:16 crop follows, instead of whoever is talking" onClick={() => setFraming(true)}>Who to follow…</button>
            </div>
            {framing && runId && <FramingDialog runId={runId} itemId={itemId} lang={lang} onClose={() => setFraming(false)} onMake={onMake} />}
            {voiceUrl && <audio ref={audio} src={voiceUrl} controls className="w-full h-8" />}
          </>}
      </Section>

      {runId && tags.length > 0 && (
        <Section title="Draft many">
          <div className="flex gap-1">
            <select value={tag} onChange={e => setTag(e.target.value)} className={field}>
              <option value="">Every timed point</option>
              {tags.map(t => <option key={t} value={t}>All {t}</option>)}
            </select>
            <button className={`${btn} shrink-0 border-fuchsia-600 text-fuchsia-100`} disabled={locked} onClick={() => void makeAll()}>Draft every point</button>
          </div>
        </Section>
      )}

      {d && <>
        <Section title="Outro">
          <div className="flex gap-1">
            <select value={d.outro} onChange={e => pick('outros', e.target.value)} className={field}>
              <option value="">None</option>
              {assets.outros.map(a => <option key={a.id} value={a.id} disabled={!a.exists}>{a.name}{a.exists ? '' : ' (missing)'}</option>)}
              <option value={ADD}>Add outro…</option>
            </select>
            {outro && <button className={btn} title="Take off this list (the file stays)" onClick={() => void removeAsset('outros', outro.id)}>✕</button>}
          </div>
          {outro?.exists && <video key={outro.id} src={`/api/short-assets/file/outros/${outro.id}`} controls preload="metadata" className="w-full rounded bg-black max-h-40" />}
        </Section>

        <Section title="Background score">
          <div className="flex gap-1">
            <select value={d.music} onChange={e => pick('music', e.target.value)} className={field}>
              <option value="">None</option>
              {assets.music.map(a => <option key={a.id} value={a.id} disabled={!a.exists}>{a.name}{a.exists ? '' : ' (missing)'}</option>)}
              <option value={ADD}>Add music…</option>
            </select>
            {music && <button className={btn} title="Take off this list (the file stays)" onClick={() => void removeAsset('music', music.id)}>✕</button>}
          </div>
          {music?.exists && <audio key={music.id} src={`/api/short-assets/file/music/${music.id}`} controls preload="none" className="w-full h-8" />}
          <Row label={`Volume ${d.musicGain} dB`}><input type="range" min={-40} max={0} value={d.musicGain} onChange={e => patch({ musicGain: Number(e.target.value) })} className="flex-1" /></Row>
          <label className="flex items-center gap-2 text-[11px] text-slate-400"><input type="checkbox" checked={d.duck} onChange={e => patch({ duck: e.target.checked })} />Duck under speech and voice</label>
          <label className="flex items-center gap-2 text-[11px] text-slate-400"><input type="checkbox" checked={d.musicUnderOutro} onChange={e => patch({ musicUnderOutro: e.target.checked })} />Keep playing under the outro</label>
        </Section>

        <Section title={provider === 'elevenlabs' ? 'AI voice — ElevenLabs' : 'AI voice — Gemini'}>
          <Row label="Voice">
            <select value={d.voice} onChange={e => patch({ voice: e.target.value })} className={field}>
              {!voices.some(v => v.id === d.voice) && <option value={d.voice}>{voices.length ? `${d.voice} (not in this account — the first voice is used)` : d.voice}</option>}
              {voices.map(v => <option key={v.id} value={v.id} title={v.labels}>{v.name}{v.labels ? ` — ${v.labels}` : ''}</option>)}
            </select>
          </Row>
          {voices.some(v => v.premade) && <p className="text-[10px] text-slate-500">ElevenLabs&apos; standard voices: the key cannot read the account&apos;s own list (give it the <b>Voices: read</b> permission in ElevenLabs → API keys to see those).</p>}
          <Row label="മലയാളം">
            <select value={d.voiceMl || ''} onChange={e => patch({ voiceMl: e.target.value })} className={field} title="The voice for a Malayalam voice-over; English keeps the voice above">
              <option value="">Same voice</option>
              {d.voiceMl && !voices.some(v => v.id === d.voiceMl) && <option value={d.voiceMl}>{d.voiceMl} (not in this account yet — the voice above is used)</option>}
              {voices.map(v => <option key={v.id} value={v.id} title={v.labels}>{v.name}{v.labels ? ` — ${v.labels}` : ''}</option>)}
            </select>
          </Row>
          <Row label="Tone">
            <select value={d.tone || 'plain'} onChange={e => patch({ tone: e.target.value })} className={field} title="How ElevenLabs v3/v4 delivers the script (an audio tag it acts, not reads). Gemini ignores it.">
              {['angry sarcastic', 'sarcastic', 'mocking', 'deadpan', 'angry', 'plain'].map(t => <option key={t} value={t}>{t}</option>)}
            </select>
          </Row>
          <Row label="Pace"><select value={d.pace} onChange={e => patch({ pace: e.target.value })} className={field}>{paces.map(v => <option key={v}>{v}</option>)}</select></Row>
        </Section>

        <Section title="Look">
          <Row label={`Before ${d.padBefore}s`}><input type="range" min={0} max={6} step={0.5} value={d.padBefore} onChange={e => patch({ padBefore: Number(e.target.value) })} className="flex-1" /></Row>
          <Row label={`After ${d.padAfter}s`}><input type="range" min={0} max={6} step={0.5} value={d.padAfter} onChange={e => patch({ padAfter: Number(e.target.value) })} className="flex-1" /></Row>
          <Row label={`Subs ${d.subSize}px`}><input type="range" min={40} max={90} value={d.subSize} onChange={e => patch({ subSize: Number(e.target.value) })} className="flex-1" /></Row>
          <Row label={`Subs at ${Math.round(d.subY * 100)}%`}><input type="range" min={0.55} max={0.92} step={0.01} value={d.subY} onChange={e => patch({ subY: Number(e.target.value) })} className="flex-1" /></Row>
          <Row label="Highlight"><input type="color" value={d.highlight} onChange={e => patch({ highlight: e.target.value })} className="h-6 w-10 bg-transparent" /></Row>
          <label className="flex items-center gap-2 text-[11px] text-slate-400"><input type="checkbox" checked={d.track} onChange={e => patch({ track: e.target.checked })} />Keep the speaker in the middle (face tracking)</label>
          <label className="flex items-center gap-2 text-[11px] text-slate-400"><input type="checkbox" checked={d.fullRes} onChange={e => patch({ fullRes: e.target.checked })} />Render from the full-resolution source</label>
          <label className="flex items-center gap-2 text-[11px] text-slate-400" title="Demucs keeps the voice and drops the music under it; about real time per clip"><input type="checkbox" checked={d.stripMusic !== false} onChange={e => patch({ stripMusic: e.target.checked })} />Remove the original's background music from the clips</label>
          <label className="flex items-center gap-2 text-[11px] text-slate-400"><input type="checkbox" checked={d.watermark ?? true} onChange={e => patch({ watermark: e.target.checked })} />Kaipps Cafe logo as a 20% watermark</label>
        </Section>
      </>}

      <div className="min-h-[220px] flex-1">
        <RenderQueue videos={videos} openId={null} reportOnly onOpen={(vid, pid) => {
          const url = videos.find(v => v.id === vid)?.plans.find(p => p.id === pid)?.renders[0]?.url;
          if (url) onPreview(url); else notify('Not rendered yet');
        }} />
      </div>
      {adding && <AddAssetDialog kind={adding} onClose={() => setAdding(null)} onAdded={(a, added) => {
        setAssets(a);
        patch(adding === 'outros' ? { outro: added.id } : { music: added.id });
        setAdding(null);
      }} />}
    </div>
  );
}

function AddAssetDialog({ kind, onClose, onAdded }: { kind: Kind; onClose: () => void; onAdded: (a: Assets, added: Asset) => void }) {
  const [files, setFiles] = useState<LibFile[]>([]);
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { void api<LibFile[]>(`/api/short-assets/library?kind=${kind}`).then(setFiles).catch(() => {}); }, [kind]);
  const shown = files.filter(f => !q || f.name.toLowerCase().includes(q.toLowerCase()));

  const add = async (path: string) => {
    const r = await attempt(api<{ assets: Assets; added: Asset }>('/api/short-assets', { method: 'POST', json: { kind, path } }), 'Add');
    if (r) onAdded(r.assets, r.added);
  };
  const upload = async (f: File) => {
    setBusy(true);
    const body = new FormData();
    body.append('file', f, f.name);
    const r = await attempt(api<{ assets: Assets; added: Asset }>(`/api/short-assets/upload?kind=${kind}`, { method: 'POST', body }), 'Upload');
    setBusy(false);
    if (r) onAdded(r.assets, r.added);
  };

  return (
    <Dialog title={kind === 'music' ? 'Add background music' : 'Add an outro'} onClose={onClose} width="w-[520px]">
      <div className="flex flex-col gap-2"
        onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f) void upload(f); }}>
        <div className="relative">
          <input autoFocus value={q} onChange={e => setQ(e.target.value)} placeholder={kind === 'music' ? 'Search StudioMate\'s music' : 'Search the outro library'} className={field} />
          {q && <button onClick={() => setQ('')} className="absolute right-1.5 top-1 text-[11px] text-slate-500 hover:text-white">✕</button>}
        </div>
        <div className="max-h-72 overflow-auto rounded border border-slate-800">
          {shown.map(f => (
            <button key={f.path} disabled={f.added} onClick={() => void add(f.path)} title={f.path}
              className="w-full text-left px-2 py-1 text-[12px] border-b border-slate-900 hover:bg-slate-800 disabled:opacity-40 disabled:hover:bg-transparent">
              {f.name}{f.added && <span className="ml-2 text-[10px] text-slate-500">on the list</span>}
            </button>
          ))}
          {!shown.length && <p className="p-2 text-[11px] text-slate-500">Nothing matches.</p>}
        </div>
        <div className="flex items-center gap-2 rounded border border-dashed border-slate-600 p-2 text-[11px] text-slate-400">
          <span className="flex-1">{busy ? 'Copying…' : `Or drop a ${kind === 'music' ? 'music' : 'video'} file here${kind === 'music' ? ' (it is copied into StudioMate\'s music folder)' : ''}.`}</span>
          <button className={btn} disabled={busy} onClick={() => input.current?.click()}>Browse…</button>
          <input ref={input} type="file" accept={kind === 'music' ? 'audio/*' : 'video/*'} className="hidden" onChange={e => { const f = e.target.files?.[0]; if (f) void upload(f); }} />
        </div>
      </div>
    </Dialog>
  );
}
