import { useEffect, useState } from 'react';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { api } from '../lib/api';
import { attempt, notify } from './Dialog';
import { useInstagram, usePublish } from './PublishPanel';
import { UploadDialog, type Pkg } from './UploadDialog';
import { Missing, ThumbSet } from './ThumbSet';
import { pickImage } from '../lib/pickImage';

// The last step for a rendered report short. EVERYTHING the upload will carry stays visible here — the thumbnail
// and its prompt, the three titles with the chosen one, the description with the studies, the hashtags — and ONE
// Upload button opens the full-screen dialog to edit it and send it to YouTube (Private) and Instagram (public)
// (BUG-2006, BUG-2010). A dialog may edit what a panel shows; it never hides it.

const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';
interface Thumb { url: string; prompt: string; picks: string[] }

export function PackageWizard({ videoId, planId, runId, itemId }: { videoId: number; planId: number; runId: number; itemId: string }) {
  const base = `/api/videos/${videoId}/plans/${planId}/package`;
  const [pk, setPk] = useState<Pkg | null>(null);
  const [th, setTh] = useState<Thumb | null>(null);
  const [sends, setSends] = useState<{ youtube: string; instagram: string }>({ youtube: '', instagram: '' });
  const [sendsAt, setSendsAt] = useState<{ youtube: number; instagram: number }>({ youtube: 0, instagram: 0 });
  // The Upload wizard stays open across a reload (BUG-2084).
  const [open, setOpenRaw] = useState(() => getUiSetting('videos:wizard') === String(planId));
  const setOpen = (on: boolean) => { setOpenRaw(on); setUiSetting('videos:wizard', on ? String(planId) : ''); };
  const [refreshing, setRefreshing] = useState(false);
  const load = () => {
    void api<Pkg>(base).then(setPk).catch(() => {});
    void api<Thumb>(`/api/runs/${runId}/items/${itemId}/thumb`).then(setTh).catch(() => {});
    void api<{ sends?: { youtube: string; instagram: string }; sendsAt?: { youtube: number; instagram: number } }>(`/api/videos/${videoId}/plans/${planId}/wizard`).then(w => { setSends(w.sends ?? { youtube: '', instagram: '' }); setSendsAt(w.sendsAt ?? { youtube: 0, instagram: 0 }); }).catch(() => {});
  };
  const own = async (aspect: '9:16' | '16:9') => {
    const image = await pickImage();
    if (!image) return;
    if (await attempt(api(`/api/videos/${videoId}/plans/${planId}/thumb-upload`, { method: 'POST', json: { aspect, image } }), 'Thumbnail')) {
      notify(`Your own ${aspect === '16:9' ? 'landscape' : 'vertical'} is the short's picture now.`);
      load();
    }
  };
  useEffect(() => { setPk(null); setTh(null); load(); }, [base]); // eslint-disable-line react-hooks/exhaustive-deps
  const yt = usePublish(videoId, planId, open ? undefined : false);
  const ig = useInstagram(videoId, planId);
  const reveal = (path: string) => void attempt(api('/api/reveal', { method: 'POST', json: { path } }), 'Show in folder');
  const copy = (text: string, what: string) => { void navigator.clipboard.writeText(text); notify(`${what} copied`); };
  const refreshRefs = async () => {
    setRefreshing(true);
    const r = await attempt(api<Pkg>(`/api/videos/${videoId}/plans/${planId}/references`, { method: 'POST' }), 'Studies');
    setRefreshing(false);
    if (r) { setPk(r); notify('Studies and sources re-checked'); }
  };

  if (!pk) return <p className="p-3 text-[11px] text-slate-500">Loading…</p>;
  const lang = pk.lang === 'Malayalam' ? 'മലയാളം' : 'English';
  const sec = 'text-[10px] font-bold uppercase tracking-wider text-slate-400';
  return (
    <div className="h-full overflow-y-auto p-3 flex flex-col gap-3 text-[12px]">
      <div className="flex items-center gap-2">
        <span className="text-[11px] font-bold uppercase tracking-wider text-fuchsia-300">Upload <span className="font-normal normal-case text-slate-500">· {lang}</span></span>
        <button onClick={() => setOpen(true)} className="ml-auto px-4 py-1.5 rounded bg-blue-600 hover:bg-blue-500 text-white text-[12px] font-semibold">
          {yt.done || ig.done ? 'Upload… (edit, update, or the other channel)' : 'Upload…'}
        </button>
      </div>

      <div className="flex flex-col gap-1 rounded border border-slate-800 p-2">
        <span className={`text-[11px] ${yt.done ? 'text-emerald-300' : 'text-slate-400'}`}>▶ {yt.done ? `YouTube: up as ${yt.pub.status || 'private'}${yt.pub.stale ? ' — title or description changed since' : ''}` : yt.busy ? yt.label : 'YouTube: not uploaded'}
          {yt.pub.url && <> · <a href={yt.pub.url} target="_blank" rel="noreferrer" className="underline">{yt.pub.url}</a></>}</span>
        {yt.done && yt.pub.stale && <button disabled={yt.updating} onClick={() => void yt.update()} className={`${btn} self-start border-amber-500 text-amber-100`}>{yt.updating ? 'Updating…' : 'Update on YouTube'}</button>}
        <span className={`text-[11px] ${ig.done ? 'text-pink-200' : 'text-slate-400'}`}>📸 {ig.done ? 'Instagram: up (public)' : ig.busy ? ig.label : 'Instagram: not posted'}
          {ig.ig.permalink && <> · <a href={ig.ig.permalink} target="_blank" rel="noreferrer" className="underline">{ig.ig.permalink}</a></>}</span>
      </div>

      <section className="flex flex-col gap-1.5">
        <span className={sec}>Thumbnails</span>
        <div className="flex gap-2 items-start">
          {/* The set as it goes up (BUG-2061): the landscape (YouTube) over the vertical (the Reel's cover). */}
          <div className="w-[38%] min-w-[110px] max-w-[200px] shrink-0">
            {/* Double-click a shape for your own picture from this machine (BUG-2068). */}
            <ThumbSet
              wide={<div onDoubleClick={() => void own('16:9')} title="YouTube — double-click to use your own picture" className="cursor-pointer">
                {sends.youtube ? <img src={`${sends.youtube}?v=${sendsAt.youtube}`} alt="" className="w-full aspect-video object-cover rounded border border-slate-700" /> : <Missing aspect="16:9" text="double-click to add" />}</div>}
              tall={<div onDoubleClick={() => void own('9:16')} title="Instagram cover — double-click to use your own picture" className="cursor-pointer">
                {sends.instagram ? <img src={`${sends.instagram}?v=${sendsAt.instagram}`} alt="" className="w-full aspect-[9/16] object-cover rounded border border-slate-700" /> : <Missing aspect="9:16" text="double-click to add" />}</div>} />
          </div>
          <div className="flex-1 min-w-0">
            <span className="text-[10px] text-slate-500">Prompt</span>
            <p className="whitespace-pre-wrap text-[11px] text-slate-300 max-h-[170px] overflow-y-auto">{th?.prompt || 'No prompt yet — the Upload dialog writes one.'}</p>
          </div>
        </div>
      </section>

      <section className="flex flex-col gap-1">
        <span className={sec}>Title</span>
        {(pk.titles.length ? pk.titles : [pk.title]).filter(Boolean).map((t, i) => (
          <div key={i} className={`rounded border px-2 py-1 ${t === pk.title ? 'border-amber-500 bg-amber-950/20 text-slate-100' : 'border-slate-800 text-slate-400'}`}>
            {t === pk.title ? '● ' : '○ '}{t} <span className="text-[10px] tabular-nums text-slate-600">{t.length}</span>
          </div>
        ))}
        {!pk.title && <span className="text-slate-500">No title yet — the Upload dialog writes three.</span>}
      </section>

      <section className="flex flex-col gap-1">
        <div className="flex items-center gap-2">
          <span className={sec}>Description</span>
          <button disabled={refreshing} onClick={() => void refreshRefs()} className={`${btn} ml-auto border-slate-700 text-slate-300`} title="Re-check the studies and named sources the narration quotes and rewrite that block">{refreshing ? 'Checking…' : 'Re-check studies'}</button>
        </div>
        <p className="whitespace-pre-wrap text-[11px] text-slate-300 rounded border border-slate-800 p-2 max-h-[320px] overflow-y-auto">{pk.description || 'No description yet — the Upload dialog writes it.'}</p>
      </section>

      <section className="flex flex-col gap-1">
        <span className={sec}>Hashtags</span>
        <p className="text-[11px] text-slate-300">{pk.hashtags.join(' ')}</p>
      </section>

      <div className="flex flex-wrap gap-1.5">
        <button className={`${btn} border-slate-700 text-slate-300`} disabled={!pk.title} onClick={() => copy(pk.title, 'Title')}>Copy title</button>
        <button className={`${btn} border-slate-700 text-slate-300`} disabled={!pk.description} onClick={() => copy(`${pk.description}\n\n${pk.hashtags.join(' ')}`.trim(), 'Description and hashtags')}>Copy description</button>
        {th?.prompt && <button className={`${btn} border-slate-700 text-slate-300`} onClick={() => copy(th.prompt, 'Thumbnail prompt')}>Copy prompt</button>}
        {(pk.file || pk.video) && <button className={`${btn} border-slate-700 text-slate-300`} onClick={() => reveal(pk.file || pk.video)}>Open folder</button>}
      </div>
      {pk.folder && <span className="text-[10px] text-slate-500 break-all" title={pk.folder}>{pk.folder}</span>}
      {open && <UploadDialog videoId={videoId} planId={planId} runId={runId} itemId={itemId} onClose={() => { setOpen(false); load(); }} />}
    </div>
  );
}
