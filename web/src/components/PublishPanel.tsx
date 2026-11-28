import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { notify } from './Dialog';
import { YoutubeSignIn, needsSignIn } from './YoutubeSignIn';

// The last step for a report short: upload it to YouTube with its title, description, hashtags and thumbnail.
// Always Private (Nishad, 2026-11-28): it is made public on YouTube by hand. Whether this panel is open is remembered.

export interface Pub { uploadId?: string; state?: string; progress?: number; videoId?: string; error?: string; status?: string; url?: string }

/** A short's YouTube upload, followed while it runs. `start` uploads it as Private (a missing title or description is written first). */
export function usePublish(videoId: number, planId: number) {
  const base = `/api/videos/${videoId}/plans/${planId}/publish`;
  const [pub, setPub] = useState<Pub>({});
  const [error, setError] = useState('');
  useEffect(() => { setPub({}); void api<Pub>(base).then(setPub).catch(() => {}); }, [base]);
  useEffect(() => {
    if (!pub.uploadId || !['uploading', 'verifying'].includes(pub.state || '')) return;
    const t = window.setInterval(() => void api<Pub>(base).then(setPub).catch(() => {}), 2000);
    return () => window.clearInterval(t);
  }, [pub.uploadId, pub.state, base]);
  const [writing, setWriting] = useState(false);
  const start = async () => {
    setWriting(true);
    try {
      const r = await api<Pub>(`${base}-private`, { method: 'POST' });
      setError(''); setPub(r); notify('Uploading to YouTube as Private');
    } catch (e) { setError(String((e as Error).message || e)); }
    setWriting(false);
  };
  const busy = writing || ['uploading', 'verifying'].includes(pub.state || '');
  const label = writing && !pub.uploadId ? 'Writing the title…' : pub.state === 'verifying' ? 'Checking on YouTube…'
    : busy ? `Uploading… ${Math.round((pub.progress ?? 0) * 100)}%` : pub.state === 'done' && pub.videoId ? 'On YouTube ✓' : 'Upload to YouTube (private)';
  return { pub, error, start, busy, label, done: pub.state === 'done' && !!pub.videoId };
}

export function PublishPanel({ videoId, planId, saving }: { videoId: number; planId: number; saving?: boolean }) {
  const [open, setOpen] = useState(() => getUiSetting('publish:open') !== '0');
  useEffect(() => { setUiSetting('publish:open', open ? '1' : '0'); }, [open]);
  const { pub, error, start, busy, label, done } = usePublish(videoId, planId);
  const signedIn = async () => { try { await api('/api/youtube/videos'); return true; } catch { return false; } };

  return (
    <section className="border-t border-slate-800 pt-2 flex flex-col gap-1.5">
      <button onClick={() => setOpen(o => !o)} className="flex items-center gap-2 text-left">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">4 · Upload to YouTube</span>
        <span className="ml-auto text-[11px] text-slate-500">{open ? '▾' : '▸'}</span>
      </button>
      {open && <>
        <span className="text-[10px] text-slate-500">Uploaded as Private, with the title, description, hashtags and thumbnail. Only you can see it until you make it public on YouTube. A title or description not written yet is written first.</span>
        <button disabled={busy || done || saving} onClick={() => void start()}
          className="px-2.5 py-1.5 rounded border border-emerald-600 text-emerald-100 text-[12px] font-semibold disabled:opacity-40">{label}</button>
        {done && pub.url && <span className="text-[11px] text-emerald-300">Up on YouTube as {pub.status}: <a href={pub.url} target="_blank" rel="noreferrer" className="underline">{pub.url}</a></span>}
        {error && (needsSignIn(error) ? <YoutubeSignIn error={error} retry={signedIn} /> : <span className="text-[11px] text-rose-300">{error}</span>)}
        {pub.state === 'failed' && (needsSignIn(pub.error || '') ? <YoutubeSignIn error={pub.error || ''} retry={signedIn} /> : <span className="text-[11px] text-rose-300">{pub.error}</span>)}
        {done && pub.error && <span className="text-[11px] text-amber-300">{pub.error}</span>}
      </>}
    </section>
  );
}
