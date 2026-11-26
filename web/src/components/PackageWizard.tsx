import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { attempt, notify } from './Dialog';
import { DescriptionPicker } from './DescriptionPicker';
import { PublishPanel } from './PublishPanel';
import { ThumbEditor } from './ThumbDialog';

// The upload package for one report short: three title choices, then the description with hashtags (#KaippsCafe and
// #NishadKaippally always), saved as a text file beside the video in the report's project folder. Uploading to
// YouTube and Instagram is done by hand from there.

interface Pkg { titles: string[]; title: string; description: string; hashtags: string[]; standard: string[]; lang: string; folder: string; file: string; video: string }

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';

export function PackageWizard({ videoId, planId, runId, itemId }: { videoId: number; planId: number; runId: number; itemId: string }) {
  const base = `/api/videos/${videoId}/plans/${planId}/package`;
  const [pk, setPk] = useState<Pkg | null>(null);
  const [titles, setTitles] = useState<string[]>([]);
  const [title, setTitle] = useState('');
  const [desc, setDesc] = useState('');
  const [tags, setTags] = useState('');
  const [busy, setBusy] = useState<'' | 'titles' | 'desc' | 'save'>('');
  const [dirty, setDirty] = useState(false);
  const [reuse, setReuse] = useState(false);

  const take = (p: Pkg) => {
    setPk(p); setTitles(p.titles); setTitle(p.title); setDesc(p.description); setTags(p.hashtags.join(' ')); setDirty(false);
  };
  useEffect(() => { setPk(null); void api<Pkg>(base).then(take).catch(() => {}); }, [base]);

  const suggest = async () => {
    setBusy('titles');
    const r = await attempt(api<Pkg>(`${base}/titles`, { method: 'POST' }), 'Titles');
    setBusy('');
    if (r) take(r);
  };
  const describe = async () => {
    setBusy('desc');
    if (dirty) await attempt(api<Pkg>(base, { method: 'PUT', json: { title, titles } }), 'Save');
    const r = await attempt(api<Pkg>(`${base}/description`, { method: 'POST', json: { title } }), 'Description');
    setBusy('');
    if (r) take(r);
  };
  const save = async () => {
    setBusy('save');
    const r = await attempt(api<Pkg>(base, { method: 'PUT', json: { title, titles, description: desc, hashtags: tags } }), 'Save');
    setBusy('');
    if (r) { take(r); notify('Saved beside the video in the report folder'); }
  };
  // Typing is saved a moment later (to SlideBook and the .txt beside the video), so nothing is lost on a crash or reload.
  useEffect(() => {
    if (!dirty || busy) return;
    const t = window.setTimeout(() => {
      void api<Pkg>(base, { method: 'PUT', json: { title, titles, description: desc, hashtags: tags } })
        .then(r => { setPk(r); setDirty(false); }).catch(() => {});
    }, 900);
    return () => window.clearTimeout(t);
  }, [dirty, busy, title, titles, desc, tags, base]);

  const copy = (text: string, what: string) => { void navigator.clipboard.writeText(text); notify(`${what} copied`); };
  const reveal = (path: string) => void attempt(api('/api/reveal', { method: 'POST', json: { path } }), 'Show in folder');

  if (!pk) return <p className="p-3 text-[11px] text-slate-500">Loading…</p>;
  const full = `${desc}\n\n${tags}`.trim();
  return (
    <div className="h-full overflow-y-auto p-3 flex flex-col gap-3 text-[12px]">
      <div className="text-[11px] font-bold uppercase tracking-wider text-fuchsia-300">Thumbnail, title & description <span className="font-normal normal-case text-slate-500">· {pk.lang === 'Malayalam' ? 'മലയാളം' : 'English'}</span></div>

      <section className="flex flex-col gap-1.5">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">0 · Thumbnail</span>
        <ThumbEditor key={`${runId}-${itemId}`} runId={runId} itemId={itemId} lang={pk.lang === 'Malayalam' ? 'Malayalam' : 'English'} compact />
        <span className="text-[10px] text-slate-500">A new thumbnail is used when you publish. The one inside the video changes only if the short is remade.</span>
      </section>

      <section className="flex flex-col gap-1.5">
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">1 · Title</span>
          <button className={`${btn} ml-auto border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void suggest()}>
            {busy === 'titles' ? 'Gemini is writing…' : titles.length ? 'Three new titles' : 'Suggest three titles'}
          </button>
        </div>
        {titles.map((t, i) => (
          <label key={i} className={`flex items-start gap-2 rounded border p-1.5 ${t === title ? 'border-amber-500 bg-amber-950/20' : 'border-slate-800'}`}>
            <input type="radio" checked={t === title} onChange={() => { setTitle(t); setDirty(true); }} className="mt-1.5" />
            <input value={t} onChange={e => { const v = e.target.value; setTitles(ts => ts.map((x, k) => (k === i ? v : x))); if (t === title) setTitle(v); setDirty(true); }}
              className="flex-1 bg-transparent text-[12px] text-slate-100 outline-none" />
            <span className={`text-[10px] tabular-nums ${t.length > 70 ? 'text-amber-300' : 'text-slate-600'}`}>{t.length}</span>
          </label>
        ))}
        {!titles.length && <input value={title} onChange={e => { setTitle(e.target.value); setDirty(true); }} placeholder="Or type a title" className={field} />}
      </section>

      <section className="flex flex-col gap-1.5">
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">2 · Description</span>
          <button className={`${btn} border-slate-700 text-slate-300`} disabled={!!busy} onClick={() => setReuse(true)} title="Take the description of a video already on the channel">Reuse…</button>
          <button className={`${btn} ml-auto border-fuchsia-600 text-fuchsia-100`} disabled={!!busy || !title.trim()} onClick={() => void describe()}>
            {busy === 'desc' ? 'Gemini is writing…' : desc ? 'Write again' : 'Write the description'}
          </button>
        </div>
        <textarea value={desc} onChange={e => { setDesc(e.target.value); setDirty(true); }} rows={9} className={field} placeholder="For the chosen title" />
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Hashtags</span>
        <textarea value={tags} onChange={e => { setTags(e.target.value); setDirty(true); }} rows={2} className={field} />
        <span className="text-[10px] text-slate-500">{pk.standard.join(' ')} are always included.</span>
      </section>

      <section className="flex flex-col gap-1.5">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">3 · Save</span>
        <div className="flex flex-wrap gap-1.5">
          <button className={`${btn} border-emerald-600 text-emerald-100 font-semibold`} disabled={!!busy || !title.trim()} onClick={() => void save()}>{busy === 'save' ? 'Saving…' : dirty ? 'Saving…' : pk.file ? 'Saved ✓' : 'Save to the report folder'}</button>
          <button className={`${btn} border-slate-700 text-slate-300`} disabled={!title} onClick={() => copy(title, 'Title')}>Copy title</button>
          <button className={`${btn} border-slate-700 text-slate-300`} disabled={!desc} onClick={() => copy(full, 'Description and hashtags')}>Copy description</button>
          {(pk.file || pk.video) && <button className={`${btn} border-slate-700 text-slate-300`} onClick={() => reveal(pk.file || pk.video)}>Open folder</button>}
        </div>
        {pk.folder && <span className="text-[10px] text-slate-500 break-all" title={pk.folder}>{pk.folder}</span>}
      </section>

      <PublishPanel videoId={videoId} planId={planId} ready={!!title.trim() && !!desc.trim() && !dirty} />
      {reuse && <DescriptionPicker onClose={() => setReuse(false)} onPick={(v, withTags) => {
        setDesc(v.description);
        if (withTags) setTags(t => [...new Set([...t.split(/\s+/).filter(Boolean), ...v.tags.map(x => '#' + x.replace(/\s+/g, ''))])].join(' '));
        setDirty(true);
      }} />}
    </div>
  );
}
