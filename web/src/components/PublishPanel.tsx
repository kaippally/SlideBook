import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { Dialog, notify } from './Dialog';
import { YoutubeSignIn, needsSignIn } from './YoutubeSignIn';

// The last step for a report short: upload it to YouTube with its title, description, hashtags and thumbnail.
// Private, Unlisted, Public or Scheduled; Public and Scheduled need the word typed in a confirmation first (and
// StudioMate checks the confirmation too). The last visibility chosen is remembered, and whether this panel is open.

interface Pub { uploadId?: string; state?: string; progress?: number; videoId?: string; error?: string; status?: string; publishAt?: string; url?: string; privacy?: string }
type Privacy = 'private' | 'unlisted' | 'public' | 'scheduled';
const LABEL: Record<Privacy, string> = { private: 'Private', unlisted: 'Unlisted', public: 'Public', scheduled: 'Scheduled' };
const local = (d: Date) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);

export function PublishPanel({ videoId, planId, ready }: { videoId: number; planId: number; ready: boolean }) {
  const base = `/api/videos/${videoId}/plans/${planId}/publish`;
  const [open, setOpen] = useState(() => getUiSetting('publish:open') !== '0');
  const [privacy, setPrivacy] = useState<Privacy>('private');
  const [at, setAt] = useState(() => local(new Date(Date.now() + 24 * 3600_000)));
  const [pub, setPub] = useState<Pub>({});
  const [ask, setAsk] = useState(false);
  const [typed, setTyped] = useState('');
  useEffect(() => { setUiSetting('publish:open', open ? '1' : '0'); }, [open]);
  useEffect(() => {
    void api<{ privacy: Privacy; at: string }>('/api/publish-prefs').then(p => {
      setPrivacy(p.privacy);
      if (p.at && new Date(p.at).getTime() > Date.now()) setAt(local(new Date(p.at)));
    }).catch(() => {});
  }, []);
  useEffect(() => { setPub({}); void api<Pub>(base).then(setPub).catch(() => {}); }, [base]);
  // While an upload runs, follow it.
  useEffect(() => {
    if (!pub.uploadId || !['uploading', 'verifying'].includes(pub.state || '')) return;
    const t = window.setInterval(() => void api<Pub>(base).then(setPub).catch(() => {}), 2000);
    return () => window.clearInterval(t);
  }, [pub.uploadId, pub.state, base]);

  const word = privacy === 'public' ? 'PUBLIC' : 'SCHEDULE';
  const [error, setError] = useState('');
  const go = async (confirmed: boolean) => {
    try {
      const r = await api<Pub>(base, { method: 'POST', json: { privacy, publishAt: privacy === 'scheduled' ? new Date(at).toISOString() : '', confirmed } });
      setError(''); setPub(r); notify('Uploading to YouTube');
    } catch (e) { setError(String((e as Error).message || e)); }
  };
  // After a sign-in, check the account answers (listing one page of videos) before the upload is tried again.
  const signedIn = async () => { try { await api('/api/youtube/videos'); setError(''); return true; } catch { return false; } };
  const start = () => { if (privacy === 'public' || privacy === 'scheduled') { setTyped(''); setAsk(true); } else void go(false); };
  const busy = ['uploading', 'verifying'].includes(pub.state || '');

  return (
    <section className="border-t border-slate-800 pt-2 flex flex-col gap-1.5">
      <button onClick={() => setOpen(o => !o)} className="flex items-center gap-2 text-left">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">4 · Publish to YouTube</span>
        <span className="ml-auto text-[11px] text-slate-500">{open ? '▾' : '▸'}</span>
      </button>
      {open && <>
        <div className="grid grid-cols-4 rounded border border-slate-700 overflow-hidden text-[11px]">
          {(Object.keys(LABEL) as Privacy[]).map(k => (
            <button key={k} onClick={() => setPrivacy(k)}
              className={`py-1 ${privacy === k ? (k === 'public' ? 'bg-rose-700 text-white' : k === 'scheduled' ? 'bg-amber-700 text-white' : 'bg-slate-600 text-white') : 'text-slate-400 hover:text-slate-200'}`}>{LABEL[k]}</button>
          ))}
        </div>
        {privacy === 'scheduled' && (
          <label className="flex items-center gap-2 text-[11px] text-slate-400">Goes public at
            <input type="datetime-local" value={at} min={local(new Date(Date.now() + 20 * 60000))} onChange={e => setAt(e.target.value)}
              className="bg-[#0d1117] border border-slate-700 rounded px-1.5 py-0.5 text-[11px] text-slate-100" />
          </label>
        )}
        <span className="text-[10px] text-slate-500">
          {privacy === 'private' ? 'Only you can see it.' : privacy === 'unlisted' ? 'Anyone with the link can see it.' : privacy === 'public' ? 'Everyone can see it as soon as it is up. You will be asked to confirm.' : 'Uploaded private; YouTube makes it public at that time. You will be asked to confirm.'}
          {' '}Your choice is remembered.</span>
        <button disabled={!ready || busy} onClick={start}
          className={`px-2.5 py-1.5 rounded border text-[12px] font-semibold disabled:opacity-40 ${privacy === 'public' ? 'border-rose-500 text-rose-100' : 'border-emerald-600 text-emerald-100'}`}>
          {busy ? (pub.state === 'verifying' ? 'Checking on YouTube…' : `Uploading… ${Math.round((pub.progress ?? 0) * 100)}%`) : `Upload as ${LABEL[privacy]}`}
        </button>
        {!ready && <span className="text-[10px] text-amber-300">Choose a title and write the description first.</span>}
        {pub.state === 'done' && pub.url && (
          <span className="text-[11px] text-emerald-300">Up on YouTube as {pub.status}{pub.publishAt ? `, going public ${new Date(pub.publishAt).toLocaleString()}` : ''}: <a href={pub.url} target="_blank" rel="noreferrer" className="underline">{pub.url}</a></span>
        )}
        {error && (needsSignIn(error) ? <YoutubeSignIn error={error} retry={signedIn} /> : <span className="text-[11px] text-rose-300">{error}</span>)}
        {pub.state === 'failed' && (needsSignIn(pub.error || '') ? <YoutubeSignIn error={pub.error || ''} retry={signedIn} /> : <span className="text-[11px] text-rose-300">{pub.error}</span>)}
        {pub.state === 'done' && pub.error && <span className="text-[11px] text-amber-300">{pub.error}</span>}
      </>}
      {ask && (
        <Dialog title={privacy === 'public' ? 'Publish this video to everyone?' : 'Schedule this video to go public?'} danger
          acceptLabel={privacy === 'public' ? 'Upload as public' : 'Schedule'} onClose={() => setAsk(false)}
          onAccept={typed.trim().toUpperCase() === word ? () => { setAsk(false); void go(true); } : undefined}>
          <p className="mb-2">{privacy === 'public' ? 'It will be visible to everyone the moment the upload finishes. This cannot be undone once people have seen it.'
            : `It uploads private and YouTube makes it public on ${new Date(at).toLocaleString()}, with nobody watching.`}</p>
          <p className="mb-1 text-slate-400">Type <b className="text-slate-100">{word}</b> to confirm.</p>
          <input autoFocus value={typed} onChange={e => setTyped(e.target.value)} className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[13px] text-slate-100" />
        </Dialog>
      )}
    </section>
  );
}
