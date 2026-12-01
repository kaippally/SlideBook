import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { askConfirm, notify } from './Dialog';
import { YoutubeSignIn, needsFacebookSignIn, needsSignIn } from './YoutubeSignIn';

export interface Ig { uploadId?: string; state?: string; progress?: number; mediaId?: string; permalink?: string; error?: string; note?: string }

/** Does StudioMate's Facebook Page token reach the Instagram account right now? The sign-in button polls this. */
export const instagramConnected = async () => {
  try { return !!(await api<{ connected: boolean }>('/api/instagram/account')).connected; } catch { return false; }
};
/** The one Instagram error line a panel shows: the last post's failure, or the current upload's. */
export const igError = (ig: Ig, error: string) => error || (ig.state === 'failed' ? ig.error || '' : '');

/** The short to Instagram Reels. PUBLIC the moment Instagram has processed it — the one exception to the never-public
 *  rule (2026-11-30), so `post` asks first and sends `confirmed: true` only on a yes. Followed while it runs. */
export function useInstagram(videoId: number, planId: number) {
  const base = `/api/videos/${videoId}/plans/${planId}/instagram`;
  const [ig, setIg] = useState<Ig>({});
  const [error, setError] = useState('');
  useEffect(() => { setIg({}); void api<Ig>(base).then(setIg).catch(() => {}); }, [base]);
  const running = ['uploading', 'processing', 'publishing'].includes(ig.state || '');
  useEffect(() => {
    if (!ig.uploadId || !running) return;
    const t = window.setInterval(() => void api<Ig>(base).then(setIg).catch(() => {}), 3000);
    return () => window.clearInterval(t);
  }, [ig.uploadId, running, base]);
  const [sending, setSending] = useState(false);
  const post = async () => {
    const yes = await askConfirm('Post to Instagram?', 'Instagram has no private or draft state: this Reel is PUBLIC on the Kaipps Cafe account the moment it is processed, with the title, description and hashtags as the caption.', { label: 'Post it, public', danger: true });
    if (!yes) return;
    await postNow();
  };
  /** The Upload dialog has already said, in its channel list, that Instagram is public: no second question. */
  const postNow = async () => {
    setSending(true);
    try {
      const r = await api<Ig>(base, { method: 'POST', json: { confirmed: true } });
      setError(''); setIg(r); notify('Sending to Instagram');
    } catch (e) { setError(String((e as Error).message || e)); }
    setSending(false);
  };
  const done = ig.state === 'done' && !!ig.mediaId;
  const label = sending ? 'Sending…' : ig.state === 'processing' ? 'Instagram is processing…' : ig.state === 'publishing' ? 'Publishing…'
    : ig.state === 'uploading' ? `Uploading… ${Math.round((ig.progress ?? 0) * 100)}%` : done ? 'On Instagram ✓' : 'Post to Instagram (public)';
  return { ig, error, post, postNow, busy: sending || running, label, done };
}

// The last step for a report short: upload it to YouTube with its title, description, hashtags and thumbnail.
// Always Private (Nishad, 2026-11-28): it is made public on YouTube by hand. Whether this panel is open is remembered.

export interface Pub { uploadId?: string; state?: string; progress?: number; videoId?: string; error?: string; status?: string; url?: string; stale?: boolean; updatedAt?: number }

/** A short's YouTube upload, followed while it runs. `start` uploads it as Private (a missing title or description is written first);
 *  `update` pushes a changed title, description, hashtags or thumbnail to the video already up (`pub.stale` says there is a change). */
