import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Dialog, attempt, notify } from './Dialog';
import { DescriptionPicker } from './DescriptionPicker';
import { useInstagram, usePublish } from './PublishPanel';
import { ThumbEditor } from './ThumbDialog';
import { YoutubeSignIn, needsSignIn } from './YoutubeSignIn';

// The one Upload dialog for a report short (BUG-2006): thumbnail, title, description, hashtags and the channels, and
// ONE button that delivers the same package to YouTube (always Private — Nishad, 2026-11-28) and Instagram Reels
// (public at once: the one exception, 2026-11-30). Typing is autosaved into the package like the old wizard did.

export interface Pkg { titles: string[]; title: string; description: string; hashtags: string[]; standard: string[]; lang: string; folder: string; file: string; video: string }

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';

export function UploadDialog({ videoId, planId, runId, itemId, onClose }: { videoId: number; planId: number; runId: number; itemId: string; onClose: () => void }) {
  const base = `/api/videos/${videoId}/plans/${planId}/package`;
  const [pk, setPk] = useState<Pkg | null>(null);
  const [titles, setTitles] = useState<string[]>([]);
  const [title, setTitle] = useState('');
  const [desc, setDesc] = useState('');
  const [tags, setTags] = useState('');
  const [busy, setBusy] = useState<'' | 'titles' | 'desc' | 'save'>('');
  const [dirty, setDirty] = useState(false);
  const [reuse, setReuse] = useState(false);
  const [toYt, setToYt] = useState(true);
  const [toIg, setToIg] = useState(true);
  const [thumbBusy, setThumbBusy] = useState(false);

  const take = (p: Pkg) => { setPk(p); setTitles(p.titles); setTitle(p.title); setDesc(p.description); setTags(p.hashtags.join(' ')); setDirty(false); };
  useEffect(() => { void api<Pkg>(base).then(take).catch(() => {}); }, [base]);

  const savePkg = () => api<Pkg>(base, { method: 'PUT', json: { title, titles, description: desc, hashtags: tags } });
  useEffect(() => {
    if (!dirty || busy) return;
    const t = window.setTimeout(() => { void savePkg().then(r => { setPk(r); setDirty(false); }).catch(() => {}); }, 900);
    return () => window.clearTimeout(t);
  }, [dirty, busy, title, titles, desc, tags]); // eslint-disable-line react-hooks/exhaustive-deps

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

  const yt = usePublish(videoId, planId, dirty);
  const ig = useInstagram(videoId, planId);
  const running = yt.busy || ig.busy || busy !== '';
  const [sending, setSending] = useState(false);

  // The one click: save what is typed, then every channel ticked, side by side.
  const go = async () => {
    if (!title.trim()) { notify('Choose a title first', 'error'); return; }
    if (!toYt && !toIg) { notify('Tick at least one channel', 'error'); return; }
    setSending(true);
    const saved = await attempt(savePkg(), 'Save');
    if (saved) {
      take(saved);
      await Promise.all([
        toYt ? (yt.done ? (yt.pub.stale ? yt.update() : Promise.resolve()) : yt.start()) : Promise.resolve(),
        toIg && !ig.done ? ig.postNow() : Promise.resolve(),
      ]);
    }
    setSending(false);
  };

  const ytLabel = yt.done ? (yt.pub.stale ? 'YouTube: title or description changed — will be updated' : 'YouTube: already up, nothing to send') : yt.label;
  const igLabel = ig.done ? 'Instagram: already up' : ig.label;
  const lang = pk?.lang === 'Malayalam' ? 'Malayalam' : 'English';

  return (
    <Dialog title="Upload" onClose={onClose} onAccept={running || sending ? undefined : () => void go()}
      acceptLabel={sending ? 'Sending…' : `Upload to ${[toYt && 'YouTube', toIg && 'Instagram'].filter(Boolean).join(' + ') || '…'}`}
      width="w-[96vw] h-[92vh]">
      {!pk ? <p className="text-slate-500">Loading…</p> : (
        <div className="grid grid-cols-[420px_1fr] gap-5 text-[12px]">
          <section className="flex flex-col gap-1.5 min-w-0">
            <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Thumbnail</span>
            <ThumbEditor key={`${runId}-${itemId}`} runId={runId} itemId={itemId} lang={lang} onState={s => setThumbBusy(s.busy)} />
            <span className="text-[10px] text-slate-500">Used on YouTube. The one inside the video changes only if the short is remade.</span>
          </section>

          <section className="flex flex-col gap-2 min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Title</span>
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
            <input value={title} onChange={e => { setTitle(e.target.value); setDirty(true); }} placeholder="Or type a title" className={field} />

            <div className="flex items-center gap-2 mt-1">
              <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Description</span>
              <button className={`${btn} border-slate-700 text-slate-300`} disabled={!!busy} onClick={() => setReuse(true)}>Reuse…</button>
              <button className={`${btn} ml-auto border-fuchsia-600 text-fuchsia-100`} disabled={!!busy || !title.trim()} onClick={() => void describe()}>
                {busy === 'desc' ? 'Gemini is writing…' : desc ? 'Write again' : 'Write the description'}
              </button>
            </div>
            <textarea value={desc} onChange={e => { setDesc(e.target.value); setDirty(true); }} rows={8} className={field} placeholder="For the chosen title" />
            <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Hashtags</span>
            <textarea value={tags} onChange={e => { setTags(e.target.value); setDirty(true); }} rows={2} className={field} />
            <span className="text-[10px] text-slate-500">{pk.standard.join(' ')} are always included.</span>

            <span className="mt-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">Channels</span>
            <label className="flex items-center gap-2"><input type="checkbox" checked={toYt} onChange={e => setToYt(e.target.checked)} disabled={yt.done && !yt.pub.stale} />
              <span>YouTube — <b>Private</b> (always; you make it public on YouTube yourself)</span></label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={toIg} onChange={e => setToIg(e.target.checked)} disabled={ig.done} />
              <span>Instagram Reels — <b className="text-pink-300">Public the moment it is processed</b> (Instagram has no private state)</span></label>

            <div className="mt-1 flex flex-col gap-1 rounded border border-slate-800 p-2">
              <span className={`text-[11px] ${yt.done ? 'text-emerald-300' : 'text-slate-300'}`}>▶ {ytLabel}{yt.pub.url && <> · <a href={yt.pub.url} target="_blank" rel="noreferrer" className="underline">{yt.pub.url}</a></>}</span>
              {yt.error && (needsSignIn(yt.error) ? <YoutubeSignIn error={yt.error} retry={async () => { try { await api('/api/youtube/videos'); return true; } catch { return false; } }} auto onSignedIn={() => void (yt.done ? yt.update() : yt.start())} />
                : <span className="text-[11px] text-rose-300">{yt.error}</span>)}
              {yt.pub.state === 'failed' && <span className="text-[11px] text-rose-300">{yt.pub.error}</span>}
              <span className={`text-[11px] ${ig.done ? 'text-pink-200' : 'text-slate-300'}`}>📸 {igLabel}{ig.ig.permalink && <> · <a href={ig.ig.permalink} target="_blank" rel="noreferrer" className="underline">{ig.ig.permalink}</a></>}</span>
              {ig.error && <span className="text-[11px] text-rose-300">{ig.error}</span>}
              {ig.ig.state === 'failed' && <span className="text-[11px] text-rose-300">{ig.ig.error}</span>}
              {thumbBusy && <span className="text-[11px] text-amber-300">The thumbnail is still being drawn — wait for it before uploading.</span>}
            </div>
          </section>
        </div>
      )}
      {reuse && <DescriptionPicker onClose={() => setReuse(false)} onPick={(v, withTags) => {
        setDesc(v.description);
        if (withTags) setTags(t => [...new Set([...t.split(/\s+/).filter(Boolean), ...v.tags.map(x => '#' + x.replace(/\s+/g, ''))])].join(' '));
        setDirty(true);
      }} />}
    </Dialog>
  );
}