export function usePublish(videoId: number, planId: number, saving?: boolean) {
  const base = `/api/videos/${videoId}/plans/${planId}/publish`;
  const [pub, setPub] = useState<Pub>({});
  const [error, setError] = useState('');
  useEffect(() => { setPub({}); void api<Pub>(base).then(setPub).catch(() => {}); }, [base]);
  // Re-read after each save of the package, so an edited title or description turns the button into Update.
  useEffect(() => { if (saving === false) void api<Pub>(base).then(setPub).catch(() => {}); }, [saving, base]);
  const [updating, setUpdating] = useState(false);
  // Which action the error belongs to: an Update that fails on an expired sign-in pops the sign-in window by itself.
  const [failed, setFailed] = useState<'start' | 'update' | ''>('');
  const update = async () => {
    setUpdating(true);
    try {
      const r = await api<Pub>(`${base}-update`, { method: 'POST' });
      setError(''); setFailed(''); setPub(r); notify('YouTube updated');
    } catch (e) { setError(String((e as Error).message || e)); setFailed('update'); }
    setUpdating(false);
  };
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
      setError(''); setFailed(''); setPub(r); notify('Uploading to YouTube as Private');
    } catch (e) { setError(String((e as Error).message || e)); setFailed('start'); }
    setWriting(false);
  };
  // Delete the posted video on YouTube and upload the current render in its place, Private (BUG-2081). The caller asks first.
  const redo = async () => {
    setWriting(true);
    try {
      const r = await api<Pub>(`${base}-redo`, { method: 'POST', json: { confirmed: true } });
      setError(''); setFailed(''); setPub(r); notify('Deleted on YouTube — uploading the new version as Private');
    } catch (e) { setError(String((e as Error).message || e)); setFailed('start'); }
    setWriting(false);
  };
  const busy = writing || ['uploading', 'verifying'].includes(pub.state || '');
  const label = writing && !pub.uploadId ? 'Writing the title…' : pub.state === 'verifying' ? 'Checking on YouTube…'
    : busy ? `Uploading… ${Math.round((pub.progress ?? 0) * 100)}%` : pub.state === 'done' && pub.videoId ? 'On YouTube ✓' : 'Upload to YouTube (private)';
  return { pub, error, start, redo, busy, label, done: pub.state === 'done' && !!pub.videoId, update, updating, failed };
}

export function PublishPanel({ videoId, planId, saving }: { videoId: number; planId: number; saving?: boolean }) {
  const [open, setOpen] = useState(() => getUiSetting('publish:open') !== '0');
  useEffect(() => { setUiSetting('publish:open', open ? '1' : '0'); }, [open]);
  const { pub, error, start, busy, label, done, update, updating, failed } = usePublish(videoId, planId, saving);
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
        {done && pub.stale && (
          <div className="flex items-center gap-2">
            <button disabled={updating || saving} onClick={() => void update()}
              className="px-2.5 py-1.5 rounded border border-amber-500 text-amber-100 text-[12px] font-semibold disabled:opacity-40">{updating ? 'Updating…' : 'Update on YouTube'}</button>
            <span className="text-[10px] text-slate-500">The title, description, hashtags or thumbnail changed since it went up.</span>
          </div>
        )}
        {done && pub.stale === false && pub.updatedAt && <span className="text-[10px] text-slate-500">YouTube has the current title and description.</span>}
        <InstagramRow videoId={videoId} planId={planId} saving={saving} />
        {error && (needsSignIn(error)
          ? <YoutubeSignIn error={error} retry={signedIn} auto={failed === 'update'} onSignedIn={failed === 'update' ? () => void update() : undefined} />
          : <span className="text-[11px] text-rose-300">{error}</span>)}
        {pub.state === 'failed' && (needsSignIn(pub.error || '') ? <YoutubeSignIn error={pub.error || ''} retry={signedIn} /> : <span className="text-[11px] text-rose-300">{pub.error}</span>)}
        {done && pub.error && <span className="text-[11px] text-amber-300">{pub.error}</span>}
      </>}
    </section>
  );
}

function InstagramRow({ videoId, planId, saving }: { videoId: number; planId: number; saving?: boolean }) {
  const { ig, error, post, busy, label, done } = useInstagram(videoId, planId);
  return (
    <div className="mt-1 pt-2 border-t border-slate-800/60 flex flex-col gap-1">
      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Instagram Reels</span>
      <span className="text-[10px] text-slate-500">Public the moment Instagram has processed it — the one place a short goes public from here. The caption is the title, description and hashtags.</span>
      <button disabled={busy || done || saving} onClick={() => void post()}
        className="self-start px-2.5 py-1.5 rounded border border-pink-500 text-pink-100 text-[12px] font-semibold disabled:opacity-40">{label}</button>
      {done && ig.permalink && <span className="text-[11px] text-pink-200">Up on Instagram: <a href={ig.permalink} target="_blank" rel="noreferrer" className="underline">{ig.permalink}</a></span>}
      {igError(ig, error) && (needsFacebookSignIn(igError(ig, error))
        ? <YoutubeSignIn provider="facebook" error={igError(ig, error)} retry={instagramConnected} onSignedIn={() => void post()} />
        : <span className="text-[11px] text-rose-300">{igError(ig, error)}</span>)}
    </div>
  );
}
